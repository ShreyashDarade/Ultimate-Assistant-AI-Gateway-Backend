"""Conversations request and response schemas."""


from pydantic import BaseModel


class ConversationResponse(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str | None = None


class MessageResponse(BaseModel):
    id: str
    role: str
    content: str
    modality: str
    model_used: str | None = None
    provider_used: str | None = None
    tool_calls: list[dict] | None = None
    created_at: str
 