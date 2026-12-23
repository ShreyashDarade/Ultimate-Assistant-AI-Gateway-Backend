"""Running monthly spend per user, gateway key and team, kept in Redis so a budget can be checked before a call.

Money is reserved before a call and corrected after it, so parallel requests cannot together
pass the budget. The database stays the source of truth: the counter expires every hour and is
rebuilt from it, which also clears anything left reserved by a crashed process.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from redis.asyncio import Redis

from app.db.database_session import async_session_factory
from app.db.repositories.usage_repository import UsageRepository

COUNTER_SECONDS = 3600
_MICRO = 1_000_000

# Checks every budget first and only then adds to all of them, so a refusal changes nothing.
# Returns 0 if reserved, i if budget i is too small, -i if counter i has to be loaded.
_RESERVE = """
for i, key in ipairs(KEYS) do
    local spent = redis.call('get', key)
    if not spent then return -i end
    if tonumber(spent) + tonumber(ARGV[1]) > tonumber(ARGV[i + 1]) then return i end
end
for _, key in ipairs(KEYS) do redis.call('incrby', key, ARGV[1]) end
return 0
"""
# Only touches live counters: creating one here would lose the spend from before it expired.
_ADJUST = """
for _, key in ipairs(KEYS) do
    if redis.call('exists', key) == 1 then redis.call('incrby', key, ARGV[1]) end
end
"""


@dataclass(frozen=True)
class Budget:
    """One monthly limit that a call has to fit in."""

    kind: Literal["user", "gateway_key", "team"]
    id: uuid.UUID
    limit: Decimal


def month_start() -> datetime:
    return datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


class SpendTracker:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def reserve(self, budgets: list[Budget], amount: Decimal) -> Budget | None:
        """Set money aside in every budget. Returns the one that is too small, if any."""
        if not budgets:
            return None
        keys = [_key(b) for b in budgets]
        limits = [_micros(b.limit) for b in budgets]
        while True:
            result = await self.redis.eval(_RESERVE, len(keys), *keys, _micros(amount), *limits)
            if result == 0:
                return None
            if result > 0:
                return budgets[result - 1]
            await self._load(budgets[-result - 1])

    async def adjust(self, budgets: list[Budget], reserved: Decimal, actual: Decimal) -> None:
        if budgets:
            keys = [_key(b) for b in budgets]
            await self.redis.eval(_ADJUST, len(keys), *keys, _micros(actual) - _micros(reserved))

    async def _load(self, budget: Budget) -> None:
        async with async_session_factory() as session:
            usage = UsageRepository(session)
            total = {
                "user": usage.total_cost,
                "gateway_key": usage.total_gateway_key_cost,
                "team": usage.total_team_cost,
            }[budget.kind]
            spent = await total(budget.id, month_start())
        await self.redis.set(_key(budget), _micros(spent), ex=COUNTER_SECONDS, nx=True)


def _key(budget: Budget) -> str:
    return f"spend:{budget.kind}:{budget.id}:{month_start():%Y-%m}"


def _micros(amount: Decimal) -> int:
    return int((amount * _MICRO).to_integral_value())
