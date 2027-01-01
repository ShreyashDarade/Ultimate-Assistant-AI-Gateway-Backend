"""Embeddings request and response schemas."""


from pydantic import BaseModel, Field


class EmbeddingRequest(BaseModel):
    input: str | list[str] = Field(
        ...,
        description="Text to embed — single string or list of up to 100 strings",
    )
    model: str | None = Field(None, description="Embedding model (e.g. text-embedding-3-small, nomic-embed-text)")
    provider: str | None = None


class EmbeddingResponse(BaseModel):
    embedding: list[float] | list[list[float]]
    model: str | None = None
    provider: str | None = None
    input_tokens: int | None = None
    dimensions: int | None = None
 