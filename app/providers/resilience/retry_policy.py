"""Retry with backoff for provider calls, guarded by the circuit breaker."""

import asyncio
import random
from collections.abc import Callable
from functools import wraps
from typing import Any

import httpx

from app.core.exceptions import ProviderError, ProviderUnavailable
from app.core.observability.logging_setup import get_logger
from app.providers.resilience.circuit_breaker import circuit_breaker

# HTTP status codes worth retrying (transient / server-side / throttling).
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}

logger = get_logger(__name__)


def _safe_error_body(response: httpx.Response) -> str:
    """Extract a short, safe error message from a provider response."""
    try:
        body = response.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or err)
            return str(err or body)
        return str(body)
    except Exception:
        return f"HTTP {response.status_code}"


def to_provider_error(provider: str, error: Exception) -> ProviderError:
    if isinstance(error, ProviderError):
        return error
    if isinstance(error, httpx.HTTPStatusError):
        return ProviderError(
            provider, _safe_error_body(error.response), status_code=error.response.status_code
        )
    return ProviderError(provider, str(error) or type(error).__name__)


def with_retry(max_retries: int = 3, backoff_base: float = 0.5):
    """Decorator for retrying provider calls with exponential backoff + jitter."""

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            provider_name = (
                getattr(args[0], "name", "unknown") if args else "unknown"
            )

            if await circuit_breaker.is_open(provider_name):
                raise ProviderUnavailable(provider_name)

            last_error = None
            for attempt in range(max_retries + 1):
                try:
                    result = await func(*args, **kwargs)
                    await circuit_breaker.record_success(provider_name)
                    return result
                except ProviderUnavailable:
                    raise
                except httpx.HTTPStatusError as e:
                    status_code = e.response.status_code
                    # Client errors are not transient — fail fast.
                    if status_code not in RETRYABLE_STATUS:
                        raise ProviderError(
                            provider_name,
                            _safe_error_body(e.response),
                            status_code=status_code,
                        ) from e
                    last_error = e
                    # 429 means this user's quota is spent, not that the provider is down.
                    # The breaker is shared, so counting it would cut off every other user.
                    if status_code != 429:
                        await circuit_breaker.record_failure(provider_name)
                    if attempt < max_retries:
                        # Exponential backoff with jitter.
                        base_wait = backoff_base * (2**attempt)
                        jitter = random.uniform(0, base_wait * 0.5)
                        wait = base_wait + jitter
                        logger.warning(
                            "provider_retry",
                            provider=provider_name,
                            attempt=attempt + 1,
                            wait=round(wait, 2),
                            status=status_code,
                        )
                        await asyncio.sleep(wait)
                except Exception as e:
                    last_error = e
                    await circuit_breaker.record_failure(provider_name)
                    if attempt < max_retries:
                        base_wait = backoff_base * (2**attempt)
                        jitter = random.uniform(0, base_wait * 0.5)
                        wait = base_wait + jitter
                        logger.warning(
                            "provider_retry",
                            provider=provider_name,
                            attempt=attempt + 1,
                            wait=round(wait, 2),
                            error=str(e),
                        )
                        await asyncio.sleep(wait)

            raise to_provider_error(provider_name, last_error) from last_error

        return wrapper

    return decorator
