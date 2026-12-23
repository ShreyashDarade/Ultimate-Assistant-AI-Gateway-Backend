"""Audit log: who did what to accounts, keys and settings, and from where.

Never pass a secret here. Record a key's id and provider, not the key.
"""

import uuid
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.observability.logging_setup import get_logger
from app.db.repositories.audit_log_repository import AuditLogRepository

logger = get_logger(__name__)


class AuditEvent(StrEnum):
    USER_REGISTERED = "user_registered"
    LOGIN_SUCCEEDED = "login_succeeded"
    LOGIN_FAILED = "login_failed"
    LOGIN_BLOCKED = "login_blocked"
    REFRESH_REJECTED = "refresh_rejected"
    LOGOUT = "logout"
    API_KEY_ADDED = "api_key_added"
    API_KEY_REJECTED = "api_key_rejected"
    API_KEY_DELETED = "api_key_deleted"
    GATEWAY_KEY_CREATED = "gateway_key_created"
    GATEWAY_KEY_REVOKED = "gateway_key_revoked"
    TEAM_CREATED = "team_created"
    TEAM_UPDATED = "team_updated"
    TEAM_DELETED = "team_deleted"
    TEAM_MEMBER_ADDED = "team_member_added"
    TEAM_MEMBER_REMOVED = "team_member_removed"
    BUDGET_EXCEEDED = "budget_exceeded"
    ADMIN_ACCESS_DENIED = "admin_access_denied"
    ADMIN_USER_UPDATED = "admin_user_updated"
    ADMIN_PROVIDER_DISABLED = "admin_provider_disabled"
    ADMIN_PROVIDER_ENABLED = "admin_provider_enabled"


class AuditLogService:
    def __init__(self, session: AsyncSession, ip_address: str | None = None, user_agent: str | None = None):
        self.session = session
        self.ip_address = ip_address
        self.user_agent = user_agent

    async def record(self, event: AuditEvent, user_id: uuid.UUID | None = None, **metadata: object) -> None:
        """Save the event together with any pending change on the session.

        Commits at once, because a request that ends in an error is otherwise rolled back,
        and failed attempts are the events that matter most.
        """
        await AuditLogRepository(self.session).log(
            action=event.value,
            user_id=user_id,
            ip_address=self.ip_address,
            user_agent=(self.user_agent or "")[:500] or None,
            metadata=metadata or None,
        )
        await self.session.commit()
        logger.info("audit", action=event.value, user_id=str(user_id) if user_id else None, **metadata)
