"""Admin routes — users and their limits, provider health, system stats.

Every endpoint requires role='admin', and every change is written to the audit log.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette import status

from app.api.dependencies import (
    get_audit_log,
    get_registry,
    get_user_repo,
    rate_limit,
    require_admin,
)
from app.db.models.user_model import User
from app.db.repositories.user_repository import UserRepository
from app.features.admin.admin_schemas import (
    AdminUserResponse,
    ProviderHealthResponse,
    SystemStatsResponse,
    UpdateUserRequest,
)
from app.features.audit.audit_log_service import AuditEvent, AuditLogService
from app.features.plans.user_access_service import UserAccess, UserAccessService
from app.providers.contracts.capabilities import pair_label
from app.providers.registry.provider_registry import ProviderRegistry
from app.providers.resilience.circuit_breaker import circuit_breaker

router = APIRouter(
    prefix="/admin", tags=["admin"], dependencies=[Depends(rate_limit), Depends(require_admin)]
)

_HEALTH_BY_STATE = {"open": "unavailable", "half_open": "degraded", "disabled": "disabled"}


@router.get("/users", response_model=list[AdminUserResponse])
async def list_users(
    limit: int = 50, offset: int = 0, users: UserRepository = Depends(get_user_repo)
):
    """All users with their role, plan and budget."""
    return [_to_response(u) for u in await users.list_all(limit, offset)]


@router.patch("/users/{user_id}", response_model=AdminUserResponse)
async def update_user(
    user_id: uuid.UUID,
    changes: UpdateUserRequest,
    request: Request,
    admin: UserAccess = Depends(require_admin),
    users: UserRepository = Depends(get_user_repo),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Change a user's role, plan, budget or active state. Send only what should change.

    monthly_budget_usd: null removes the budget.
    """
    user = await users.get_by_id(user_id)
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    new = changes.model_dump(exclude_unset=True)
    if user_id == admin.user_id and (new.get("role", "admin") != "admin" or new.get("is_active") is False):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot remove your own admin access")

    before = {field: str(getattr(user, field)) for field in new}
    for field, value in new.items():
        setattr(user, field, value)
    await audit.record(
        AuditEvent.ADMIN_USER_UPDATED, admin.user_id,
        target_user_id=str(user_id), before=before, after={k: str(v) for k, v in new.items()},
    )
    await UserAccessService(request.app.state.redis).forget(user_id)
    return _to_response(user)


@router.get("/providers/health", response_model=list[ProviderHealthResponse])
async def provider_health(registry: ProviderRegistry = Depends(get_registry)):
    """Current state of every provider."""
    return [
        ProviderHealthResponse(
            name=name,
            status=_HEALTH_BY_STATE.get(await circuit_breaker.state(name), "healthy"),
            models_count=len(adapter.get_models()),
            capabilities=[pair_label(pair) for pair in adapter.get_capabilities()],
        )
        for name, adapter in registry.providers.items()
    ]


@router.post("/providers/{provider_name}/disable")
async def disable_provider(
    provider_name: str,
    admin: UserAccess = Depends(require_admin),
    registry: ProviderRegistry = Depends(get_registry),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Block a provider for all users until it is enabled again."""
    _require_provider(registry, provider_name)
    await circuit_breaker.disable(provider_name)
    await audit.record(AuditEvent.ADMIN_PROVIDER_DISABLED, admin.user_id, provider=provider_name)
    return {"status": "disabled", "provider": provider_name}


@router.post("/providers/{provider_name}/enable")
async def enable_provider(
    provider_name: str,
    admin: UserAccess = Depends(require_admin),
    registry: ProviderRegistry = Depends(get_registry),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Unblock a provider and reset its circuit breaker."""
    _require_provider(registry, provider_name)
    await circuit_breaker.enable(provider_name)
    await audit.record(AuditEvent.ADMIN_PROVIDER_ENABLED, admin.user_id, provider=provider_name)
    return {"status": "enabled", "provider": provider_name}


@router.get("/stats", response_model=SystemStatsResponse)
async def system_stats(registry: ProviderRegistry = Depends(get_registry)):
    return SystemStatsResponse(
        total_providers=len(registry.providers),
        total_models=sum(len(a.get_models()) for a in registry.providers.values()),
        total_capabilities=len(registry.capability_map),
    )


def _require_provider(registry: ProviderRegistry, name: str) -> None:
    if name not in registry.providers:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown provider: {name}")


def _to_response(user: User) -> AdminUserResponse:
    return AdminUserResponse(
        id=str(user.id),
        email=user.email,
        role=user.role,
        tier=user.tier,
        is_active=user.is_active,
        monthly_budget_usd=user.monthly_budget_usd,
        created_at=str(user.created_at),
    )
 