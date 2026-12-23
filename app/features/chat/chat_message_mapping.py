"""Turns chat messages into the form providers receive: OpenAI-style dictionaries."""

from collections.abc import Callable

from app.core.exceptions import AppException
from app.features.chat.chat_schemas import ChatMessage


def to_provider_messages(messages: list[ChatMessage]) -> list[dict]:
    return [_to_provider_message(m) for m in messages]


def features_needed(messages: list[dict], has_tools: bool) -> frozenset[str]:
    """What a provider must support to answer these messages, besides text."""
    needs = set()
    if has_tools or any(m["role"] == "tool" or m.get("tool_calls") for m in messages):
        needs.add("tools")
    if any(isinstance(m["content"], list) for m in messages):
        needs.add("images")
    return frozenset(needs)


def text_of(message: dict) -> str:
    content = message["content"]
    if isinstance(content, list):
        return " ".join(p["text"] for p in content if p["type"] == "text")
    return content or ""


def replace_text(message: dict, change: Callable[[str], str]) -> None:
    """Rewrite the text of a message in place; images stay as they are."""
    content = message["content"]
    if isinstance(content, str):
        message["content"] = change(content)
    for part in content if isinstance(content, list) else []:
        if part["type"] == "text":
            part["text"] = change(part["text"])


def _to_provider_message(message: ChatMessage) -> dict:
    result: dict = {"role": message.role, "content": _to_provider_content(message)}
    if message.tool_calls:
        result["tool_calls"] = [c.model_dump() for c in message.tool_calls]
    if message.role == "tool":
        if not message.tool_call_id:
            raise AppException("A tool message needs the tool_call_id it answers", status_code=422)
        result["tool_call_id"] = message.tool_call_id
    if message.name:
        result["name"] = message.name
    return result


def _to_provider_content(message: ChatMessage) -> str | list[dict] | None:
    if not isinstance(message.content, list):
        return message.content
    parts: list[dict] = []
    for part in message.content:
        if part.type == "text" and part.text:
            parts.append({"type": "text", "text": part.text})
        elif part.type == "image_url" and part.image_url:
            parts.append({"type": "image_url", "image_url": {"url": part.image_url}})
        elif part.type in ("audio", "file"):
            raise AppException(
                f"Chat does not accept {part.type} parts. Transcribe audio with /audio/stt, "
                "and send the parsed_text of a file from /files.",
                status_code=422,
            )
    if all(p["type"] == "text" for p in parts):
        return "\n".join(p["text"] for p in parts)  # every provider accepts plain text
    return parts
