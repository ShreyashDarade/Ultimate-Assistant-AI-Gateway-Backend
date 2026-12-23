"""File service — upload, download, parse via S3 + type-aware parsers."""

import asyncio
import uuid
from io import BytesIO

import aioboto3
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.id_generator import generate_uuid
from app.core.observability.logging_setup import get_logger
from app.core.settings import settings
from app.db.models.file_model import File
from app.db.repositories.file_repository import FileRepository

logger = get_logger(__name__)


class FileService:
    def __init__(self, session: AsyncSession):
        self.file_repo = FileRepository(session)
        self._s3_session = aioboto3.Session(
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
            region_name=settings.AWS_REGION,
        )

    async def upload(
        self, user_id: uuid.UUID, filename: str, content: bytes, mime_type: str
    ) -> File:
        file_id = generate_uuid()
        storage_key = f"uploads/{user_id}/{file_id}/{filename}"

        # Upload to S3
        async with self._s3_session.client(
            "s3", endpoint_url=settings.S3_ENDPOINT_URL
        ) as s3:
            await s3.upload_fileobj(
                BytesIO(content),
                settings.S3_BUCKET,
                storage_key,
                ExtraArgs={"ContentType": mime_type},
            )

        # Parse text content if applicable
        parsed_text = await self._parse_file(content, mime_type)

        # Create DB record
        file_record = await self.file_repo.create(File(
            id=file_id,
            user_id=user_id,
            storage_key=storage_key,
            filename=filename,
            mime_type=mime_type,
            size_bytes=len(content),
            parsed_text=parsed_text,
        ))

        logger.info("file_uploaded", file_id=str(file_id), size=len(content), mime=mime_type)
        return file_record

    async def download_url(self, file_record: File) -> str:
        async with self._s3_session.client(
            "s3", endpoint_url=settings.S3_ENDPOINT_URL
        ) as s3:
            url = await s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": settings.S3_BUCKET, "Key": file_record.storage_key},
                ExpiresIn=3600,
            )
            return url

    async def get_file(self, file_id: uuid.UUID, user_id: uuid.UUID) -> File | None:
        return await self.file_repo.get_by_id(file_id, user_id)

    async def delete(self, file_record: File) -> None:
        # Row first: if S3 then fails, the request rolls back and the file stays intact.
        await self.file_repo.delete(file_record)
        async with self._s3_session.client(
            "s3", endpoint_url=settings.S3_ENDPOINT_URL
        ) as s3:
            await s3.delete_object(Bucket=settings.S3_BUCKET, Key=file_record.storage_key)
        logger.info("file_deleted", file_id=str(file_record.id))

    async def _parse_file(self, content: bytes, mime_type: str) -> str | None:
        try:
            if mime_type == "application/pdf":
                from app.features.files.parsers.pdf_parser import parse_pdf
                return await asyncio.to_thread(parse_pdf, content)
            elif mime_type in (
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/msword",
            ):
                from app.features.files.parsers.docx_parser import parse_docx
                return await asyncio.to_thread(parse_docx, content)
            elif mime_type.startswith("text/"):
                return content.decode("utf-8", errors="replace")
        except Exception as e:
            logger.warning("parse_failed", mime=mime_type, error=str(e))
        return None
