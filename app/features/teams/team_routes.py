"""Team routes. A team shares one monthly budget between the gateway keys of its members.

Calls still use the provider keys of the member who created the gateway key.
"""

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
from app.db.models.team_member_model import TeamMember
from app.db.models.team_model import Team
from app.db.repositories.team_repository import TeamRepository
from app.db.repositories.usage_repository import UsageRepository
from app.db.repositories.user_repository import UserRepository
from app.features.audit.audit_log_service import AuditEvent, AuditLogService
from app.features.gateway_keys.gateway_key_schemas import GatewayKeyResponse
from app.features.gateway_keys.gateway_key_service import GatewayKeyService
from app.features.teams.team_schemas import (
    AddTeamMemberRequest,
    CreateTeamRequest,
    TeamMemberResponse,
    TeamResponse,
    TeamUsageItem,
    UpdateTeamRequest,
)
from app.features.usage.spend_tracker import month_start

router = APIRouter(prefix="/teams", tags=["teams"], dependencies=[Depends(rate_limit)])


async def get_membership(
    team_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_db),
) -> TeamMember:
    # 404 rather than 403, so outsiders cannot find out which teams exist.
    member = await TeamRepository(session).get_member(team_id, user_id)
    if not member:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
    return member


async def require_owner(member: TeamMember = Depends(get_membership)) -> TeamMember:
    if member.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a team owner can do this")
    return member


@router.post("", response_model=TeamResponse, status_code=status.HTTP_201_CREATED)
async def create_team(
    req: CreateTeamRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_db),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Create a team. You become its owner."""
    team = await TeamRepository(session).create(Team(**req.model_dump()), user_id)
    await audit.record(AuditEvent.TEAM_CREATED, user_id, team_id=str(team.id), name=team.name)
    return await _to_response(session, team, "owner")


@router.get("", response_model=list[TeamResponse])
async def list_teams(
    user_id: uuid.UUID = Depends(get_current_user_id), session: AsyncSession = Depends(get_db)
):
    """Teams you belong to, with this month's spend."""
    return [await _to_response(session, t, role) for t, role in await TeamRepository(session).list_for_user(user_id)]


@router.patch("/{team_id}", response_model=TeamResponse)
async def update_team(
    team_id: uuid.UUID,
    req: UpdateTeamRequest,
    owner: TeamMember = Depends(require_owner),
    session: AsyncSession = Depends(get_db),
    service: GatewayKeyService = Depends(get_gateway_key_service),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Rename the team or change its budget. A new budget applies at once."""
    team = await TeamRepository(session).get(team_id)
    changes = req.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(team, field, value)
    await audit.record(
        AuditEvent.TEAM_UPDATED, owner.user_id, team_id=str(team_id), after={k: str(v) for k, v in changes.items()}
    )
    await service.forget(*await service.keys.list_live(team_id=team_id))
    return await _to_response(session, team, "owner")


@router.delete("/{team_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_team(
    team_id: uuid.UUID,
    owner: TeamMember = Depends(require_owner),
    session: AsyncSession = Depends(get_db),
    service: GatewayKeyService = Depends(get_gateway_key_service),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Delete the team and its gateway keys. Usage history stays with the members."""
    keys = await service.keys.list_live(team_id=team_id)
    teams = TeamRepository(session)
    await teams.delete(await teams.get(team_id))
    await audit.record(AuditEvent.TEAM_DELETED, owner.user_id, team_id=str(team_id), keys=len(keys))
    await service.forget(*keys)


@router.get("/{team_id}/members", response_model=list[TeamMemberResponse], dependencies=[Depends(get_membership)])
async def list_members(team_id: uuid.UUID, session: AsyncSession = Depends(get_db)):
    return [
        TeamMemberResponse(user_id=user.id, email=user.email, role=role)
        for user, role in await TeamRepository(session).list_members(team_id)
    ]


@router.post("/{team_id}/members", response_model=TeamMemberResponse, status_code=status.HTTP_201_CREATED)
async def add_member(
    team_id: uuid.UUID,
    req: AddTeamMemberRequest,
    owner: TeamMember = Depends(require_owner),
    session: AsyncSession = Depends(get_db),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Add someone who already has an account."""
    user = await UserRepository(session).get_by_email(req.email)
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No account with this email")
    teams = TeamRepository(session)
    if await teams.get_member(team_id, user.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")
    await teams.add_member(team_id, user.id, req.role)
    await audit.record(
        AuditEvent.TEAM_MEMBER_ADDED, owner.user_id, team_id=str(team_id), member_id=str(user.id), role=req.role
    )
    return TeamMemberResponse(user_id=user.id, email=user.email, role=req.role)


@router.delete("/{team_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    team_id: uuid.UUID,
    member_id: uuid.UUID,
    caller: TeamMember = Depends(get_membership),
    session: AsyncSession = Depends(get_db),
    service: GatewayKeyService = Depends(get_gateway_key_service),
    audit: AuditLogService = Depends(get_audit_log),
):
    """Remove a member, or leave the team yourself. Their team keys stop working."""
    if caller.role != "owner" and caller.user_id != member_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a team owner can do this")
    teams = TeamRepository(session)
    member = await teams.get_member(team_id, member_id)
    if not member:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not a member of this team")
    if member.role == "owner" and await teams.count_owners(team_id) == 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A team needs an owner. Add another, or delete the team")
    await service.revoke(*await service.keys.list_live(user_id=member_id, team_id=team_id))
    await teams.remove_member(member)
    await audit.record(
        AuditEvent.TEAM_MEMBER_REMOVED, caller.user_id, team_id=str(team_id), member_id=str(member_id)
    )


@router.get("/{team_id}/keys", response_model=list[GatewayKeyResponse], dependencies=[Depends(require_owner)])
async def list_team_keys(
    team_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    service: GatewayKeyService = Depends(get_gateway_key_service),
):
    """Every live key of the team. Revoke one with DELETE /gateway-keys/{id}."""
    keys = await service.keys.list_live(team_id=team_id)
    spent = await UsageRepository(session).cost_by_gateway_key([k.id for k in keys], month_start())
    return [
        GatewayKeyResponse.model_validate(k).model_copy(update={"spent_this_month_usd": float(spent.get(k.id, 0))})
        for k in keys
    ]


@router.get("/{team_id}/usage", response_model=list[TeamUsageItem], dependencies=[Depends(get_membership)])
async def team_usage(team_id: uuid.UUID, session: AsyncSession = Depends(get_db)):
    """This month's spend per member and model."""
    rows = await UsageRepository(session).summarize_team(team_id, month_start())
    return [TeamUsageItem.model_validate(row, from_attributes=True) for row in rows]


async def _to_response(session: AsyncSession, team: Team, role: str) -> TeamResponse:
    return TeamResponse(
        id=team.id,
        name=team.name,
        your_role=role,
        monthly_budget_usd=team.monthly_budget_usd,
        spent_this_month_usd=float(await UsageRepository(session).total_team_cost(team.id, month_start())),
    )
