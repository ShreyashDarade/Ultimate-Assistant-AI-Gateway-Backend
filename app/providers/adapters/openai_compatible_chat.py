"""Chat for every provider that speaks OpenAI's /v1/chat/completions format."""

import json
from collections.abc import AsyncIterator

from app.providers.contracts.base_provider import ChatCapable, without_signatures
from app.providers.contracts.capabilities import TEXT_TO_TEXT
from app.providers.contracts.provider_schemas import Chunk, UnifiedRequest, UnifiedResponse
from app.providers.resilience.retry_policy import with_retry


class OpenAICompatibleChat(ChatCapable):
    chat_features = frozenset({"tools"})
    chat_settings = None
    max_tokens_field = "max_tokens"
    # Whether token counts must be asked for when streaming.
    requests_stream_usage = True

    def _accepts_temperature(self, model: str) -> bool:
        return True

    def _chat_payload(self, req: UnifiedRequest, stream: bool) -> dict:
        model = req.model or self.get_capabilities()[TEXT_TO_TEXT][0]
        payload = {
            "model": model,
            "messages": without_signatures(req.messages or [{"role": "user", "content": req.prompt}]),
            "stream": stream,
            **req.extra,
        }
        if req.temperature is not None and self._accepts_temperature(model):
            payload["temperature"] = req.temperature
        if req.max_tokens:
            payload[self.max_tokens_field] = req.max_tokens
        if req.tools:
            payload["tools"] = req.tools
            if req.tool_choice:
                payload["tool_choice"] = req.tool_choice
        if stream and self.requests_stream_usage:
            payload["stream_options"] = {"include_usage": True}
        return payload

    @with_retry()
    async def chat(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        resp = await self.client.post(
            "/v1/chat/completions",
            json=self._chat_payload(req, stream=False),
            headers=self._headers(api_key),
        )
        resp.raise_for_status()
        data = resp.json()
        message = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        return UnifiedResponse(
            content=message.get("content"),
            model=data.get("model"),
            provider=self.name,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            tool_calls=message.get("tool_calls"),
            finish_reason=data["choices"][0].get("finish_reason"),
            cached_input_tokens=_cached_tokens(usage),
        )

    async def stream_chat(self, req: UnifiedRequest, api_key: str) -> AsyncIterator[Chunk]:
        async with self.client.stream(
            "POST",
            "/v1/chat/completions",
            json=self._chat_payload(req, stream=True),
            headers=self._headers(api_key),
        ) as resp:
            if resp.is_error:
                await resp.aread()  # so the error message can be read
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                if line[6:].strip() == "[DONE]":
                    break
                chunk = _to_chunk(json.loads(line[6:]))
                if chunk:
                    yield chunk

    async def _ask_about_image(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        question = [
            {"type": "text", "text": req.prompt or "Describe this image"},
            {"type": "image_url", "image_url": {"url": req.input_url}},
        ]
        return await self.chat(
            req.model_copy(update={"messages": [{"role": "user", "content": question}]}), api_key
        )


def _cached_tokens(usage: dict) -> int | None:
    details = usage.get("prompt_tokens_details") or {}
    return details.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))  # the latter is DeepSeek's


def _to_chunk(data: dict) -> Chunk | None:
    # The token counts come in a last event that has no choices.
    choice = (data.get("choices") or [{}])[0]
    delta = choice.get("delta") or {}
    usage = data.get("usage") or {}
    chunk = Chunk(
        content=delta.get("content") or "",
        finish_reason=choice.get("finish_reason"),
        model=data.get("model"),
        tool_calls=delta.get("tool_calls"),
        input_tokens=usage.get("prompt_tokens"),
        output_tokens=usage.get("completion_tokens"),
        cached_input_tokens=_cached_tokens(usage),
    )
    has_news = chunk.content or chunk.finish_reason or chunk.tool_calls or usage
    return chunk if has_news else None
 