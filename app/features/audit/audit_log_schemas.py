"""Audit log response schemas."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AuditLogEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    action: str
    user_id: uuid.UUID | None
    ip_address: str | None
    user_agent: str | None
    metadata_json: dict | None
    created_at: datetime
 