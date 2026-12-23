"""Embeddings route — text→vector with validation.

Supports batch embedding (up to 100 inputs) and single input.
Providers: OpenAI, Google, Cohere, Mistral, Ollama.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from starlette import status

from app.api.dependencies import get_current_user_id, get_router, rate_limit
from app.features.embeddings.embedding_schemas import (
    EmbeddingRequest,
    EmbeddingResponse,
)
from app.features.model_routing.modality_router import ModalityRouter
from app.providers.contracts.provider_schemas import UnifiedRequest

router = APIRouter(prefix="/embeddings", tags=["embeddings"], dependencies=[Depends(rate_limit)])

MAX_INPUTS = 100


@router.post("", response_model=EmbeddingResponse)
async def create_embedding(
    req: EmbeddingRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    router_svc: ModalityRouter = Depends(get_router),
):
    """Generate text embeddings.

    Input: one string, or a list of up to 100. A list returns one embedding for each.
    Max input length: 8191 tokens (for OpenAI models).
    Providers: OpenAI, Google, Cohere, Mistral, Ollama.
    """
    texts = [req.input] if isinstance(req.input, str) else req.input
    if not texts or not all(t.strip() for t in texts):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Input text is empty")
    if len(texts) > MAX_INPUTS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, f"At most {MAX_INPUTS} inputs at once (received {len(texts)})"
        )
    result = await router_svc.route(
        UnifiedRequest(inputs=texts, model=req.model), user_id, "text", "vector", req.provider, req.model
    )
    embeddings = result.embeddings or []
    return EmbeddingResponse(
        embedding=embeddings[0] if isinstance(req.input, str) else embeddings,
        model=result.model,
        provider=result.provider,
        input_tokens=result.input_tokens,
        dimensions=len(embeddings[0]) if embeddings else None,
    )
