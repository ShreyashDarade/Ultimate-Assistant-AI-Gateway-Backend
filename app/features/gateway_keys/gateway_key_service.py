"""Gateway keys: long-lived keys an app uses to call models, instead of a login.

Only a SHA-256 hash is stored. That is enough for a random 256-bit key; unlike a password it
cannot be guessed, so a slow hash would only slow down every request.
"""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database_session import async_session_factory
from app.db.models.gateway_key_model import GatewayKey
from app.db.repositories.gateway_key_repository import GatewayKeyRepository

KEY_PREFIX = "gw_"
# A key is looked up on every request. Revoking it or changing its team's budget clears this at once.
CACHE_SECONDS = 60


class GatewayKeyContext(BaseModel):
    """What a request made with a gateway key may do, and who pays for it."""

    key_id: uuid.UUID
    user_id: uuid.UUID
    team_id: uuid.UUID | None
    key_budget_usd: Decimal | None
    team_budget_usd: Decimal | None
    requests_per_minute: int | None
    allowed_models: list[str] | None
    expires_at: datetime | None

    def allows(self, provider: str, model: str) -> bool:
        return self.allowed_models is None or bool({model, f"{provider}/{model}"} & set(self.allowed_models))


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def authenticate_gateway_key(key: str, redis: Redis) -> GatewayKeyContext | None:
    """None if the key is unknown, revoked or expired."""
    cache_key = f"gateway_key:{_hash(key)}"
    cached = await redis.get(cache_key)
    if cached:
        context = GatewayKeyContext.model_validate_json(cached)
    else:
        async with async_session_factory() as session:
            found = await GatewayKeyRepository(session).use(_hash(key))
            await session.commit()
        if not found:
            return None
        record, team = found
        context = GatewayKeyContext(
            key_id=record.id,
            user_id=record.user_id,
            team_id=record.team_id,
            key_budget_usd=record.monthly_budget_usd,
            team_budget_usd=team.monthly_budget_usd if team else None,
            requests_per_minute=record.requests_per_minute,
            allowed_models=record.allowed_models,
            expires_at=record.expires_at,
        )
        await redis.setex(cache_key, CACHE_SECONDS, context.model_dump_json())
    if context.expires_at and context.expires_at <= datetime.now(timezone.utc):
        return None
    return context


class GatewayKeyService:
    def __init__(self, session: AsyncSession, redis: Redis):
        self.keys = GatewayKeyRepository(session)
        self.redis = redis

    async def create(
        self,
        user_id: uuid.UUID,
        name: str,
        team_id: uuid.UUID | None = None,
        monthly_budget_usd: Decimal | None = None,
        requests_per_minute: int | None = None,
        allowed_models: list[str] | None = None,
        expires_in_days: int | None = None,
    ) -> tuple[GatewayKey, str]:
        """Returns the stored record and the key itself, which cannot be read again."""
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        record = await self.keys.create(GatewayKey(
            user_id=user_id,
            team_id=team_id,
            name=name,
            key_hash=_hash(key),
            prefix=key[:10],
            monthly_budget_usd=monthly_budget_usd,
            requests_per_minute=requests_per_minute,
            allowed_models=allowed_models,
            expires_at=datetime.now(timezone.utc) + timedelta(days=expires_in_days) if expires_in_days else None,
        ))
        return record, key

    async def revoke(self, *keys: GatewayKey) -> None:
        for key in keys:
            key.revoked_at = datetime.now(timezone.utc)
        await self.forget(*keys)

    async def forget(self, *keys: GatewayKey) -> None:
        """Make the next request read the key from the database again."""
        if keys:
            await self.redis.delete(*(f"gateway_key:{k.key_hash}" for k in keys))
 