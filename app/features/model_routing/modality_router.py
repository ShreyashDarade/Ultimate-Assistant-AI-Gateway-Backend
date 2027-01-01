"""Modality router — picks a model for a request and calls it.

1. Find the (provider, model) pairs the user's own keys can use
2. Apply the caller's provider / model preference
3. Order them by price, speed and reliability
4. Pass the usage meter, call the provider, and fail over to the next if it fails
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AppException,
    CapabilityNotSupported,
    ProviderError,
    ProviderKeyMissing,
    ProviderUnavailable,
)
from app.core.observability.logging_setup import get_logger
from app.core.observability.prometheus_metrics import PROVIDER_LATENCY, PROVIDER_REQUEST_COUNT
from app.db.repositories.api_key_repository import ApiKeyRepository
from app.features.api_keys.api_key_service import ApiKeyService
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext
from app.features.model_catalog.model_catalog_service import ModelCatalogService
from app.features.model_routing.provider_ranker import ProviderRanker, RoutingStrategy
from app.features.usage.usage_meter import CHARS_PER_TOKEN, UsageMeter
from app.providers.contracts.base_provider import (
    BaseProvider,
    ChatCapable,
    EmbedCapable,
    ImageGenCapable,
    STTCapable,
    TTSCapable,
    VideoGenCapable,
    VisionCapable,
)
from app.providers.contracts.capabilities import Modality
from app.providers.contracts.provider_schemas import (
    Chunk,
    MediaResult,
    UnifiedRequest,
    UnifiedResponse,
)
from app.providers.registry.provider_registry import ProviderRegistry
from app.providers.resilience.circuit_breaker import circuit_breaker
from app.providers.resilience.retry_policy import to_provider_error

logger = get_logger(__name__)

# A key can list dozens of models; do not try them all while the caller waits.
MAX_ATTEMPTS = 5

_running: set[asyncio.Task] = set()


async def _finish(work: Coroutine) -> None:
    """Run bookkeeping to the end even if the client has gone and this request is cancelled."""
    task = asyncio.create_task(work)
    _running.add(task)
    task.add_done_callback(_running.discard)
    await asyncio.shield(task)


# Mistakes in the request itself. The caller has to see these to fix them.
_CALLER_ERRORS = {400, 404, 413, 422, 429}


def _final_error(last: ProviderError) -> ProviderError:
    status_code = last.status_code if last.status_code in _CALLER_ERRORS else 502
    return ProviderError("all", f"All providers failed. Last error: {last}", status_code)


@dataclass
class _Attempt:
    provider: BaseProvider
    model: str
    metric_model: str
    req: UnifiedRequest


class ModalityRouter:
    def __init__(
        self,
        registry: ProviderRegistry,
        key_service: ApiKeyService,
        catalog: ModelCatalogService,
        meter: UsageMeter,
        ranker: ProviderRanker,
    ):
        self.registry = registry
        self.key_service = key_service
        self.catalog = catalog
        self.meter = meter
        self.ranker = ranker

    @classmethod
    def create(
        cls,
        session: AsyncSession,
        registry: ProviderRegistry,
        redis: Redis,
        gateway_key: GatewayKeyContext | None = None,
    ) -> "ModalityRouter":
        key_service = ApiKeyService(ApiKeyRepository(session), redis)
        catalog = ModelCatalogService(registry, key_service, redis)
        return cls(registry, key_service, catalog, UsageMeter(redis, gateway_key), ProviderRanker(redis))

    async def route(
        self,
        req: UnifiedRequest,
        user_id: uuid.UUID,
        input_modality: str,
        output_modality: str,
        preferred_provider: str | None = None,
        preferred_model: str | None = None,
        strategy: RoutingStrategy = "balanced",
        needs: frozenset[str] = frozenset(),
    ) -> UnifiedResponse | MediaResult:
        attempts = await self._plan(
            req, user_id, input_modality, output_modality, preferred_provider, preferred_model, strategy, needs
        )
        modality = f"{input_modality}→{output_modality}"
        last_error: ProviderError | None = None
        for attempt in attempts:
            name = attempt.provider.name
            api_key = await self._api_key(user_id, name)
            call = await self.meter.begin(user_id, name, attempt.model, attempt.req, output_modality)
            start = time.monotonic()
            try:
                result = await self._dispatch(
                    attempt.provider, attempt.req, api_key, input_modality, output_modality
                )
            except asyncio.CancelledError:
                # The provider may still finish and bill for it.
                await _finish(self.meter.complete(call))
                raise
            except Exception as e:
                await self.meter.cancel(call)
                last_error = to_provider_error(name, e)
                await self._record_failure(user_id, attempt, modality, last_error)
                continue

            latency_ms = int((time.monotonic() - start) * 1000)
            await self._record_success(attempt, modality, latency_ms)
            if isinstance(result, UnifiedResponse):
                result.provider = name
                cost = await self.meter.complete(
                    call, result.input_tokens, result.output_tokens, result.cached_input_tokens
                )
            else:
                cost = await self.meter.complete(call)
            result.latency_ms = latency_ms
            result.estimated_cost_usd = float(cost)
            return result

        raise _final_error(last_error)

    async def route_stream(
        self,
        req: UnifiedRequest,
        user_id: uuid.UUID,
        preferred_provider: str | None = None,
        preferred_model: str | None = None,
        strategy: RoutingStrategy = "balanced",
        needs: frozenset[str] = frozenset(),
    ) -> AsyncIterator[Chunk]:
        """Stream a chat reply. Can fail over until the first piece has been sent."""
        attempts = await self._plan(
            req, user_id, "text", "text", preferred_provider, preferred_model, strategy, needs
        )
        last_error: ProviderError | None = None
        for attempt in attempts:
            name = attempt.provider.name
            api_key = await self._api_key(user_id, name)
            call = await self.meter.begin(user_id, name, attempt.model, attempt.req, "text")
            start = time.monotonic()
            tokens_in: int | None = None
            tokens_out: int | None = None
            tokens_cached: int | None = None
            characters = 0
            started = metered = False
            try:
                if await circuit_breaker.is_open(name):
                    raise ProviderUnavailable(name)
                async for chunk in attempt.provider.stream_chat(attempt.req, api_key):
                    if not started:
                        started = True
                        latency_ms = int((time.monotonic() - start) * 1000)  # time to first piece
                    tokens_in = chunk.input_tokens if chunk.input_tokens is not None else tokens_in
                    tokens_out = chunk.output_tokens if chunk.output_tokens is not None else tokens_out
                    tokens_cached = chunk.cached_input_tokens or tokens_cached
                    characters += len(chunk.content)
                    chunk.provider = name
                    yield chunk
                if not started:
                    raise ProviderError(name, "The provider sent an empty reply")
                await circuit_breaker.record_success(name)
                await self._record_success(attempt, "text→text", latency_ms)
                metered = True
                if tokens_out is None:
                    tokens_out = characters // CHARS_PER_TOKEN + 1
                cost = await self.meter.complete(call, tokens_in, tokens_out, tokens_cached)
                yield Chunk(
                    content="", provider=name, input_tokens=call.expected.input_tokens,
                    output_tokens=tokens_out, cached_input_tokens=tokens_cached, estimated_cost_usd=float(cost),
                )
                return
            except Exception as e:
                last_error = to_provider_error(name, e)
                if last_error.status_code >= 500 and not isinstance(last_error, ProviderUnavailable):
                    await circuit_breaker.record_failure(name)
                await self._record_failure(user_id, attempt, "text→text", last_error)
                if started:
                    raise last_error from e  # half a reply is out; another model cannot continue it
            finally:
                if metered:
                    pass
                elif started:
                    # The client left or the stream broke part-way: what was sent is still charged.
                    sent = max(tokens_out or 0, characters // CHARS_PER_TOKEN + 1)
                    await _finish(self.meter.complete(call, tokens_in, sent, tokens_cached))
                else:
                    await _finish(self.meter.cancel(call))

        raise _final_error(last_error)

    async def _plan(
        self,
        req: UnifiedRequest,
        user_id: uuid.UUID,
        input_modality: str,
        output_modality: str,
        preferred_provider: str | None,
        preferred_model: str | None,
        strategy: RoutingStrategy,
        needs: frozenset[str],
    ) -> list[_Attempt]:
        if not self.registry.get_capable_providers(input_modality, output_modality):
            raise CapabilityNotSupported(input_modality, output_modality)
        available = await self.catalog.find_candidates(
            user_id, input_modality, output_modality, needs_images="images" in needs
        )
        if preferred_provider:
            # Never send it elsewhere instead: which company sees the data is the caller's choice.
            available = [(p, m) for p, m in available if p == preferred_provider]
            if not available:
                raise ProviderKeyMissing(preferred_provider)
        key = self.meter.gateway_key
        if key:
            available = [(p, m) for p, m in available if key.allows(p, m)]
            if not available or (preferred_model and not any(key.allows(p, preferred_model) for p, _ in available)):
                raise AppException("This gateway key is not allowed to use that model", status_code=403)

        if req.extra and output_modality == "text":
            understood = [
                (p, m) for p, m in available
                if (known := self.registry.providers[p].chat_settings) is None or req.extra.keys() <= known
            ]
            if not understood:
                raise AppException(
                    f"Not supported by {', '.join(dict.fromkeys(p for p, _ in available))}: "
                    f"{', '.join(sorted(req.extra))}", status_code=400,
                )
            available = understood

        if needs:
            able = [(p, m) for p, m in available if needs <= self.registry.providers[p].chat_features]
            if not able:
                tried = ", ".join(dict.fromkeys(p for p, _ in available)) or "your keys"
                raise AppException(
                    f"Chat with {' and '.join(sorted(needs))} is not available on: {tried}", status_code=400
                )
            available = able

        unlisted = False
        if preferred_model:
            listed = [(p, m) for p, m in available if m == preferred_model]
            # It may be an alias. Try it once per provider, not once per listed model.
            unlisted = not listed
            available = listed or [(p, preferred_model) for p in dict.fromkeys(p for p, _ in available)]

        ranked = await self.ranker.rank(available, output_modality, strategy)
        return [
            _Attempt(
                provider=self.registry.providers[p],
                model=m,
                # Callers can name anything, so unlisted names share one metric label.
                metric_model="unlisted" if unlisted else m,
                # Each provider gets its own model id, or failover sends the wrong one.
                req=req.model_copy(update={"model": m}),
            )
            for p, m in ranked[:MAX_ATTEMPTS]
        ]

    async def _api_key(self, user_id: uuid.UUID, provider: str) -> str:
        api_key = await self.key_service.get_decrypted_key(user_id, provider)
        await self.key_service.release_connection()
        return api_key

    async def _record_success(self, attempt: _Attempt, modality: str, latency_ms: int) -> None:
        name, model = attempt.provider.name, attempt.metric_model
        PROVIDER_REQUEST_COUNT.labels(provider=name, model=model, modality=modality, status="success").inc()
        PROVIDER_LATENCY.labels(provider=name, model=model).observe(latency_ms / 1000)
        await self.ranker.record(name, attempt.model, latency_ms)
        logger.info("routed", provider=name, model=attempt.model, latency_ms=latency_ms)

    async def _record_failure(
        self, user_id: uuid.UUID, attempt: _Attempt, modality: str, error: ProviderError
    ) -> None:
        name = attempt.provider.name
        PROVIDER_REQUEST_COUNT.labels(
            provider=name, model=attempt.metric_model, modality=modality, status="error"
        ).inc()
        # A 4xx is about this user's key or request, so it says nothing about the provider.
        if error.status_code >= 500 and not isinstance(error, ProviderUnavailable):
            await self.ranker.record(name, attempt.model, None)
        await self.catalog.record_refusal(user_id, name, attempt.model, error.status_code)
        logger.warning("provider_failed", provider=name, model=attempt.model, error=str(error))

    async def _dispatch(
        self,
        provider: BaseProvider,
        req: UnifiedRequest,
        api_key: str,
        input_mod: str,
        output_mod: str,
    ) -> UnifiedResponse | MediaResult:
        in_m, out_m = Modality(input_mod), Modality(output_mod)

        if in_m == Modality.TEXT and out_m == Modality.TEXT:
            if not isinstance(provider, ChatCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            return await provider.chat(req, api_key)

        if in_m == Modality.TEXT and out_m == Modality.IMAGE:
            if not isinstance(provider, ImageGenCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            count = int((req.options or {}).get("n") or 1)
            images = await asyncio.gather(*(provider.text_to_image(req, api_key) for _ in range(count)))
            images[0].file_urls = [image.file_url for image in images]
            return images[0]

        if in_m == Modality.IMAGE and out_m == Modality.TEXT:
            if not isinstance(provider, VisionCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            return await provider.image_to_text(req, api_key)

        if in_m == Modality.TEXT and out_m == Modality.AUDIO:
            if not isinstance(provider, TTSCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            return await provider.text_to_speech(req, api_key)

        if in_m == Modality.AUDIO and out_m == Modality.TEXT:
            if not isinstance(provider, STTCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            return await provider.speech_to_text(req, api_key)

        if in_m == Modality.TEXT and out_m == Modality.VECTOR:
            if not isinstance(provider, EmbedCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            return await provider.embed(req, api_key)

        if in_m == Modality.TEXT and out_m == Modality.VIDEO:
            if not isinstance(provider, VideoGenCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            return await provider.text_to_video(req, api_key)

        if in_m == Modality.IMAGE and out_m == Modality.VIDEO:
            if not isinstance(provider, VideoGenCapable):
                raise CapabilityNotSupported(input_mod, output_mod)
            return await provider.image_to_video(req, api_key)

        raise CapabilityNotSupported(input_mod, output_mod)
 