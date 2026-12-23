"""Usage reports: totals per model and per day, and budget status."""

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.usage_repository import UsageRepository
from app.db.repositories.user_repository import UserRepository
from app.features.usage.spend_tracker import month_start


class UsageService:
    def __init__(self, session: AsyncSession):
        self.usage_repo = UsageRepository(session)
        self.user_repo = UserRepository(session)

    async def get_summary(self, user_id: uuid.UUID, since: datetime) -> list[dict]:
        """Aggregate usage by provider and model since a given date."""
        rows = await self.usage_repo.summarize_by_model(user_id, since)
        return [
            {
                "provider": row.provider,
                "model": row.model,
                "total_requests": row.total_requests,
                "total_input_tokens": int(row.total_input_tokens or 0),
                "total_output_tokens": int(row.total_output_tokens or 0),
                "total_cost_usd": float(row.total_cost_usd or 0),
                "avg_latency_ms": float(row.avg_latency_ms or 0),
            }
            for row in rows
        ]

    async def get_daily_breakdown(self, user_id: uuid.UUID, since: datetime) -> list[dict]:
        """Daily breakdown of usage."""
        rows = await self.usage_repo.summarize_by_day(user_id, since)
        return [
            {
                "date": str(row.date),
                "total_requests": row.total_requests,
                "total_input_tokens": int(row.total_input_tokens or 0),
                "total_output_tokens": int(row.total_output_tokens or 0),
                "total_cost_usd": float(row.total_cost_usd or 0),
            }
            for row in rows
        ]

    async def get_budget_status(self, user_id: uuid.UUID) -> dict:
        """Return current month's spend vs. budget."""
        # Get user's budget
        user = await self.user_repo.get_by_id(user_id)
        budget = getattr(user, "monthly_budget_usd", None) if user else None

        # Get current month's spend
        current_spend = float(await self.usage_repo.total_cost(user_id, month_start()))

        remaining = float(budget) - current_spend if budget is not None else None
        usage_pct = (current_spend / float(budget) * 100) if budget else None

        return {
            "monthly_budget_usd": float(budget) if budget is not None else None,
            "current_spend_usd": round(current_spend, 6),
            "remaining_usd": round(remaining, 6) if remaining is not None else None,
            "usage_percent": round(usage_pct, 1) if usage_pct is not None else None,
        }
