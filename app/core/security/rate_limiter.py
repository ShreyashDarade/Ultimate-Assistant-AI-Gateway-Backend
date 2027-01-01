"""Token-bucket rate limiter in Redis, shared by every worker and pod."""

import math
import time

from fastapi import HTTPException
from redis.asyncio import Redis
from starlette import status

from app.core.observability.logging_setup import get_logger

logger = get_logger(__name__)

# Refills by elapsed time, then takes `cost` if the bucket allows it. With force=1 it always
# takes, and may go below zero: used for tokens, whose real count is known only afterwards.
_TAKE = """
local capacity, per_second = tonumber(ARGV[1]), tonumber(ARGV[2])
local now, cost, force = tonumber(ARGV[3]), tonumber(ARGV[4]), ARGV[5] == '1'
local data = redis.call('hmget', KEYS[1], 'level', 'at')
local level = tonumber(data[1]) or capacity
local at = tonumber(data[2]) or now
level = math.min(capacity, level + math.max(0, now - at) * per_second)
local allowed = 0
if force or level >= math.max(cost, 1) then
    level = level - cost
    allowed = 1
end
redis.call('hset', KEYS[1], 'level', tostring(level), 'at', tostring(now))
redis.call('expire', KEYS[1], math.ceil((capacity - level) / per_second) + 1)
return {allowed, tostring(level)}
"""


class RateLimiter:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def take(self, user_id: object, bucket: str, per_minute: int, cost: int = 1) -> dict[str, str]:
        """Use up `cost` units, or raise 429. Returns headers that describe what is left.

        cost=0 only checks that something is left.
        """
        allowed, level = await self._run(user_id, bucket, per_minute, cost, force=False)
        headers = {
            "X-RateLimit-Limit": str(per_minute),
            "X-RateLimit-Remaining": str(max(0, int(level))),
        }
        if allowed:
            return headers
        wait = max(1, math.ceil((max(cost, 1) - level) * 60 / per_minute))
        logger.warning("rate_limited", user_id=str(user_id), bucket=bucket)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Your plan allows {per_minute} {bucket.replace('_', ' ')} per minute. "
            f"Try again in {wait} s.",
            headers={**headers, "Retry-After": str(wait)},
        )

    async def charge(self, user_id: object, bucket: str, per_minute: int, cost: int) -> None:
        """Record usage that has already happened."""
        await self._run(user_id, bucket, per_minute, cost, force=True)

    async def _run(
        self, user_id: object, bucket: str, per_minute: int, cost: int, force: bool
    ) -> tuple[bool, float]:
        allowed, level = await self.redis.eval(
            _TAKE, 1, f"ratelimit:{bucket}:{user_id}",
            per_minute, per_minute / 60, time.time(), cost, int(force),
        )
        return bool(int(allowed)), float(level)
 