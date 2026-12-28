"""Team request and response schemas."""

import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

TeamRole = Literal["owner", "member"]


class CreateTeamRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    monthly_budget_usd: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)


class UpdateTeamRequest(BaseModel):
    """Send only what should change. A budget of null means no limit."""

    name: str = Field("", min_length=1, max_length=100)
    monthly_budget_usd: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)


class TeamResponse(BaseModel):
    id: uuid.UUID
    name: str
    your_role: TeamRole
    monthly_budget_usd: float | None
    spent_this_month_usd: float


class AddTeamMemberRequest(BaseModel):
    email: EmailStr
    role: TeamRole = "member"


class TeamMemberResponse(BaseModel):
    user_id: uuid.UUID
    email: str
    role: TeamRole


class TeamUsageItem(BaseModel):
    email: str
    provider: str
    model: str
    total_requests: int
    total_cost_usd: float
 