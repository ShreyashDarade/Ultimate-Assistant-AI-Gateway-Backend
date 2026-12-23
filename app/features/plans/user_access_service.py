"""What a user is allowed to do: role, plan, budget, and whether the account is active."""

import uuid
from decimal import Decimal

from pydantic import BaseModel
from redis.asyncio import Redis

from app.db.database_session import async_session_factory
from app.db.repositories.user_repository import UserRepository
from app.features.plans.plan_limits import PlanLimits, limits_for

# Read on every request, so cached. Admin changes clear it at once.
CACHE_SECONDS = 60


class UserAccess(BaseModel):
    user_id: uuid.UUID
    role: str
    tier: str
    is_active: bool
    monthly_budget_usd: Decimal | None

    @property
    def limits(self) -> PlanLimits:
        return limits_for(self.tier)


class UserAccessService:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def get(self, user_id: uuid.UUID) -> UserAccess | None:
        cached = await self.redis.get(f"user_access:{user_id}")
        if cached:
            return UserAccess.model_validate_json(cached)
        async with async_session_factory() as session:
            user = await UserRepository(session).get_by_id(user_id)
        if not user:
            return None
        access = UserAccess(
            user_id=user.id,
            role=user.role,
            tier=user.tier,
            is_active=user.is_active,
            monthly_budget_usd=user.monthly_budget_usd,
        )
        await self.redis.setex(f"user_access:{user_id}", CACHE_SECONDS, access.model_dump_json())
        return access

    async def forget(self, user_id: uuid.UUID) -> None:
        await self.redis.delete(f"user_access:{user_id}")
