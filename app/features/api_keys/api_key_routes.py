"""BYOK key management routes — add, list, delete provider API keys."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from starlette import status

from app.api.dependencies import (
    get_audit_log,
    get_current_user_id,
    get_key_service,
    get_model_catalog,
    get_registry,
    rate_limit,
)
from app.core.exceptions import ProviderKeyRejected
from app.features.api_keys.api_key_schemas import AddKeyRequest, AddKeyResponse, KeyResponse
from app.features.api_keys.api_key_service import ApiKeyService
from app.features.audit.audit_log_service import AuditEvent, AuditLogService
from app.features.model_catalog.model_catalog_service import ModelCatalogService
from app.providers.registry.provider_registry import ProviderRegistry

router = APIRouter(prefix="/keys", tags=["keys"], dependencies=[Depends(rate_limit)])


@router.post("", response_model=AddKeyResponse, status_code=status.HTTP_201_CREATED)
async def add_key(
    req: AddKeyRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    key_service: ApiKeyService = Depends(get_key_service),
    registry: ProviderRegistry = Depends(get_registry),
    catalog: ModelCatalogService = Depends(get_model_catalog),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Check a key with its provider, store it, and return the models it can use.

    A key the provider rejects is not stored. If the provider cannot be reached the key
    is stored anyway and `models_status` says so.
    """
    provider = registry.get_provider(req.provider)
    if not provider:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Unknown provider: {req.provider}. Supported: {', '.join(sorted(registry.providers))}",
        )
    api_key = req.api_key.strip()
    try:
        info = await catalog.discover(provider, api_key)
    except ProviderKeyRejected:
        await audit.record(AuditEvent.API_KEY_REJECTED, user_id, provider=req.provider)
        raise
    key = await key_service.add_key(user_id, req.provider, api_key, req.label)
    await audit.record(AuditEvent.API_KEY_ADDED, user_id, provider=req.provider, key_id=str(key.id))
    await catalog.store(key.id, info)
    return AddKeyResponse(
        models=info.models,
        models_status=info.status,
        models_detail=info.detail,
        id=str(key.id),
        provider=key.provider,
        label=key.label,
        last4=key.last4,
        is_valid=key.is_valid,
        created_at=str(key.created_at),
    )


@router.get("", response_model=list[KeyResponse])
async def list_keys(
    user_id: uuid.UUID = Depends(get_current_user_id),
    key_service: ApiKeyService = Depends(get_key_service),
):
    keys = await key_service.list_keys(user_id)
    return [
        KeyResponse(
            id=str(k.id),
            provider=k.provider,
            label=k.label,
            last4=k.last4,
            is_valid=k.is_valid,
            created_at=str(k.created_at),
        )
        for k in keys
    ]


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_key(
    key_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    key_service: ApiKeyService = Depends(get_key_service),
    audit: AuditLogService = Depends(get_audit_log),
):
    deleted = await key_service.delete_key(key_id, user_id)
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Key not found")
    await audit.record(AuditEvent.API_KEY_DELETED, user_id, key_id=str(key_id))
 