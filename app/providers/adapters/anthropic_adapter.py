"""Anthropic adapter — chat (Claude), vision."""

import json
from collections.abc import AsyncIterator

import httpx

from app.core.exceptions import ProviderError
from app.providers.contracts.base_provider import (
    BaseProvider,
    ChatCapable,
    VisionCapable,
    without_signatures,
)
from app.providers.contracts.capabilities import (
    IMAGE_TO_TEXT,
    TEXT_TO_TEXT,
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


def _refuses_temperature(resp: httpx.Response, payload: dict) -> bool:
    """Some Claude models reject a custom temperature. If so, drop it so the caller can resend."""
    if resp.status_code == 400 and "temperature" in payload and "temperature" in resp.text:
        del payload["temperature"]
        return True
    return False


_FINISH_REASONS = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length", "tool_use": "tool_calls"}


def _input_tokens(usage: dict) -> int | None:
    """Claude counts cached tokens separately; everyone else includes them."""
    if "input_tokens" not in usage:
        return None
    cached = (usage.get("cache_read_input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
    return usage["input_tokens"] + cached


def _to_claude_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    """Translate OpenAI-style messages. Returns the system prompt and the rest."""
    system: list[str] = []
    result: list[dict] = []
    for msg in messages:
        if msg["role"] == "system":
            system.append(msg["content"])
            continue
        if msg["role"] == "tool":
            role = "user"
            blocks = [{
                "type": "tool_result", "tool_use_id": msg["tool_call_id"], "content": msg["content"] or "",
            }]
        else:
            role = msg["role"]
            content = msg.get("content") or []
            parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
            blocks = [_to_claude_block(p) for p in parts]
            blocks += [
                {
                    "type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                    "input": json.loads(c["function"]["arguments"] or "{}"),
                }
                for c in msg.get("tool_calls") or []
            ]
        # Claude wants the results of parallel tool calls together in one message.
        if result and result[-1]["role"] == role:
            result[-1]["content"] += blocks
        else:
            result.append({"role": role, "content": blocks})
    return "\n\n".join(system), result


def _to_claude_block(part: dict) -> dict:
    if part["type"] == "text":
        return part
    url = part["image_url"]["url"]
    if url.startswith("data:"):
        header, data = url.split(",", 1)
        media_type = header.removeprefix("data:").split(";")[0]
        return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}
    return {"type": "image", "source": {"type": "url", "url": url}}


def _to_claude_tool(function: dict) -> dict:
    return {
        "name": function["name"],
        "description": function.get("description", ""),
        "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
    }


def _to_claude_tool_choice(choice: str | dict) -> dict:
    if isinstance(choice, dict):
        return {"type": "tool", "name": choice["function"]["name"]}
    return {"type": {"required": "any"}.get(choice, choice)}


class AnthropicAdapter(BaseProvider, ChatCapable, VisionCapable):
    name = "anthropic"
    base_url = "https://api.anthropic.com"
    chat_features = frozenset({"tools", "images"})
    chat_settings = frozenset({"top_p", "stop", "parallel_tool_calls"})

    def _headers(self, api_key: str) -> dict:
        return {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): [
                "claude-sonnet-4-20250514", "claude-opus-4-20250514",
                "claude-3-5-haiku-20241022",
            ],
            (Modality.IMAGE, Modality.TEXT): [
                "claude-sonnet-4-20250514", "claude-opus-4-20250514",
            ],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        data = await self._get_listing("/v1/models", api_key, params={"limit": 1000})
        models = []
        for m in data["data"]:
            if m.get("lifecycle") == "retired":
                continue
            image_input = (m.get("capabilities") or {}).get("image_input") or {}
            pairs = [TEXT_TO_TEXT]
            if image_input.get("supported", True):
                pairs.append(IMAGE_TO_TEXT)
            models.append(self._describe_model(
                m["id"], pairs, m.get("display_name"), m.get("max_input_tokens"), m.get("max_tokens"),
            ))
        return self._build_catalog(models)

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="claude-sonnet-4-20250514", name="Claude Sonnet 4", provider="anthropic", modalities=["text→text", "image→text"], context_window=200000, max_output_tokens=64000),
            ModelInfo(id="claude-opus-4-20250514", name="Claude Opus 4", provider="anthropic", modalities=["text→text", "image→text"], context_window=200000, max_output_tokens=32000),
            ModelInfo(id="claude-3-5-haiku-20241022", name="Claude 3.5 Haiku", provider="anthropic", modalities=["text→text"], context_window=200000, max_output_tokens=8192),
        ]

    def _payload(self, req: UnifiedRequest, stream: bool) -> dict:
        system, messages = _to_claude_messages(
            without_signatures(req.messages or [{"role": "user", "content": req.prompt}])
        )
        payload = {
            "model": req.model or self.get_capabilities()[TEXT_TO_TEXT][0],
            "messages": messages,
            "max_tokens": req.max_tokens or 4096,
            "stream": stream,
        }
        if req.temperature is not None:
            payload["temperature"] = min(req.temperature, 1)  # OpenAI's scale goes to 2
        if "top_p" in req.extra:
            payload["top_p"] = req.extra["top_p"]
        if "stop" in req.extra:
            stop = req.extra["stop"]
            payload["stop_sequences"] = [stop] if isinstance(stop, str) else stop
        if system:
            payload["system"] = system
        if req.tools:
            payload["tools"] = [_to_claude_tool(t["function"]) for t in req.tools]
            choice = _to_claude_tool_choice(req.tool_choice or "auto")
            if req.extra.get("parallel_tool_calls") is False and choice["type"] != "none":
                choice["disable_parallel_tool_use"] = True
            payload["tool_choice"] = choice
        return payload

    @with_retry()
    async def chat(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        payload = self._payload(req, stream=False)
        resp = await self.client.post("/v1/messages", json=payload, headers=self._headers(api_key))
        if _refuses_temperature(resp, payload):
            resp = await self.client.post("/v1/messages", json=payload, headers=self._headers(api_key))
        resp.raise_for_status()
        data = resp.json()
        blocks = data["content"]
        return UnifiedResponse(
            content="".join(b["text"] for b in blocks if b["type"] == "text"),
            model=data.get("model"),
            provider="anthropic",
            input_tokens=_input_tokens(data.get("usage", {})),
            cached_input_tokens=data.get("usage", {}).get("cache_read_input_tokens"),
            finish_reason=_FINISH_REASONS.get(data.get("stop_reason"), data.get("stop_reason")),
            output_tokens=data.get("usage", {}).get("output_tokens"),
            tool_calls=[
                {
                    "id": b["id"],
                    "type": "function",
                    "function": {"name": b["name"], "arguments": json.dumps(b["input"])},
                }
                for b in blocks
                if b["type"] == "tool_use"
            ] or None,
        )

    async def stream_chat(self, req: UnifiedRequest, api_key: str) -> AsyncIterator[Chunk]:
        payload = self._payload(req, stream=True)
        for _ in range(2):  # the second pass only runs without temperature
            async with self.client.stream(
                "POST", "/v1/messages", json=payload, headers=self._headers(api_key)
            ) as resp:
                if resp.is_error:
                    await resp.aread()
                    if _refuses_temperature(resp, payload):
                        continue
                resp.raise_for_status()
                tool_index = -1
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    event = json.loads(line[6:])
                    kind = event.get("type")
                    chunk = Chunk(content="", model=payload["model"])
                    if kind == "message_start":
                        usage = event["message"].get("usage", {})
                        chunk.input_tokens = _input_tokens(usage)
                        chunk.cached_input_tokens = usage.get("cache_read_input_tokens")
                    elif kind == "content_block_start" and event["content_block"]["type"] == "tool_use":
                        tool_index += 1
                        block = event["content_block"]
                        chunk.tool_calls = [{
                            "index": tool_index, "id": block["id"], "type": "function",
                            "function": {"name": block["name"], "arguments": ""},
                        }]
                    elif kind == "content_block_delta" and event["delta"]["type"] == "text_delta":
                        chunk.content = event["delta"]["text"]
                    elif kind == "content_block_delta" and event["delta"]["type"] == "input_json_delta":
                        chunk.tool_calls = [{
                            "index": tool_index,
                            "function": {"arguments": event["delta"]["partial_json"]},
                        }]
                    elif kind == "message_delta":
                        reason = event["delta"].get("stop_reason")
                        chunk.finish_reason = _FINISH_REASONS.get(reason, reason)
                        chunk.output_tokens = event.get("usage", {}).get("output_tokens")
                    elif kind == "error":
                        raise ProviderError("anthropic", event["error"].get("message", "Stream failed"))
                    else:
                        continue
                    yield chunk
            return

    async def image_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        question = [
            {"type": "text", "text": req.prompt or "Describe this image in detail."},
            {"type": "image_url", "image_url": {"url": req.input_url}},
        ]
        return await self.chat(
            req.model_copy(update={"messages": [{"role": "user", "content": question}]}), api_key
        )
