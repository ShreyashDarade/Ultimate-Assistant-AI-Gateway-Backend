"""Circuit breaker for provider calls.

State lives in Redis so every worker and pod sees the same provider health.
It moves through three states: closed → open → half-open → closed.
"""

import time

from redis.asyncio import Redis

from app.core.observability.logging_setup import get_logger

logger = get_logger(__name__)


class CircuitBreaker:
    """Redis-backed circuit breaker with half-open state.

    States:
      - CLOSED: requests flow normally.
      - OPEN: all requests fail-fast for `recovery_timeout` seconds.
      - HALF_OPEN: one probe request is allowed through. If it succeeds,
        the circuit closes; if it fails, it re-opens.
    """

    def __init__(
        self,
        redis: Redis | None = None,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
    ):
        self.redis = redis
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout

        # In-process fallback (used when Redis is not available).
        self._failures: dict[str, int] = {}
        self._last_failure: dict[str, float] = {}
        self._open: dict[str, bool] = {}
        self._disabled: set[str] = set()

    # ── Public API ──────────────────────────────────

    async def state(self, provider: str) -> str:
        """Current state for display. Unlike is_open(), never claims the recovery probe."""
        if await self._is_disabled(provider):
            return "disabled"
        if not self.redis:
            return "open" if self._local_is_open(provider) else "closed"
        return await self.redis.get(f"cb:state:{provider}") or "closed"

    async def disable(self, provider: str) -> None:
        """Block a provider until enable() is called."""
        self._disabled.add(provider)
        if self.redis:
            await self.redis.set(f"cb:disabled:{provider}", "1")

    async def enable(self, provider: str) -> None:
        self._disabled.discard(provider)
        if self.redis:
            await self.redis.delete(f"cb:disabled:{provider}")
        await self.record_success(provider)

    async def _is_disabled(self, provider: str) -> bool:
        if self.redis:
            return bool(await self.redis.exists(f"cb:disabled:{provider}"))
        return provider in self._disabled

    async def is_open(self, provider: str) -> bool:
        if await self._is_disabled(provider):
            return True
        if self.redis:
            return await self._redis_is_open(provider)
        return self._local_is_open(provider)

    async def record_success(self, provider: str) -> None:
        if self.redis:
            await self._redis_record_success(provider)
        else:
            self._local_record_success(provider)

    async def record_failure(self, provider: str) -> None:
        if self.redis:
            await self._redis_record_failure(provider)
        else:
            self._local_record_failure(provider)

    # ── Redis-backed implementation ─────────────────

    async def _redis_is_open(self, provider: str) -> bool:
        state = await self.redis.get(f"cb:state:{provider}")
        if state == "open":
            last_fail = await self.redis.get(f"cb:last_fail:{provider}")
            elapsed = time.time() - float(last_fail or 0)
            if elapsed > self.recovery_timeout:
                # Transition to half-open: allow one probe request.
                await self.redis.setex(
                    f"cb:state:{provider}", int(self.recovery_timeout), "half_open"
                )
                logger.info("circuit_half_open", provider=provider)
                return False  # allow the probe
            return True
        if state == "half_open":
            # Only one request at a time in half-open. Use a lock.
            acquired = await self.redis.set(
                f"cb:probe_lock:{provider}", "1", nx=True, ex=10
            )
            if acquired:
                return False  # this request is the probe
            return True  # another probe is already in flight
        return False  # closed

    async def _redis_record_success(self, provider: str) -> None:
        pipe = self.redis.pipeline()
        pipe.delete(f"cb:failures:{provider}")
        pipe.set(f"cb:state:{provider}", "closed")
        pipe.delete(f"cb:probe_lock:{provider}")
        await pipe.execute()
        logger.info("circuit_closed", provider=provider)

    async def _redis_record_failure(self, provider: str) -> None:
        failures = await self.redis.incr(f"cb:failures:{provider}")
        await self.redis.expire(f"cb:failures:{provider}", int(self.recovery_timeout * 3))
        await self.redis.set(f"cb:last_fail:{provider}", str(time.time()))
        await self.redis.delete(f"cb:probe_lock:{provider}")

        state = await self.redis.get(f"cb:state:{provider}")
        if state == "half_open":
            # Probe failed — re-open.
            await self.redis.setex(
                f"cb:state:{provider}", int(self.recovery_timeout * 2), "open"
            )
            logger.warning("circuit_reopened", provider=provider)
        elif failures >= self.failure_threshold:
            await self.redis.setex(
                f"cb:state:{provider}", int(self.recovery_timeout * 2), "open"
            )
            logger.warning("circuit_opened", provider=provider, failures=failures)

    # ── In-process fallback ─────────────────────────

    def _local_is_open(self, provider: str) -> bool:
        if not self._open.get(provider, False):
            return False
        elapsed = time.monotonic() - self._last_failure.get(provider, 0)
        if elapsed > self.recovery_timeout:
            self._open[provider] = False
            self._failures[provider] = 0
            logger.info("circuit_closed", provider=provider)
            return False
        return True

    def _local_record_success(self, provider: str) -> None:
        self._failures[provider] = 0
        self._open[provider] = False

    def _local_record_failure(self, provider: str) -> None:
        self._failures[provider] = self._failures.get(provider, 0) + 1
        self._last_failure[provider] = time.monotonic()
        if self._failures[provider] >= self.failure_threshold:
            self._open[provider] = True
            logger.warning(
                "circuit_opened",
                provider=provider,
                failures=self._failures[provider],
            )


# Shared instance. The API lifespan and the worker startup hook give it Redis.
circuit_breaker = CircuitBreaker()
