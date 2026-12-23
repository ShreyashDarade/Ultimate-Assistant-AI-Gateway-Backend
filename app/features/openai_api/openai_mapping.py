"""Translates between OpenAI's format and the gateway's own."""

import base64
import struct
import time

from pydantic import ValidationError

from app.core.exceptions import AppException
from app.features.chat.chat_schemas import ChatRequest, ChatResponse
from app.features.openai_api.openai_schemas import OpenAIChatRequest
from app.providers.contracts.provider_schemas import UnifiedResponse

# Describe the caller to OpenAI and change nothing about the answer. Not passed on.
_IGNORED = {"user", "metadata", "store", "service_tier", "safety_identifier", "prompt_cache_key"}


def split_model(name: str, providers: list[str]) -> tuple[str | None, str | None]:
    """"openai/gpt-4o" → ("openai", "gpt-4o"), "gpt-4o" → (None, "gpt-4o"), "auto" → (None, None)."""
    if name == "auto":
        return None, None
    provider, _, model = name.partition("/")
    return (provider, model) if model and provider in providers else (None, name)


def to_chat_request(body: OpenAIChatRequest, providers: list[str]) -> tuple[ChatRequest, dict]:
    """The gateway's request, and the settings that are passed to the provider as they are."""
    if body.n != 1:
        raise AppException("Only n=1 is supported", status_code=400)
    provider, model = split_model(body.model, providers)
    try:
        request = ChatRequest(
            provider=provider,
            model=model,
            messages=[_to_message(m) for m in body.messages],
            temperature=body.temperature,
            max_tokens=body.max_completion_tokens or body.max_tokens,
            stream=body.stream,
            tools=body.tools,
            tool_choice=body.tool_choice,
        )
    except ValidationError as e:
        first = e.errors()[0]
        raise AppException(f"{'.'.join(map(str, first['loc']))}: {first['msg']}", status_code=400) from e
    extra = {k: v for k, v in (body.model_extra or {}).items() if v is not None and k not in _IGNORED}
    return request, extra


def _to_message(message: dict) -> dict:
    role = message.get("role")
    result = {k: message[k] for k in ("content", "name", "tool_calls", "tool_call_id") if message.get(k) is not None}
    result["role"] = "system" if role == "developer" else role
    if isinstance(result.get("content"), list):
        result["content"] = [_to_part(p) for p in result["content"]]
    return result


def _to_part(part: dict) -> dict:
    if part.get("type") == "text":
        return {"type": "text", "text": part.get("text", "")}
    if part.get("type") == "image_url":
        return {"type": "image_url", "image_url": (part.get("image_url") or {}).get("url")}
    raise AppException(f"Content of type {part.get('type')!r} is not supported", status_code=400)


def to_completion(response: ChatResponse) -> dict:
    message: dict = {"role": "assistant", "content": response.content or None}
    if response.tool_calls:
        message["tool_calls"] = [c.model_dump() for c in response.tool_calls]
    else:
        message["content"] = response.content
    finish = response.finish_reason or ("tool_calls" if response.tool_calls else "stop")
    return {
        "id": f"chatcmpl-{response.id}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": f"{response.provider}/{response.model}",
        "choices": [{"index": 0, "message": message, "finish_reason": finish, "logprobs": None}],
        "usage": _usage(response.input_tokens, response.output_tokens, response.cached_input_tokens),
    }


class ChunkMapper:
    """Turns the gateway's stream events into chat.completion.chunk objects."""

    def __init__(self, completion_id: str, model: str, include_usage: bool):
        self.id = f"chatcmpl-{completion_id}"
        self.created = int(time.time())
        self.model = model
        self.include_usage = include_usage
        self.started = False

    def map(self, event: dict) -> dict | None:
        if "estimated_cost_usd" in event:  # the last event: tokens and cost
            if not self.include_usage:
                return None
            usage = _usage(event["input_tokens"], event["output_tokens"], event["cached_input_tokens"])
            return self._chunk([], usage=usage)
        delta: dict = {}
        if not self.started:
            delta["role"] = "assistant"
            self.started = True
        if event["content"]:
            delta["content"] = event["content"]
        if event.get("tool_calls"):
            delta["tool_calls"] = event["tool_calls"]
        self.model = event.get("model") or self.model
        return self._chunk([{"index": 0, "delta": delta, "finish_reason": event["finish_reason"], "logprobs": None}])

    def _chunk(self, choices: list[dict], **more: object) -> dict:
        return {
            "id": self.id, "object": "chat.completion.chunk", "created": self.created,
            "model": self.model, "choices": choices, **more,
        }


def to_embedding_list(result: UnifiedResponse, encoding: str) -> dict:
    tokens = result.input_tokens or 0
    return {
        "object": "list",
        "model": f"{result.provider}/{result.model}",
        "data": [
            {
                "object": "embedding",
                "index": index,
                "embedding": base64.b64encode(struct.pack(f"<{len(values)}f", *values)).decode()
                if encoding == "base64" else values,
            }
            for index, values in enumerate(result.embeddings or [])
        ],
        "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
    }


def _usage(input_tokens: int | None, output_tokens: int | None, cached: int | None) -> dict:
    return {
        "prompt_tokens": input_tokens or 0,
        "completion_tokens": output_tokens or 0,
        "total_tokens": (input_tokens or 0) + (output_tokens or 0),
        "prompt_tokens_details": {"cached_tokens": cached or 0},
    }
