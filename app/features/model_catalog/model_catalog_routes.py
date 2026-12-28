"""Models routes — what the caller's own API keys can use.

Add a key with POST /keys first. Every list here is built from the caller's keys.
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends

from app.api.dependencies import get_current_user_id, get_gateway_key, get_model_catalog, rate_limit
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext
from app.features.model_catalog.model_catalog_service import ModelCatalogService
from app.providers.contracts.provider_schemas import ModelInfo, ProviderInfo

router = APIRouter(prefix="/models", tags=["models"], dependencies=[Depends(rate_limit)])

Modality = Literal["text", "image", "audio", "video", "vector"]


@router.get("", response_model=list[ModelInfo])
async def list_models(
    provider: str | None = None,
    input_modality: Modality | None = None,
    output_modality: Modality | None = None,
    refresh: bool = False,
    user_id: uuid.UUID = Depends(get_current_user_id),
    catalog: ModelCatalogService = Depends(get_model_catalog),
    gateway_key: GatewayKeyContext | None = Depends(get_gateway_key),
):
    """Models your keys can use now. Empty until you add a key.

    Results are cached for a few minutes; pass refresh=true to ask the providers again.
    """
    return [
        m
        for m in await catalog.list_models(user_id, refresh)
        if (gateway_key is None or gateway_key.allows(m.provider, m.id))
        and (provider is None or m.provider == provider)
        and any(
            (input_modality is None or label.split("→")[0] == input_modality)
            and (output_modality is None or label.split("→")[1] == output_modality)
            for label in m.modalities
        )
    ]


@router.get("/providers", response_model=list[ProviderInfo])
async def list_providers(
    refresh: bool = False,
    user_id: uuid.UUID = Depends(get_current_user_id),
    catalog: ModelCatalogService = Depends(get_model_catalog),
):
    """Providers you have a key for, with their models and why any list is empty."""
    return await catalog.list_providers(user_id, refresh)


@router.get("/capabilities")
async def list_capabilities(
    user_id: uuid.UUID = Depends(get_current_user_id),
    catalog: ModelCatalogService = Depends(get_model_catalog),
):
    """Conversions your keys can do, and the models for each."""
    result: dict[str, list[dict]] = {}
    for m in await catalog.list_models(user_id):
        for label in m.modalities:
            result.setdefault(label, []).append({"provider": m.provider, "model": m.id})
    return result
 