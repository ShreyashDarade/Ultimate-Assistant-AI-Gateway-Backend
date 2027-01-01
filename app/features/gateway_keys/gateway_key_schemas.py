"""Gateway key request and response schemas."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class CreateGatewayKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100, description="What will use the key, such as 'billing bot'")
    team_id: uuid.UUID | None = Field(None, description="Spend from this team's budget instead of your own")
    monthly_budget_usd: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    requests_per_minute: int | None = Field(None, ge=1)
    allowed_models: list[str] | None = Field(
        None, min_length=1, description="Model ids, alone or as provider/model. Leave out to allow all"
    )
    expires_in_days: int | None = Field(None, ge=1, le=3650)


class GatewayKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    team_id: uuid.UUID | None
    monthly_budget_usd: float | None
    spent_this_month_usd: float = 0
    requests_per_minute: int | None
    allowed_models: list[str] | None
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class CreatedGatewayKeyResponse(GatewayKeyResponse):
    key: str = Field(description="The key itself. Shown only now: the gateway keeps just a hash of it")
 