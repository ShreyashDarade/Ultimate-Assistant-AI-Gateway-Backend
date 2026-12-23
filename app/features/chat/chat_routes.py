"""Chat routes — text↔text, streaming SSE + WebSocket."""

from fastapi import APIRouter, Depends, Request, WebSocket

from app.api.dependencies import get_chat_service, get_user_access, rate_limit
from app.db.database_session import async_session_factory
from app.features.auth.token_authentication import authenticate
from app.features.chat.chat_schemas import ChatRequest, ChatResponse
from app.features.chat.chat_service import ChatService
from app.features.chat.chat_streaming import create_sse_response, websocket_chat
from app.features.model_routing.modality_router import ModalityRouter
from app.features.plans.user_access_service import UserAccess

router = APIRouter(prefix="/chat", tags=["chat"], dependencies=[Depends(rate_limit)])
# Separate because the HTTP auth and rate-limit dependencies reject WebSocket connections.
websocket_router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    access: UserAccess = Depends(get_user_access),
    chat_service: ChatService = Depends(get_chat_service),
):
    """The full reply in one response."""
    return await chat_service.chat(req, access)


@router.post("/stream")
async def chat_stream(
    req: ChatRequest,
    request: Request,
    access: UserAccess = Depends(get_user_access),
    chat_service: ChatService = Depends(get_chat_service),
):
    """The reply as server-sent events. The event before [DONE] has its id, tokens and cost."""
    return await create_sse_response(
        chat_service.stream(req, access), request.state.rate_limit_headers
    )


@websocket_router.websocket("/ws")
async def chat_websocket(ws: WebSocket):
    """WebSocket chat. Send one ChatRequest as JSON per message.

    Browsers cannot set headers on a WebSocket, so the token or gateway key is a query parameter.
    """
    state = ws.app.state
    try:
        user_id, gateway_key = await authenticate(ws.query_params.get("token", ""), state.redis)
    except ValueError:
        await ws.close(code=4001, reason="Missing or invalid token")
        return

    async with async_session_factory() as session:
        router = ModalityRouter.create(session, state.registry, state.redis, gateway_key)
        access = await router.meter.access.get(user_id)
        if not access or not access.is_active:
            await ws.close(code=4001, reason="Account not found or disabled")
            return
        await websocket_chat(ws, access, ChatService(router, state.redis), router.meter)
