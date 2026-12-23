import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.team_member_model import TeamMember
from app.db.models.team_model import Team
from app.db.models.user_model import User


class TeamRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, team: Team, owner_id: uuid.UUID) -> Team:
        self.session.add(team)
        await self.session.flush()
        await self.add_member(team.id, owner_id, "owner")
        return team

    async def get(self, team_id: uuid.UUID) -> Team | None:
        return await self.session.get(Team, team_id)

    async def delete(self, team: Team) -> None:
        await self.session.delete(team)
        await self.session.flush()

    async def list_for_user(self, user_id: uuid.UUID) -> list[tuple[Team, str]]:
        result = await self.session.execute(
            select(Team, TeamMember.role)
            .join(TeamMember, TeamMember.team_id == Team.id)
            .where(TeamMember.user_id == user_id)
            .order_by(Team.name)
        )
        return [(team, role) for team, role in result.all()]

    async def get_member(self, team_id: uuid.UUID, user_id: uuid.UUID) -> TeamMember | None:
        return await self.session.get(TeamMember, (team_id, user_id))

    async def list_members(self, team_id: uuid.UUID) -> list[tuple[User, str]]:
        result = await self.session.execute(
            select(User, TeamMember.role)
            .join(TeamMember, TeamMember.user_id == User.id)
            .where(TeamMember.team_id == team_id)
            .order_by(User.email)
        )
        return [(user, role) for user, role in result.all()]

    async def add_member(self, team_id: uuid.UUID, user_id: uuid.UUID, role: str) -> None:
        self.session.add(TeamMember(team_id=team_id, user_id=user_id, role=role))
        await self.session.flush()

    async def remove_member(self, member: TeamMember) -> None:
        await self.session.delete(member)
        await self.session.flush()

    async def count_owners(self, team_id: uuid.UUID) -> int:
        result = await self.session.execute(
            select(func.count()).where(TeamMember.team_id == team_id, TeamMember.role == "owner")
        )
        return result.scalar_one()
