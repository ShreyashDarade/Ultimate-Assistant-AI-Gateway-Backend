"""The gate every model call passes through: checks limits before, records usage after.

Routing calls it for chat, streaming, images, audio, video and embeddings alike, so no kind of
call can go around a budget.
"""

import json
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from redis.asyncio import Redis

from app.core.exceptions import AuthenticationError, BudgetExceeded
from app.core.observability.logging_setup import get_logger
from app.core.observability.prometheus_metrics import ESTIMATED_COST, TOKENS_USED
from app.core.security.rate_limiter import RateLimiter
from app.db.database_session import async_session_factory
from app.db.models.usage_model import Usage
from app.db.repositories.usage_repository import UsageRepository
from app.features.audit.audit_log_service import AuditEvent, AuditLogService
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext
from app.features.plans.user_access_service import UserAccess, UserAccessService
from app.features.usage.model_pricing import UsageAmounts, cost_of
from app.features.usage.spend_tracker import Budget, SpendTracker, month_start
from app.providers.contracts.provider_schemas import UnifiedRequest

logger = get_logger(__name__)

# Used to reserve money when the caller sets no max_tokens.
TYPICAL_REPLY_TOKENS = 1_000
SMALLEST_AMOUNT = Decimal("0.000001")
CHARS_PER_TOKEN = 4
TOKENS_PER_IMAGE = 1_000
# Speech is usually sent at about 128 kbit/s.
AUDIO_BYTES_PER_SECOND = 16_000
DEFAULT_VIDEO_SECONDS = 5


@dataclass
class MeteredCall:
    access: UserAccess
    provider: str
    model: str
    expected: UsageAmounts
    budgets: list[Budget]
    reserved: Decimal
    started_at: float = field(default_factory=time.monotonic)


class UsageMeter:
    def __init__(self, redis: Redis, gateway_key: GatewayKeyContext | None = None):
        self.redis = redis
        self.gateway_key = gateway_key
        self.access = UserAccessService(redis)
        self.limiter = RateLimiter(redis)
        self.spend = SpendTracker(redis)

    async def begin(
        self, user_id: uuid.UUID, provider: str, model: str, req: UnifiedRequest, output_modality: str
    ) -> MeteredCall:
        """Raises 429 if the plan's tokens are used up, or 402 if the budget is."""
        access = await self._access(user_id)
        await self.limiter.take(user_id, "tokens", access.limits.tokens_per_minute, cost=0)
        expected = expected_usage(req, output_modality)
        reserved = cost_of(provider, model, expected)
        budgets = self._budgets(access)
        await self._reserve(access, budgets, reserved)
        return MeteredCall(access, provider, model, expected, budgets, reserved)

    async def allow_model_call(self, user_id: uuid.UUID) -> UserAccess:
        """Count one WebSocket message against the plan, as rate_limit does for HTTP requests."""
        access = await self._access(user_id)
        await self.limiter.take(user_id, "requests", access.limits.requests_per_minute)
        await self.take_gateway_key_request()
        await self.limiter.take(user_id, "model_calls", access.limits.model_calls_per_minute)
        return access

    async def take_gateway_key_request(self) -> None:
        """Apply the key's own request limit, if it has one."""
        key = self.gateway_key
        if key and key.requests_per_minute:
            await self.limiter.take(key.key_id, "requests_with_this_key", key.requests_per_minute)

    async def ensure_within_budget(self, user_id: uuid.UUID) -> None:
        """For work that is queued now and metered when it runs."""
        access = await self._access(user_id)
        await self._reserve(access, self._budgets(access), Decimal(0))

    async def complete(
        self,
        call: MeteredCall,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_input_tokens: int | None = None,
    ) -> Decimal:
        """Record what the call used. Falls back to the estimate where the provider gave no count."""
        used = call.expected
        if input_tokens is not None:
            used.input_tokens = input_tokens
        if output_tokens is not None:
            used.output_tokens = output_tokens
        used.cached_input_tokens = min(cached_input_tokens or 0, used.input_tokens)
        cost = cost_of(call.provider, call.model, used)
        user_id = call.access.user_id

        try:
            async with async_session_factory() as session:
                await UsageRepository(session).create(Usage(
                    user_id=user_id,
                    gateway_key_id=self.gateway_key.key_id if self.gateway_key else None,
                    team_id=self.gateway_key.team_id if self.gateway_key else None,
                    provider=call.provider,
                    model=call.model,
                    input_tokens=used.input_tokens,
                    cached_input_tokens=used.cached_input_tokens,
                    output_tokens=used.output_tokens,
                    cost=cost,
                    estimated_cost_usd=cost,
                    latency_ms=int((time.monotonic() - call.started_at) * 1000),
                ))
                await session.commit()
        except Exception as e:
            # The user already has an answer; losing it as well would help nobody.
            logger.error("usage_not_recorded", user_id=str(user_id), cost=str(cost), error=repr(e))

        await self.spend.adjust(call.budgets, call.reserved, cost)
        await self.limiter.charge(
            user_id, "tokens", call.access.limits.tokens_per_minute, used.input_tokens + used.output_tokens
        )
        labels = {"provider": call.provider, "model": call.model}
        TOKENS_USED.labels(**labels, direction="input").inc(used.input_tokens)
        TOKENS_USED.labels(**labels, direction="output").inc(used.output_tokens)
        ESTIMATED_COST.labels(**labels).inc(float(cost))
        return cost

    async def cancel(self, call: MeteredCall) -> None:
        """The provider did no work: give the reserved money back."""
        await self.spend.adjust(call.budgets, call.reserved, Decimal(0))

    async def _access(self, user_id: uuid.UUID) -> UserAccess:
        access = await self.access.get(user_id)
        if not access or not access.is_active:
            raise AuthenticationError("Account not found or disabled")
        return access

    def _budgets(self, access: UserAccess) -> list[Budget]:
        """Every limit this call counts towards. Team calls use the team's money, not the member's."""
        key = self.gateway_key
        limits = [("gateway_key", key.key_id, key.key_budget_usd)] if key else []
        if key and key.team_id:
            limits.append(("team", key.team_id, key.team_budget_usd))
        else:
            limits.append(("user", access.user_id, access.monthly_budget_usd))
        return [Budget(kind, id_, limit) for kind, id_, limit in limits if limit is not None]

    async def _reserve(self, access: UserAccess, budgets: list[Budget], amount: Decimal) -> None:
        # Even a free call needs some budget left, so a budget of 0 blocks everything.
        asked = max(amount, SMALLEST_AMOUNT)
        too_small = await self.spend.reserve(budgets, asked)
        if not too_small:
            await self.spend.adjust(budgets, asked, amount)
            return
        first_time = await self.redis.set(
            f"budget_audited:{too_small.kind}:{too_small.id}:{month_start():%Y-%m}", "1", nx=True, ex=31 * 86_400
        )
        if first_time:
            async with async_session_factory() as session:
                await AuditLogService(session).record(
                    AuditEvent.BUDGET_EXCEEDED, access.user_id,
                    budget_of=too_small.kind, id=str(too_small.id), budget_usd=str(too_small.limit),
                )
        raise BudgetExceeded(too_small.kind, too_small.limit)


def expected_usage(req: UnifiedRequest, output_modality: str) -> UsageAmounts:
    options = req.options or {}
    if output_modality == "image":
        return UsageAmounts(images=int(options.get("n") or 1))
    if output_modality == "video":
        return UsageAmounts(video_seconds=float(options.get("duration") or DEFAULT_VIDEO_SECONDS))
    if output_modality == "audio":
        return UsageAmounts(characters=len(req.prompt or ""))
    if req.input_data:
        return UsageAmounts(audio_seconds=len(req.input_data) / AUDIO_BYTES_PER_SECOND)
    output = 0 if output_modality == "vector" else req.max_tokens or TYPICAL_REPLY_TOKENS
    return UsageAmounts(input_tokens=estimate_input_tokens(req), output_tokens=output)


def estimate_input_tokens(req: UnifiedRequest) -> int:
    characters, images = len(req.prompt or "") + sum(map(len, req.inputs or [])), 1 if req.input_url else 0
    for message in req.messages or []:
        content = message.get("content")
        parts = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
        for part in parts:
            if part["type"] == "text":
                characters += len(part["text"])
            else:
                images += 1
        characters += len(json.dumps(message.get("tool_calls") or ""))
    characters += len(json.dumps(req.tools)) if req.tools else 0
    return characters // CHARS_PER_TOKEN + 1 + images * TOKENS_PER_IMAGE
 