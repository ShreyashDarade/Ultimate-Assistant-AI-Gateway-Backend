import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.gateway_key_model import GatewayKey
from app.db.models.team_model import Team


class GatewayKeyRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, key: GatewayKey) -> GatewayKey:
        self.session.add(key)
        await self.session.flush()
        return key

    async def use(self, key_hash: str) -> tuple[GatewayKey, Team | None] | None:
        """The live key with this hash and its team. Notes the time it was used."""
        result = await self.session.execute(
            update(GatewayKey)
            .where(
                GatewayKey.key_hash == key_hash,
                GatewayKey.revoked_at.is_(None),
                GatewayKey.expires_at.is_(None) | (GatewayKey.expires_at > func.now()),
            )
            .values(last_used_at=func.now())
            .returning(GatewayKey)
        )
        key = result.scalar_one_or_none()
        if not key:
            return None
        return key, await self.session.get(Team, key.team_id) if key.team_id else None

    async def get(self, key_id: uuid.UUID) -> GatewayKey | None:
        return await self.session.get(GatewayKey, key_id)

    async def list_live(
        self, user_id: uuid.UUID | None = None, team_id: uuid.UUID | None = None
    ) -> list[GatewayKey]:
        query = select(GatewayKey).where(GatewayKey.revoked_at.is_(None)).order_by(GatewayKey.created_at.desc())
        if user_id:
            query = query.where(GatewayKey.user_id == user_id)
        if team_id:
            query = query.where(GatewayKey.team_id == team_id)
        return list((await self.session.execute(query)).scalars().all())
 