"""Chat service — checks a request, routes it, and stores the exchange.

Limits, cost and usage are handled by the usage meter inside the router.
"""

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing

from redis.asyncio import Redis

from app.core.exceptions import NotFoundError
from app.core.observability.prometheus_metrics import CACHE_OPERATIONS
from app.db.database_session import async_session_factory
from app.db.repositories.conversation_repository import ConversationRepository
from app.features.chat.chat_guardrails import (
    ReplyScreener,
    check_injection,
    check_length,
    screen_reply_text,
    screen_request_text,
)
from app.features.chat.chat_message_mapping import (
    features_needed,
    replace_text,
    text_of,
    to_provider_messages,
)
from app.features.chat.chat_response_cache import ChatResponseCache
from app.features.chat.chat_schemas import ChatRequest, ChatResponse
from app.features.model_routing.modality_router import ModalityRouter
from app.features.plans.user_access_service import UserAccess
from app.providers.contracts.provider_schemas import Chunk, UnifiedRequest, UnifiedResponse


class ChatService:
    def __init__(self, router: ModalityRouter, redis: Redis):
        self.router = router
        self.cache = ChatResponseCache(redis)

    async def chat(
        self, req: ChatRequest, access: UserAccess, extra: dict | None = None, store: bool = True
    ) -> ChatResponse:
        """`extra` holds other OpenAI-style settings. store=False keeps no conversation."""
        start = time.monotonic()
        provider_req = self._prepare(req, access, extra)

        # Only deterministic requests can be answered from the cache.
        cache_key = None
        if req.temperature == 0 and not req.bypass_cache:
            cache_key = self.cache.key(access.user_id, req.provider, req.model, req.routing, provider_req)
            cached = await self.cache.get(cache_key)
            CACHE_OPERATIONS.labels(operation="hit" if cached else "miss").inc()
            if cached:
                latency_ms = int((time.monotonic() - start) * 1000)
                return ChatResponse(**{**cached, "latency_ms": latency_ms, "cached": True})

        conversation_id = await self._owned_conversation_id(req.conversation_id, access.user_id)
        result = await self.router.route(
            provider_req, access.user_id, "text", "text",
            preferred_provider=req.provider,
            preferred_model=req.model,
            strategy=req.routing,
            needs=features_needed(provider_req.messages, bool(req.tools)),
        )
        result.content = screen_reply_text(result.content or "")
        if store:
            conversation_id = await self._store(conversation_id, access.user_id, provider_req, result)
        response = ChatResponse(
            id=str(conversation_id or uuid.uuid4()),
            content=result.content or "",
            model=result.model or "",
            provider=result.provider or "",
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            latency_ms=result.latency_ms,
            estimated_cost_usd=result.estimated_cost_usd,
            tool_calls=result.tool_calls,
            finish_reason=result.finish_reason,
            cached_input_tokens=result.cached_input_tokens,
        )
        if cache_key:
            await self.cache.set(cache_key, response.model_dump(mode="json"))
        return response

    async def stream(
        self, req: ChatRequest, access: UserAccess, extra: dict | None = None, store: bool = True
    ) -> AsyncIterator[dict]:
        """Yield the reply piece by piece, then one last event with its id, tokens and cost."""
        provider_req = self._prepare(req, access, extra).model_copy(update={"stream": True})
        conversation_id = await self._owned_conversation_id(req.conversation_id, access.user_id)
        whole = UnifiedResponse(content="")
        calls: dict[int, dict] = {}
        model = req.model
        screener = ReplyScreener()

        chunks = self.router.route_stream(
            provider_req, access.user_id,
            preferred_provider=req.provider,
            preferred_model=req.model,
            strategy=req.routing,
            needs=features_needed(provider_req.messages, bool(req.tools)),
        )
        async with aclosing(chunks):
            async for chunk in chunks:
                # Held-back text has to go out before anything that ends the reply.
                ending = chunk.finish_reason or chunk.estimated_cost_usd is not None
                chunk.content = screener.feed(chunk.content) + (screener.finish() if ending else "")
                _add_chunk(whole, calls, chunk)
                model = chunk.model or model
                if chunk.content or chunk.finish_reason or chunk.tool_calls:
                    event = {"content": chunk.content, "finish_reason": chunk.finish_reason, "model": chunk.model}
                    if chunk.tool_calls:
                        event["tool_calls"] = chunk.tool_calls
                    yield event

        whole.model = model
        whole.tool_calls = [calls[i] for i in sorted(calls)] or None
        if store:
            conversation_id = await self._store(conversation_id, access.user_id, provider_req, whole)
        yield {
            "conversation_id": str(conversation_id) if conversation_id else None,
            "model": whole.model,
            "provider": whole.provider,
            "input_tokens": whole.input_tokens,
            "output_tokens": whole.output_tokens,
            "cached_input_tokens": whole.cached_input_tokens,
            "estimated_cost_usd": whole.estimated_cost_usd,
        }

    def _prepare(self, req: ChatRequest, access: UserAccess, extra: dict | None) -> UnifiedRequest:
        messages = to_provider_messages(req.messages)
        # The whole conversation is checked: all of it is sent, and paid for.
        check_length("\n".join(text_of(m) for m in messages), access.limits.max_input_tokens)
        for message in messages:
            # Instructions from the app itself are trusted. Tool results are not: they can carry
            # text from web pages and documents.
            if message["role"] in ("user", "tool"):
                check_injection(text_of(message))
            if message["role"] != "system":
                replace_text(message, screen_request_text)
        cap = access.limits.max_output_tokens
        return UnifiedRequest(
            messages=messages,
            model=req.model,
            temperature=req.temperature,
            max_tokens=min(req.max_tokens or cap, cap) if cap else req.max_tokens,
            tools=[t.model_dump(exclude_none=True) for t in req.tools] if req.tools else None,
            tool_choice=req.tool_choice,
            extra=extra or {},
        )

    async def _owned_conversation_id(
        self, conversation_id: str | None, user_id: uuid.UUID
    ) -> uuid.UUID | None:
        if not conversation_id:
            return None
        try:
            conv_id = uuid.UUID(conversation_id)
        except ValueError:
            raise NotFoundError("Conversation", conversation_id) from None
        async with async_session_factory() as session:
            if not await ConversationRepository(session).exists(conv_id, user_id):
                raise NotFoundError("Conversation", conversation_id)
        return conv_id

    async def _store(
        self,
        conversation_id: uuid.UUID | None,
        user_id: uuid.UUID,
        req: UnifiedRequest,
        reply: UnifiedResponse,
    ) -> uuid.UUID:
        """Save the new messages and the reply. Uses its own session: none is held while waiting."""
        async with async_session_factory() as session:
            conversations = ConversationRepository(session)
            if not conversation_id:
                conversation_id = (await conversations.create(user_id)).id
            for message in _new_messages(req.messages or []):
                await conversations.add_message(conversation_id, message["role"], text_of(message))
            await conversations.add_message(
                conversation_id, "assistant", reply.content or "",
                model_used=reply.model,
                provider_used=reply.provider,
                input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens,
                tool_calls=reply.tool_calls,
            )
            await session.commit()
        return conversation_id


def _new_messages(messages: list[dict]) -> list[dict]:
    """The last message, or all tool results at the end. Earlier ones are already stored."""
    start = len(messages) - 1
    while start > 0 and messages[start]["role"] == messages[start - 1]["role"] == "tool":
        start -= 1
    return messages[start:]


def _add_chunk(whole: UnifiedResponse, calls: dict[int, dict], chunk: Chunk) -> None:
    whole.content = (whole.content or "") + chunk.content
    whole.provider = chunk.provider or whole.provider
    whole.input_tokens = chunk.input_tokens if chunk.input_tokens is not None else whole.input_tokens
    whole.output_tokens = chunk.output_tokens if chunk.output_tokens is not None else whole.output_tokens
    whole.cached_input_tokens = chunk.cached_input_tokens or whole.cached_input_tokens
    whole.estimated_cost_usd = chunk.estimated_cost_usd
    for position, part in enumerate(chunk.tool_calls or []):
        # The id and name come only with the first piece of a call; the arguments come in pieces.
        call = calls.setdefault(
            part.get("index", position),
            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
        )
        function = part.get("function") or {}
        call["id"] = part.get("id") or call["id"]
        call["function"]["name"] = function.get("name") or call["function"]["name"]
        call["function"]["arguments"] += function.get("arguments") or ""
