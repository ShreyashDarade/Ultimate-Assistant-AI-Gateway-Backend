import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.file_model import File


class FileRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, file_id: uuid.UUID, user_id: uuid.UUID) -> File | None:
        result = await self.session.execute(
            select(File).where(File.id == file_id, File.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def delete(self, file: File) -> None:
        await self.session.delete(file)
        await self.session.flush()

    async def create(self, file: File) -> File:
        self.session.add(file)
        await self.session.flush()
        return file
 