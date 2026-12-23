"""Gateway key routes. They need a login: a gateway key cannot create or revoke keys."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette import status

from app.api.dependencies import (
    get_audit_log,
    get_current_user_id,
    get_db,
    get_gateway_key_service,
    rate_limit,
)
from app.db.repositories.team_repository import TeamRepository
from app.db.repositories.usage_repository import UsageRepository
from app.features.audit.audit_log_service import AuditEvent, AuditLogService
from app.features.gateway_keys.gateway_key_schemas import (
    CreatedGatewayKeyResponse,
    CreateGatewayKeyRequest,
    GatewayKeyResponse,
)
from app.features.gateway_keys.gateway_key_service import GatewayKeyService
from app.features.usage.spend_tracker import month_start

router = APIRouter(prefix="/gateway-keys", tags=["gateway keys"], dependencies=[Depends(rate_limit)])


@router.post("", response_model=CreatedGatewayKeyResponse, status_code=status.HTTP_201_CREATED)
async def create_gateway_key(
    req: CreateGatewayKeyRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_db),
    service: GatewayKeyService = Depends(get_gateway_key_service),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Create a key for an app. Copy it now: it is never shown again."""
    if req.team_id and not await TeamRepository(session).get_member(req.team_id, user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
    record, key = await service.create(user_id, **req.model_dump())
    await audit.record(
        AuditEvent.GATEWAY_KEY_CREATED, user_id, key_id=str(record.id), name=req.name,
        team_id=str(req.team_id) if req.team_id else None,
    )
    return CreatedGatewayKeyResponse(**GatewayKeyResponse.model_validate(record).model_dump(), key=key)


@router.get("", response_model=list[GatewayKeyResponse])
async def list_gateway_keys(
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_db),
    service: GatewayKeyService = Depends(get_gateway_key_service),
):
    """Your live keys, with what each has spent this month."""
    keys = await service.keys.list_live(user_id=user_id)
    spent = await UsageRepository(session).cost_by_gateway_key([k.id for k in keys], month_start())
    return [
        GatewayKeyResponse.model_validate(k).model_copy(
            update={"spent_this_month_usd": float(spent.get(k.id, 0))}
        )
        for k in keys
    ]


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_gateway_key(
    key_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_db),
    service: GatewayKeyService = Depends(get_gateway_key_service),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Stop a key from working. Team owners can also revoke other members' team keys."""
    key = await service.keys.get(key_id)
    allowed = key and key.user_id == user_id
    if key and not allowed and key.team_id:
        member = await TeamRepository(session).get_member(key.team_id, user_id)
        allowed = member and member.role == "owner"
    if not allowed or key.revoked_at:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Key not found")
    await service.revoke(key)
    await audit.record(AuditEvent.GATEWAY_KEY_REVOKED, user_id, key_id=str(key_id), owner_id=str(key.user_id))
