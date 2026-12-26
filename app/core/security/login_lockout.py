"""Temporary account lockout after repeated failed logins."""


from redis.asyncio import Redis

from app.core.settings import settings


async def record_failed_login(email: str, redis: Redis) -> int:
    """Increment and return the failed login count for an email."""
    key = f"failed_login:{email}"
    count = await redis.incr(key)
    await redis.expire(key, settings.ACCOUNT_LOCKOUT_SECONDS)
    return count


async def is_account_locked(email: str, redis: Redis) -> bool:
    """Check if an account is locked due to too many failed login attempts."""
    key = f"failed_login:{email}"
    count = await redis.get(key)
    if count is not None and int(count) >= settings.MAX_FAILED_LOGIN_ATTEMPTS:
        return True
    return False


async def clear_failed_logins(email: str, redis: Redis) -> None:
    """Clear the failed login counter on successful login."""
    await redis.delete(f"failed_login:{email}")
 