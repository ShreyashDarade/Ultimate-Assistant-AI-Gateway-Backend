"""JWT access and refresh tokens, and their revocation."""

import uuid
from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from redis.asyncio import Redis

from app.core.settings import settings


def create_access_token(subject: str, extra: dict | None = None) -> str:
    jti = str(uuid.uuid4())
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {"sub": subject, "exp": expire, "type": "access", "jti": jti}
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(subject: str) -> str:
    jti = str(uuid.uuid4())
    expire = datetime.now(timezone.utc) + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {"sub": subject, "exp": expire, "type": "refresh", "jti": jti}
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except JWTError as e:
        raise ValueError(f"Invalid token: {e}") from e


async def revoke_token(jti: str, ttl_seconds: int, redis: Redis) -> None:
    """Add a token's JTI to the blacklist. TTL = remaining token lifetime."""
    await redis.setex(f"revoked:{jti}", ttl_seconds, "1")


async def is_token_revoked(jti: str, redis: Redis) -> bool:
    """Check if a token has been revoked."""
    return await redis.exists(f"revoked:{jti}") > 0
