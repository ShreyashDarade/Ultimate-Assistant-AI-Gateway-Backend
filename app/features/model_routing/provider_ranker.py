"""Orders the models a request could use, by price, speed and reliability.

Speed and error rates are measured from real calls and shared through Redis.
"""

import statistics
import time
from typing import Literal

from redis.asyncio import Redis

from app.features.usage.model_pricing import UsageAmounts, cost_of

RoutingStrategy = Literal["balanced", "price", "latency"]

WINDOW_SECONDS = 300  # error rates look back 5 to 10 minutes
STATS_SECONDS = 3600
MIN_CALLS_TO_JUDGE = 5
DEFAULT_LATENCY_MS = 1_000.0
# So that a free model does not beat every other one however slow it is.
LOWEST_PRICE = 0.0001

_SAMPLE = {
    "text": UsageAmounts(input_tokens=1000, output_tokens=1000),
    "vector": UsageAmounts(input_tokens=1000),
    "image": UsageAmounts(images=1),
    "audio": UsageAmounts(characters=1000),
    "video": UsageAmounts(video_seconds=5),
}


class ProviderRanker:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def rank(
        self,
        candidates: list[tuple[str, str]],
        output_modality: str,
        strategy: RoutingStrategy = "balanced",
    ) -> list[tuple[str, str]]:
        """Best first.

        "balanced" weighs price against speed, but only between each provider's preferred models.
        Otherwise the cheapest tiny model on the key would answer everything. "price" and
        "latency" are explicit choices, so they consider every model.
        """
        if len(candidates) < 2:
            return candidates
        latency = await self._latencies(candidates)
        reliability = await self._reliability_tiers({p for p, _ in candidates})
        typical = statistics.median(latency.values()) if latency else DEFAULT_LATENCY_MS
        place: dict[str, int] = {}

        scored = []
        for provider, model in candidates:
            position = place[provider] = place.get(provider, -1) + 1
            speed = latency.get((provider, model), typical)
            price = max(float(cost_of(provider, model, _SAMPLE[output_modality])), LOWEST_PRICE)
            score = {
                "balanced": (position, price * speed),
                "price": (price, speed),
                "latency": (speed, price),
            }[strategy]
            scored.append(((reliability[provider], *score), (provider, model)))
        scored.sort(key=lambda item: item[0])
        return [candidate for _, candidate in scored]

    async def record(self, provider: str, model: str, latency_ms: int | None) -> None:
        """latency_ms is None for a call that failed because of the provider."""
        slot = int(time.time() // WINDOW_SECONDS)
        counter = f"routing:{'errors' if latency_ms is None else 'calls'}:{provider}:{slot}"
        pipe = self.redis.pipeline()
        pipe.incr(counter)
        pipe.expire(counter, WINDOW_SECONDS * 2)
        if latency_ms is not None:
            key = f"routing:latency:{provider}:{model}"
            previous = await self.redis.get(key)
            average = latency_ms if previous is None else float(previous) * 0.7 + latency_ms * 0.3
            pipe.setex(key, STATS_SECONDS, round(average, 1))
        await pipe.execute()

    async def _latencies(self, candidates: list[tuple[str, str]]) -> dict[tuple[str, str], float]:
        values = await self.redis.mget([f"routing:latency:{p}:{m}" for p, m in candidates])
        return {c: float(v) for c, v in zip(candidates, values, strict=True) if v is not None}

    async def _reliability_tiers(self, providers: set[str]) -> dict[str, int]:
        """0: at least 95% of recent calls worked. 1: at least 80%. 2: fewer, so a last resort."""
        slot = int(time.time() // WINDOW_SECONDS)
        names = sorted(providers)
        keys = [f"routing:{kind}:{p}:{s}" for p in names for kind in ("calls", "errors") for s in (slot, slot - 1)]
        values = [int(v or 0) for v in await self.redis.mget(keys)]
        tiers = {}
        for i, provider in enumerate(names):
            worked, failed = sum(values[i * 4 : i * 4 + 2]), sum(values[i * 4 + 2 : i * 4 + 4])
            total = worked + failed
            share = worked / total if total >= MIN_CALLS_TO_JUDGE else 1
            tiers[provider] = 0 if share >= 0.95 else 1 if share >= 0.8 else 2
        return tiers
