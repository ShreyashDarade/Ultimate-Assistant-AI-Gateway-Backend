"""Cohere adapter — chat, embeddings, rerank."""

import json
from collections.abc import AsyncIterator

from app.providers.contracts.base_provider import (
    BaseProvider,
    ChatCapable,
    EmbedCapable,
    embedding_response,
    texts_to_embed,
    without_signatures,
)
from app.providers.contracts.capabilities import (
    TEXT_TO_TEXT,
    TEXT_TO_VECTOR,
    Modality,
    ModalityPair,
)
from app.providers.contracts.provider_schemas import (
    Chunk,
    ModelInfo,
    UnifiedRequest,
    UnifiedResponse,
)
from app.providers.resilience.retry_policy import with_retry

MAX_TEXTS_PER_CALL = 96
_FINISH_REASONS = {"COMPLETE": "stop", "STOP_SEQUENCE": "stop", "MAX_TOKENS": "length", "TOOL_CALL": "tool_calls"}


def _finish_reason(reason: str | None) -> str | None:
    return _FINISH_REASONS.get(reason, reason.lower()) if reason else None


class CohereAdapter(BaseProvider, ChatCapable, EmbedCapable):
    name = "cohere"
    base_url = "https://api.cohere.com"
    chat_features = frozenset({"tools"})
    chat_settings = frozenset({"top_p", "stop"})

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): ["command-r-plus", "command-r", "command-a-03-2025"],
            (Modality.TEXT, Modality.VECTOR): ["embed-v4.0", "embed-english-v3.0", "embed-multilingual-v3.0"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        data = await self._get_listing("/v1/models", api_key, params={"page_size": 1000})
        by_endpoint = {"chat": TEXT_TO_TEXT, "embed": TEXT_TO_VECTOR}
        return self._build_catalog(
            self._describe_model(
                m["name"],
                [by_endpoint[e] for e in m.get("endpoints", []) if e in by_endpoint],
                context_window=int(m["context_length"]) if m.get("context_length") else None,
            )
            for m in data["models"]
            if not m.get("is_deprecated")
        )

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="command-r-plus", name="Command R+", provider="cohere", modalities=["text→text"], context_window=128000, max_output_tokens=4096),
            ModelInfo(id="command-r", name="Command R", provider="cohere", modalities=["text→text"], context_window=128000, max_output_tokens=4096),
            ModelInfo(id="command-a-03-2025", name="Command A", provider="cohere", modalities=["text→text"], context_window=256000, max_output_tokens=8192),
            ModelInfo(id="embed-v4.0", name="Embed v4.0", provider="cohere", modalities=["text→vector"], context_window=128000, max_output_tokens=None),
            ModelInfo(id="embed-english-v3.0", name="Embed English v3.0", provider="cohere", modalities=["text→vector"], context_window=512, max_output_tokens=None),
            ModelInfo(id="embed-multilingual-v3.0", name="Embed Multilingual v3.0", provider="cohere", modalities=["text→vector"], context_window=512, max_output_tokens=None),
        ]

    def _chat_payload(self, req: UnifiedRequest, stream: bool) -> dict:
        payload = {
            "model": req.model or "command-a-03-2025",
            "messages": without_signatures(req.messages or [{"role": "user", "content": req.prompt}]),
            "stream": stream,
        }
        if req.temperature is not None:
            payload["temperature"] = min(req.temperature, 1)  # OpenAI's scale goes to 2
        if req.max_tokens:
            payload["max_tokens"] = req.max_tokens
        if "top_p" in req.extra:
            payload["p"] = req.extra["top_p"]
        if "stop" in req.extra:
            stop = req.extra["stop"]
            payload["stop_sequences"] = [stop] if isinstance(stop, str) else stop
        if req.tools:
            payload["tools"] = req.tools
            # Cohere can force some tool, but not a particular one.
            if req.tool_choice in ("required", "none") or isinstance(req.tool_choice, dict):
                payload["tool_choice"] = "NONE" if req.tool_choice == "none" else "REQUIRED"
            if isinstance(req.tool_choice, dict):
                wanted = req.tool_choice["function"]["name"]
                payload["tools"] = [t for t in req.tools if t["function"]["name"] == wanted]
        return payload

    @with_retry()
    async def chat(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        resp = await self.client.post(
            "/v2/chat", json=self._chat_payload(req, stream=False), headers=self._headers(api_key)
        )
        resp.raise_for_status()
        data = resp.json()
        message = data.get("message", {})
        usage = data.get("usage", {}).get("tokens", {})
        return UnifiedResponse(
            content="".join(c.get("text", "") for c in message.get("content") or []),
            model=req.model,
            provider="cohere",
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            tool_calls=message.get("tool_calls"),
            finish_reason=_finish_reason(data.get("finish_reason")),
        )

    async def stream_chat(self, req: UnifiedRequest, api_key: str) -> AsyncIterator[Chunk]:
        async with self.client.stream(
            "POST", "/v2/chat", json=self._chat_payload(req, stream=True), headers=self._headers(api_key)
        ) as resp:
            if resp.is_error:
                await resp.aread()  # so the error message can be read
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                kind, delta = event.get("type"), event.get("delta", {})
                chunk = Chunk(content="", model=req.model)
                if kind == "content-delta":
                    chunk.content = delta["message"]["content"].get("text", "")
                elif kind in ("tool-call-start", "tool-call-delta"):
                    chunk.tool_calls = [{"index": event["index"], **delta["message"]["tool_calls"]}]
                elif kind == "message-end":
                    usage = delta.get("usage", {}).get("tokens", {})
                    chunk.finish_reason = _finish_reason(delta.get("finish_reason"))
                    chunk.input_tokens = usage.get("input_tokens")
                    chunk.output_tokens = usage.get("output_tokens")
                else:
                    continue
                yield chunk

    @with_retry()
    async def embed(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        model = req.model or "embed-v4.0"
        texts = texts_to_embed(req)
        embeddings, tokens = [], 0
        for start in range(0, len(texts), MAX_TEXTS_PER_CALL):
            payload = {
                "model": model,
                "texts": texts[start : start + MAX_TEXTS_PER_CALL],
                "input_type": "search_document",
                "embedding_types": ["float"],
            }
            if "dimensions" in req.extra:
                payload["output_dimension"] = req.extra["dimensions"]
            resp = await self.client.post("/v2/embed", json=payload, headers=self._headers(api_key))
            resp.raise_for_status()
            data = resp.json()
            embeddings += data["embeddings"]["float"]
            tokens += data.get("meta", {}).get("billed_units", {}).get("input_tokens", 0)
        return embedding_response("cohere", model, embeddings, tokens or None)
 