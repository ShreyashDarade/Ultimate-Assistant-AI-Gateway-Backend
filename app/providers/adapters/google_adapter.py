"""Google adapter — Gemini chat, Imagen image gen, vision, embeddings."""

import json
import mimetypes
import re
import uuid
from collections.abc import AsyncIterator

from app.core.exceptions import ProviderError
from app.providers.contracts.base_provider import (
    SIGNATURE_MARK,
    BaseProvider,
    ChatCapable,
    EmbedCapable,
    ImageGenCapable,
    VisionCapable,
    embedding_response,
    texts_to_embed,
    to_data_uri,
)
from app.providers.contracts.capabilities import (
    IMAGE_TO_TEXT,
    TEXT_TO_IMAGE,
    TEXT_TO_TEXT,
    TEXT_TO_VECTOR,
    Modality,
    ModalityPair,
)
from app.providers.contracts.provider_schemas import (
    Chunk,
    MediaResult,
    ModelInfo,
    UnifiedRequest,
    UnifiedResponse,
)
from app.providers.resilience.retry_policy import with_retry


def _modalities_of(model_id: str, methods: list[str]) -> list[ModalityPair]:
    if "embedContent" in methods:
        return [TEXT_TO_VECTOR]
    if "predict" in methods and model_id.startswith("imagen"):
        return [TEXT_TO_IMAGE]
    # These accept generateContent but do not return plain text.
    if "generateContent" not in methods or re.search(r"tts|image|audio|live|computer-use", model_id):
        return []
    return [TEXT_TO_TEXT, IMAGE_TO_TEXT] if model_id.startswith("gemini") else [TEXT_TO_TEXT]


_FINISH_REASONS = {"STOP": "stop", "MAX_TOKENS": "length", "SAFETY": "content_filter", "PROHIBITED_CONTENT": "content_filter"}


def _finish_reason(candidate: dict) -> str | None:
    reason = candidate.get("finishReason")
    return _FINISH_REASONS.get(reason, reason.lower()) if reason else None


def _output_tokens(usage: dict) -> int | None:
    # Thinking is billed as output but counted apart.
    if "candidatesTokenCount" not in usage and "thoughtsTokenCount" not in usage:
        return None
    return usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)


def _text_of(parts: list[dict]) -> str:
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _to_tool_call(part: dict) -> dict:
    call_id = f"call_{uuid.uuid4().hex[:24]}"
    if part.get("thoughtSignature"):
        call_id += SIGNATURE_MARK + part["thoughtSignature"]
    call = part["functionCall"]
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": call["name"], "arguments": json.dumps(call.get("args") or {})},
    }


def _to_gemini_tool_choice(choice: str | dict) -> dict:
    if isinstance(choice, dict):
        return {"mode": "ANY", "allowedFunctionNames": [choice["function"]["name"]]}
    return {"mode": {"auto": "AUTO", "none": "NONE", "required": "ANY"}[choice]}


def _to_gemini_contents(messages: list[dict], needs_signatures: bool) -> tuple[str, list[dict]]:
    """Translate OpenAI-style messages. Returns the system prompt and the rest."""
    system: list[str] = []
    contents: list[dict] = []
    names: dict[str, str] = {}  # Gemini matches a result to its call by function name
    for msg in messages:
        if msg["role"] == "system":
            system.append(msg["content"])
            continue
        if msg["role"] == "tool":
            role = "user"
            parts = [{"functionResponse": {
                "name": names.get(msg["tool_call_id"], "unknown"), "response": {"result": msg["content"]},
            }}]
        else:
            role = "model" if msg["role"] == "assistant" else "user"
            content = msg.get("content") or []
            parts = [{"text": content}] if isinstance(content, str) else [_to_gemini_part(p) for p in content]
            for position, call in enumerate(msg.get("tool_calls") or []):
                function = call["function"]
                names[call["id"]] = function["name"]
                part = {"functionCall": {"name": function["name"], "args": json.loads(function["arguments"] or "{}")}}
                _, _, signature = call["id"].partition(SIGNATURE_MARK)
                if signature:
                    part["thoughtSignature"] = signature
                elif needs_signatures and position == 0:
                    # A call another provider made has none. Google documents this value for that case.
                    part["thoughtSignature"] = "skip_thought_signature_validator"
                parts.append(part)
        # The results of parallel calls have to be in one message.
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"] += parts
        else:
            contents.append({"role": role, "parts": parts})
    return "\n\n".join(system), contents


def _to_gemini_part(part: dict) -> dict:
    if part["type"] == "text":
        return {"text": part["text"]}
    url = part["image_url"]["url"]
    if url.startswith("data:"):
        header, data = url.split(",", 1)
        return {"inlineData": {"mimeType": header.removeprefix("data:").split(";")[0], "data": data}}
    mime_type = mimetypes.guess_type(url.split("?")[0])[0] or "image/jpeg"
    return {"fileData": {"mimeType": mime_type, "fileUri": url}}


class GoogleAdapter(BaseProvider, ChatCapable, ImageGenCapable, VisionCapable, EmbedCapable):
    name = "google"
    base_url = "https://generativelanguage.googleapis.com"
    chat_features = frozenset({"tools", "images"})
    chat_settings = frozenset({"top_p", "stop"})

    def _headers(self, api_key: str) -> dict:
        return {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
            (Modality.TEXT, Modality.IMAGE): ["imagen-4"],
            (Modality.IMAGE, Modality.TEXT): ["gemini-2.5-pro", "gemini-2.5-flash"],
            (Modality.TEXT, Modality.VECTOR): ["text-embedding-004"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        models, page_token = [], None
        for _ in range(10):
            params = {"pageSize": 1000, **({"pageToken": page_token} if page_token else {})}
            data = await self._get_listing(
                "/v1beta/models", api_key, params=params
            )
            for m in data.get("models", []):
                model_id = m["name"].removeprefix("models/")
                models.append(self._describe_model(
                    model_id,
                    _modalities_of(model_id, m.get("supportedGenerationMethods", [])),
                    m.get("displayName"), m.get("inputTokenLimit"), m.get("outputTokenLimit"),
                ))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return self._build_catalog(models)

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="gemini-2.5-pro", name="Gemini 2.5 Pro", provider="google", modalities=["text→text", "image→text"], context_window=1048576, max_output_tokens=65536),
            ModelInfo(id="gemini-2.5-flash", name="Gemini 2.5 Flash", provider="google", modalities=["text→text", "image→text"], context_window=1048576, max_output_tokens=65536),
            ModelInfo(id="gemini-2.0-flash", name="Gemini 2.0 Flash", provider="google", modalities=["text→text"], context_window=1048576, max_output_tokens=8192),
            ModelInfo(id="imagen-4", name="Imagen 4", provider="google", modalities=["text→image"], context_window=None, max_output_tokens=None),
            ModelInfo(id="text-embedding-004", name="Text Embedding 004", provider="google", modalities=["text→vector"], context_window=2048, max_output_tokens=None),
        ]

    def _chat_payload(self, req: UnifiedRequest, model: str) -> dict:
        system, contents = _to_gemini_contents(
            req.messages or [{"role": "user", "content": req.prompt}],
            needs_signatures=bool(re.match(r"gemini-[3-9]", model)),
        )
        config: dict = {"maxOutputTokens": req.max_tokens or 4096}
        if req.temperature is not None:
            config["temperature"] = req.temperature
        if "top_p" in req.extra:
            config["topP"] = req.extra["top_p"]
        if "stop" in req.extra:
            stop = req.extra["stop"]
            config["stopSequences"] = [stop] if isinstance(stop, str) else stop
        payload: dict = {"contents": contents, "generationConfig": config}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if req.tools:
            payload["tools"] = [{"functionDeclarations": [
                {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    **({"parametersJsonSchema": p} if (p := t["function"].get("parameters")) else {}),
                }
                for t in req.tools
            ]}]
            if req.tool_choice:
                payload["toolConfig"] = {"functionCallingConfig": _to_gemini_tool_choice(req.tool_choice)}
        return payload

    @with_retry()
    async def chat(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        model = req.model or "gemini-2.5-flash"
        resp = await self.client.post(
            f"/v1beta/models/{model}:generateContent",
            json=self._chat_payload(req, model),
            headers=self._headers(api_key),
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("candidates"):
            reason = data.get("promptFeedback", {}).get("blockReason", "no reason given")
            raise ProviderError("google", f"Gemini refused the request ({reason})", 422)
        candidate = data["candidates"][0]
        parts = candidate.get("content", {}).get("parts", [])
        usage = data.get("usageMetadata", {})
        tool_calls = [_to_tool_call(p) for p in parts if "functionCall" in p]
        return UnifiedResponse(
            content=_text_of(parts),
            model=model,
            provider="google",
            input_tokens=usage.get("promptTokenCount"),
            cached_input_tokens=usage.get("cachedContentTokenCount"),
            output_tokens=_output_tokens(usage),
            tool_calls=tool_calls or None,
            finish_reason="tool_calls" if tool_calls else _finish_reason(candidate),
        )

    async def stream_chat(self, req: UnifiedRequest, api_key: str) -> AsyncIterator[Chunk]:
        model = req.model or "gemini-2.5-flash"
        async with self.client.stream(
            "POST",
            f"/v1beta/models/{model}:streamGenerateContent?alt=sse",
            json=self._chat_payload(req, model),
            headers=self._headers(api_key),
        ) as resp:
            if resp.is_error:
                await resp.aread()  # so the error message can be read
            resp.raise_for_status()
            calls = 0
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = json.loads(line[6:])
                usage = data.get("usageMetadata", {})  # running totals
                candidate = (data.get("candidates") or [{}])[0]
                parts = candidate.get("content", {}).get("parts", [])
                tool_calls = []
                for part in parts:
                    if "functionCall" in part:  # Gemini sends each call whole
                        tool_calls.append({"index": calls, **_to_tool_call(part)})
                        calls += 1
                finish = _finish_reason(candidate)
                yield Chunk(
                    content=_text_of(parts),
                    model=model,
                    tool_calls=tool_calls or None,
                    finish_reason="tool_calls" if finish == "stop" and calls else finish,
                    input_tokens=usage.get("promptTokenCount"),
                    cached_input_tokens=usage.get("cachedContentTokenCount"),
                    output_tokens=_output_tokens(usage),
                )

    async def image_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        question = [
            {"type": "text", "text": req.prompt or "Describe this image"},
            {"type": "image_url", "image_url": {"url": req.input_url}},
        ]
        return await self.chat(
            req.model_copy(update={"messages": [{"role": "user", "content": question}]}), api_key
        )

    @with_retry()
    async def text_to_image(self, req: UnifiedRequest, api_key: str) -> MediaResult:
        model = req.model or "imagen-4"
        payload = {
            "instances": [{"prompt": req.prompt}],
            "parameters": {
                "sampleCount": 1,
                "aspectRatio": req.options.get("aspect_ratio", "1:1") if req.options else "1:1",
            },
        }
        resp = await self.client.post(
            f"/v1beta/models/{model}:predict",
            json=payload,
            headers=self._headers(api_key),
        )
        resp.raise_for_status()
        image = resp.json()["predictions"][0]
        mime_type = image.get("mimeType", "image/png")
        return MediaResult(
            file_url=to_data_uri(image["bytesBase64Encoded"], mime_type),
            mime_type=mime_type,
            model=model,
            provider="google",
        )

    @with_retry()
    async def embed(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        model = req.model or "text-embedding-004"
        size = {"outputDimensionality": req.extra["dimensions"]} if "dimensions" in req.extra else {}
        resp = await self.client.post(
            f"/v1beta/models/{model}:batchEmbedContents",
            json={"requests": [
                {"model": f"models/{model}", "content": {"parts": [{"text": text}]}, **size}
                for text in texts_to_embed(req)
            ]},
            headers=self._headers(api_key),
        )
        resp.raise_for_status()
        return embedding_response("google", model, [e["values"] for e in resp.json()["embeddings"]], None)
