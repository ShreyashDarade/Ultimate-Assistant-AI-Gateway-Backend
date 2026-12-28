"""Audit log routes, for administrators."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db, rate_limit, require_admin
from app.db.repositories.audit_log_repository import AuditLogRepository
from app.features.audit.audit_log_schemas import AuditLogEntry
from app.features.audit.audit_log_service import AuditEvent

router = APIRouter(
    prefix="/admin/audit-logs", tags=["admin"], dependencies=[Depends(rate_limit), Depends(require_admin)]
)


@router.get("", response_model=list[AuditLogEntry])
async def list_audit_logs(
    user_id: uuid.UUID | None = None,
    action: AuditEvent | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    """Newest first. Filter by user or by action."""
    return await AuditLogRepository(session).search(user_id, action, limit, offset)
 