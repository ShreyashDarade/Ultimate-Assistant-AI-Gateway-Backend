"""Response cache — exact match with per-user partitioning and cache control.

1. Exact cache: hash the request → return cached response
2. Per-user isolation: user_id is part of the cache key
3. Cache bypass: force refresh with bypass flag
4. Stats: track hit/miss rates
"""

import hashlib
import uuid

import orjson
from redis.asyncio import Redis

from app.providers.contracts.provider_schemas import UnifiedRequest

CACHE_TTL = 3600  # 1 hour default


class ChatResponseCache:
    def __init__(self, redis: Redis):
        self.redis = redis

    def key(
        self,
        user_id: uuid.UUID,
        provider: str | None,
        model: str | None,
        routing: str,
        req: UnifiedRequest,
    ) -> str:
        """Everything that can change the answer is part of the key."""
        payload = orjson.dumps([
            str(user_id), provider, model, routing,
            req.messages, req.temperature, req.max_tokens, req.tools, req.tool_choice, req.extra,
        ])
        return f"cache:{hashlib.sha256(payload).hexdigest()}"

    async def get(self, key: str) -> dict | None:
        cached = await self.redis.get(key)
        return orjson.loads(cached) if cached else None

    async def set(self, key: str, response: dict, ttl: int = CACHE_TTL) -> None:
        await self.redis.setex(key, ttl, orjson.dumps(response))

    async def invalidate(self, pattern: str = "cache:*") -> int:
        keys = []
        async for key in self.redis.scan_iter(match=pattern, count=100):
            keys.append(key)
        if keys:
            return await self.redis.delete(*keys)
        return 0

    async def stats(self) -> dict:
        """Return rough cache stats (number of cached entries)."""
        count = 0
        async for _ in self.redis.scan_iter(match="cache:*", count=100):
            count += 1
        return {"cached_entries": count}
