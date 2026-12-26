"""Admin request and response schemas."""


from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class AdminUserResponse(BaseModel):
    id: str
    email: str
    role: str
    tier: str
    is_active: bool
    monthly_budget_usd: float | None
    created_at: str


class UpdateUserRequest(BaseModel):
    role: Literal["user", "admin", "api_only"] = "user"
    tier: Literal["free", "pro", "enterprise"] = "free"
    is_active: bool = True
    monthly_budget_usd: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)


class ProviderHealthResponse(BaseModel):
    name: str
    status: str  # healthy / degraded / unavailable / disabled
    models_count: int
    capabilities: list[str]


class SystemStatsResponse(BaseModel):
    total_providers: int
    total_models: int
    total_capabilities: int
 