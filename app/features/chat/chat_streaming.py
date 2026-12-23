"""Sends a chat stream to the client as server-sent events or over a WebSocket."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing

import orjson
from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from starlette.responses import StreamingResponse

from app.core.exceptions import AppException
from app.core.observability.logging_setup import get_logger
from app.core.observability.prometheus_metrics import ACTIVE_WEBSOCKETS
from app.features.chat.chat_schemas import ChatRequest
from app.features.chat.chat_service import ChatService
from app.features.plans.user_access_service import UserAccess
from app.features.usage.usage_meter import UsageMeter

logger = get_logger(__name__)

# Proxies close connections that stay silent; a model can think for longer than they wait.
HEARTBEAT_SECONDS = 15


async def create_sse_response(
    events: AsyncIterator[dict],
    headers: dict[str, str],
    format_error: Callable[[str], dict] = lambda message: {"error": message},
) -> StreamingResponse:
    # Wait for the first event, so that a request that cannot start gets a proper error status.
    first = await anext(events)
    return StreamingResponse(
        _to_sse(first, events, format_error),
        media_type="text/event-stream",
        headers={**headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_stopping: set[asyncio.Task] = set()


async def _stop(pending: asyncio.Future, events: AsyncIterator[dict]) -> None:
    pending.cancel()
    await asyncio.wait({pending})
    await events.aclose()


async def _to_sse(
    first: dict, events: AsyncIterator[dict], format_error: Callable[[str], dict]
) -> AsyncIterator[bytes]:
    yield b"data: " + orjson.dumps(first) + b"\n\n"
    pending = asyncio.ensure_future(anext(events, None))
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=HEARTBEAT_SECONDS)
            if not done:
                yield b": keepalive\n\n"
                continue
            event = pending.result()
            if event is None:
                break
            yield b"data: " + orjson.dumps(event) + b"\n\n"
            pending = asyncio.ensure_future(anext(events, None))
    except Exception as e:
        logger.warning("sse_stream_error", error=str(e))
        yield b"data: " + orjson.dumps(format_error(_message(e))) + b"\n\n"
    finally:
        # Reached early if the client leaves: stop the provider call too. This runs on its own,
        # because the server cancels everything the request itself still waits for.
        task = asyncio.create_task(_stop(pending, events))
        _stopping.add(task)
        task.add_done_callback(_stopping.discard)
    yield b"data: [DONE]\n\n"


async def websocket_chat(ws: WebSocket, access: UserAccess, chat: ChatService, meter: UsageMeter) -> None:
    """Each message received is one chat request; its reply is streamed back."""
    await ws.accept()
    ACTIVE_WEBSOCKETS.inc()
    try:
        while True:
            raw = await ws.receive_text()
            try:
                req = ChatRequest.model_validate(json.loads(raw))
                current = await meter.allow_model_call(access.user_id)
                async with aclosing(chat.stream(req, current)) as events:
                    async for event in events:
                        await ws.send_bytes(orjson.dumps(event))
                await ws.send_bytes(orjson.dumps({"done": True}))
            except (ValidationError, json.JSONDecodeError, AppException, HTTPException) as e:
                await ws.send_json({"error": _message(e), "done": True})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.exception("websocket_error", error=str(e))
    finally:
        ACTIVE_WEBSOCKETS.dec()


def _message(error: Exception) -> str:
    if isinstance(error, AppException):
        return error.message
    if isinstance(error, HTTPException):
        return str(error.detail)
    if isinstance(error, ValidationError):
        return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())
    if isinstance(error, json.JSONDecodeError):
        return "Send one JSON object per message"
    return "The reply was interrupted"
