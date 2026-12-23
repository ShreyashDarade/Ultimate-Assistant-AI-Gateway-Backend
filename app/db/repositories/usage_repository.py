import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, Date, Row, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.usage_model import Usage
from app.db.models.user_model import User


class UsageRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, usage: Usage) -> Usage:
        self.session.add(usage)
        await self.session.flush()
        return usage

    async def summarize_by_model(self, user_id: uuid.UUID, since: datetime) -> Sequence[Row]:
        result = await self.session.execute(
            select(
                Usage.provider,
                Usage.model,
                func.count().label("total_requests"),
                func.sum(Usage.input_tokens).label("total_input_tokens"),
                func.sum(Usage.output_tokens).label("total_output_tokens"),
                func.sum(Usage.estimated_cost_usd).label("total_cost_usd"),
                func.avg(Usage.latency_ms).label("avg_latency_ms"),
            )
            .where(Usage.user_id == user_id, Usage.created_at >= since)
            .group_by(Usage.provider, Usage.model)
            .order_by(func.sum(Usage.estimated_cost_usd).desc())
        )
        return result.all()

    async def summarize_by_day(self, user_id: uuid.UUID, since: datetime) -> Sequence[Row]:
        day = cast(Usage.created_at, Date)
        result = await self.session.execute(
            select(
                day.label("date"),
                func.count().label("total_requests"),
                func.sum(Usage.input_tokens).label("total_input_tokens"),
                func.sum(Usage.output_tokens).label("total_output_tokens"),
                func.sum(Usage.estimated_cost_usd).label("total_cost_usd"),
            )
            .where(Usage.user_id == user_id, Usage.created_at >= since)
            .group_by(day)
            .order_by(day)
        )
        return result.all()

    async def total_cost(self, user_id: uuid.UUID, since: datetime) -> Decimal:
        """What a user spent personally. Calls made for a team count towards the team instead."""
        return await self._sum_cost(since, Usage.user_id == user_id, Usage.team_id.is_(None))

    async def total_team_cost(self, team_id: uuid.UUID, since: datetime) -> Decimal:
        return await self._sum_cost(since, Usage.team_id == team_id)

    async def total_gateway_key_cost(self, key_id: uuid.UUID, since: datetime) -> Decimal:
        return await self._sum_cost(since, Usage.gateway_key_id == key_id)

    async def _sum_cost(self, since: datetime, *conditions: ColumnElement[bool]) -> Decimal:
        result = await self.session.execute(
            select(func.sum(Usage.estimated_cost_usd)).where(Usage.created_at >= since, *conditions)
        )
        return result.scalar() or Decimal("0")

    async def cost_by_gateway_key(self, key_ids: list[uuid.UUID], since: datetime) -> dict[uuid.UUID, Decimal]:
        result = await self.session.execute(
            select(Usage.gateway_key_id, func.sum(Usage.estimated_cost_usd))
            .where(Usage.gateway_key_id.in_(key_ids), Usage.created_at >= since)
            .group_by(Usage.gateway_key_id)
        )
        return dict(result.tuples().all())

    async def summarize_team(self, team_id: uuid.UUID, since: datetime) -> Sequence[Row]:
        """Spend of a team per member and model."""
        cost = func.sum(Usage.estimated_cost_usd)
        result = await self.session.execute(
            select(
                User.email,
                Usage.provider,
                Usage.model,
                func.count().label("total_requests"),
                cost.label("total_cost_usd"),
            )
            .join(User, User.id == Usage.user_id)
            .where(Usage.team_id == team_id, Usage.created_at >= since)
            .group_by(User.email, Usage.provider, Usage.model)
            .order_by(cost.desc())
        )
        return result.all()
