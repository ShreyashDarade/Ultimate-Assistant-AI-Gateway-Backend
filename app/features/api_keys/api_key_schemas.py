from pydantic import BaseModel, Field

from app.providers.contracts.provider_schemas import ModelInfo


class AddKeyRequest(BaseModel):
    provider: str
    api_key: str = Field(min_length=1)
    label: str = "default"


class KeyResponse(BaseModel):
    id: str
    provider: str
    label: str
    last4: str
    is_valid: bool
    created_at: str

    model_config = {"from_attributes": True}


class AddKeyResponse(KeyResponse):
    """A stored key plus the models it can use."""

    models: list[ModelInfo]
    models_status: str
    models_detail: str | None = None
 