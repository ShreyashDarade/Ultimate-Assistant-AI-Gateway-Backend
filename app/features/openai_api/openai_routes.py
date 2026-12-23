"""OpenAI-compatible API. Point any OpenAI SDK at <gateway>/v1 with a gateway key.

Nothing sent here is stored as a conversation: as with OpenAI, the client keeps the history.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import ORJSONResponse
from starlette import status

from app.api.dependencies import (
    get_chat_service,
    get_current_user_id,
    get_gateway_key,
    get_model_catalog,
    get_registry,
    get_router,
    get_user_access,
    rate_limit,
)
from app.core.exceptions import AppException
from app.features.chat.chat_service import ChatService
from app.features.chat.chat_streaming import create_sse_response
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext
from app.features.model_catalog.model_catalog_service import ModelCatalogService
from app.features.model_routing.modality_router import ModalityRouter
from app.features.openai_api.openai_errors import error_body
from app.features.openai_api.openai_mapping import (
    ChunkMapper,
    split_model,
    to_chat_request,
    to_completion,
    to_embedding_list,
)
from app.features.openai_api.openai_schemas import OpenAIChatRequest, OpenAIEmbeddingRequest
from app.features.plans.user_access_service import UserAccess
from app.providers.contracts.provider_schemas import ModelInfo, UnifiedRequest
from app.providers.registry.provider_registry import ProviderRegistry

router = APIRouter(prefix="/v1", tags=["OpenAI-compatible"], dependencies=[Depends(rate_limit)])

MAX_INPUTS = 100


@router.post("/chat/completions")
async def chat_completions(
    body: OpenAIChatRequest,
    request: Request,
    access: UserAccess = Depends(get_user_access),
    chat: ChatService = Depends(get_chat_service),
    registry: ProviderRegistry = Depends(get_registry),
) -> Response:
    chat_request, extra = to_chat_request(body, list(registry.providers))
    limits = request.state.rate_limit_headers
    if not body.stream:
        reply = await chat.chat(chat_request, access, extra, store=False)
        headers = {**limits, "X-Gateway-Cost-USD": f"{reply.estimated_cost_usd or 0:.8f}"}
        return ORJSONResponse(to_completion(reply), headers=headers)

    mapper = ChunkMapper(uuid.uuid4().hex, body.model, bool((body.stream_options or {}).get("include_usage")))
    events = chat.stream(chat_request, access, extra, store=False)
    return await create_sse_response(
        _map(events, mapper), limits, format_error=lambda message: error_body(500, message)
    )


async def _map(events: AsyncIterator[dict], mapper: ChunkMapper) -> AsyncIterator[dict]:
    async with aclosing(events):
        async for event in events:
            chunk = mapper.map(event)
            if chunk:
                yield chunk


@router.get("/models")
async def list_models(
    user_id: uuid.UUID = Depends(get_current_user_id),
    gateway_key: GatewayKeyContext | None = Depends(get_gateway_key),
    catalog: ModelCatalogService = Depends(get_model_catalog),
) -> dict:
    """Every model your provider keys, and this gateway key, can use."""
    return {"object": "list", "data": [_to_model(m) for m in await catalog.list_callable(user_id, gateway_key)]}


@router.get("/models/{name:path}")
async def get_model(
    name: str,
    user_id: uuid.UUID = Depends(get_current_user_id),
    gateway_key: GatewayKeyContext | None = Depends(get_gateway_key),
    catalog: ModelCatalogService = Depends(get_model_catalog),
) -> dict:
    for model in await catalog.list_callable(user_id, gateway_key):
        if name in (model.id, f"{model.provider}/{model.id}"):
            return _to_model(model)
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"The model {name!r} does not exist or you cannot use it")


@router.post("/embeddings")
async def embeddings(
    body: OpenAIEmbeddingRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    model_router: ModalityRouter = Depends(get_router),
    registry: ProviderRegistry = Depends(get_registry),
) -> dict:
    texts = [body.input] if isinstance(body.input, str) else body.input
    if not texts or not all(isinstance(t, str) and t for t in texts):
        raise AppException(
            "input must be text. Token ids are not supported, because they mean something different to "
            "every model. In LangChain, set check_embedding_ctx_length=False.", status_code=400,
        )
    if len(texts) > MAX_INPUTS:
        raise AppException(f"At most {MAX_INPUTS} inputs at once", status_code=400)
    provider, model = split_model(body.model, list(registry.providers))
    result = await model_router.route(
        UnifiedRequest(
            inputs=texts, model=model, extra={"dimensions": body.dimensions} if body.dimensions else {}
        ),
        user_id, "text", "vector", provider, model,
    )
    return to_embedding_list(result, body.encoding_format)


def _to_model(model: ModelInfo) -> dict:
    return {
        "id": f"{model.provider}/{model.id}", "object": "model", "created": 0, "owned_by": model.provider,
        "modalities": model.modalities, "context_window": model.context_window,
    }
