"""FastAPI dependencies — auth, DB session, services."""

import uuid
from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from starlette import status

from app.core.security.rate_limiter import RateLimiter
from app.db.database_session import get_read_session, get_session
from app.db.repositories.api_key_repository import ApiKeyRepository
from app.db.repositories.conversation_repository import ConversationRepository
from app.db.repositories.user_repository import UserRepository
from app.features.api_keys.api_key_service import ApiKeyService
from app.features.audit.audit_log_service import AuditEvent, AuditLogService
from app.features.auth.token_authentication import authenticate
from app.features.chat.chat_service import ChatService
from app.features.conversions.conversion_pipeline import ConversionPipeline
from app.features.conversions.conversion_service import ConversionService
from app.features.files.file_service import FileService
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext, GatewayKeyService
from app.features.model_catalog.model_catalog_service import ModelCatalogService
from app.features.model_routing.modality_router import ModalityRouter
from app.features.plans.user_access_service import UserAccess, UserAccessService
from app.features.usage.usage_meter import UsageMeter
from app.features.usage.usage_service import UsageService
from app.features.video.video_job_service import VideoJobService
from app.providers.registry.provider_registry import ProviderRegistry

security = HTTPBearer()


async def get_db() -> AsyncIterator[AsyncSession]:
    async for session in get_session():
        yield session


def get_redis(request: Request):
    return request.app.state.redis


def get_registry(request: Request) -> ProviderRegistry:
    return request.app.state.registry


# What a gateway key can reach: models, and nothing that manages the account or reads its data.
_GATEWAY_KEY_PATHS = (
    "/v1/", "/api/v1/chat", "/api/v1/conversions", "/api/v1/embeddings",
    "/api/v1/images", "/api/v1/audio", "/api/v1/video", "/api/v1/models",
)


async def get_current_user_id(
    request: Request, credentials: HTTPAuthorizationCredentials = Depends(security)
) -> uuid.UUID:
    try:
        user_id, gateway_key = await authenticate(credentials.credentials, request.app.state.redis)
    except ValueError as e:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
        ) from e
    if gateway_key and not request.url.path.startswith(_GATEWAY_KEY_PATHS):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "A gateway key can only call models. Log in to manage your account."
        )
    request.state.gateway_key = gateway_key
    return user_id


def get_gateway_key(
    request: Request, _user_id: uuid.UUID = Depends(get_current_user_id)
) -> GatewayKeyContext | None:
    """The gateway key this request was made with, or None for a login."""
    return request.state.gateway_key


async def get_user_access(
    request: Request, user_id: uuid.UUID = Depends(get_current_user_id)
) -> UserAccess:
    """The caller's role, plan and budget. Disabled accounts stop here, even with a live token."""
    access = await UserAccessService(request.app.state.redis).get(user_id)
    if not access:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    if not access.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
    return access


# Paths that call a model. Anything else counts only as a request.
_MODEL_CALL_PATHS = ("/v1/", "/api/v1/chat", "/api/v1/conversions", "/api/v1/embeddings", "/api/v1/images/vision", "/api/v1/audio/stt")
_MEDIA_CALL_PATHS = ("/api/v1/images/generate", "/api/v1/audio/tts", "/api/v1/video/generate")


async def rate_limit(
    request: Request, response: Response, access: UserAccess = Depends(get_user_access)
) -> None:
    """Apply the plan's limits. The headers describe the tightest one that applied."""
    limiter, limits = RateLimiter(request.app.state.redis), access.limits
    headers = await limiter.take(access.user_id, "requests", limits.requests_per_minute)
    await UsageMeter(request.app.state.redis, request.state.gateway_key).take_gateway_key_request()
    path = request.url.path
    if request.method == "POST" and path.startswith(_MODEL_CALL_PATHS):
        headers = await limiter.take(access.user_id, "model_calls", limits.model_calls_per_minute)
    elif request.method == "POST" and path.startswith(_MEDIA_CALL_PATHS):
        headers = await limiter.take(access.user_id, "media_calls", limits.media_calls_per_minute)
    response.headers.update(headers)
    # Routes that build their own response, such as streams, add these themselves.
    request.state.rate_limit_headers = headers


def get_audit_log(request: Request, session: AsyncSession = Depends(get_db)) -> AuditLogService:
    return AuditLogService(
        session, request.client.host if request.client else None, request.headers.get("user-agent")
    )


async def require_admin(
    request: Request,
    access: UserAccess = Depends(get_user_access),
    audit: AuditLogService = Depends(get_audit_log),
) -> UserAccess:
    if access.role != "admin":
        await audit.record(
            AuditEvent.ADMIN_ACCESS_DENIED, access.user_id, method=request.method, path=request.url.path
        )
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return access


# ── Repository deps ──────────────────────────────────

async def get_user_repo(session: AsyncSession = Depends(get_db)) -> UserRepository:
    return UserRepository(session)


async def get_key_repo(session: AsyncSession = Depends(get_db)) -> ApiKeyRepository:
    return ApiKeyRepository(session)


async def get_conv_repo(session: AsyncSession = Depends(get_db)) -> ConversationRepository:
    return ConversationRepository(session)


# ── Service deps ─────────────────────────────────────

async def get_key_service(
    request: Request,
    key_repo: ApiKeyRepository = Depends(get_key_repo),
) -> ApiKeyService:
    redis = request.app.state.redis
    return ApiKeyService(key_repo, redis)


async def get_model_catalog(
    request: Request,
    key_service: ApiKeyService = Depends(get_key_service),
) -> ModelCatalogService:
    return ModelCatalogService(get_registry(request), key_service, request.app.state.redis)


async def get_router(
    request: Request,
    session: AsyncSession = Depends(get_db),
    gateway_key: GatewayKeyContext | None = Depends(get_gateway_key),
) -> ModalityRouter:
    return ModalityRouter.create(session, get_registry(request), request.app.state.redis, gateway_key)


def get_gateway_key_service(request: Request, session: AsyncSession = Depends(get_db)) -> GatewayKeyService:
    return GatewayKeyService(session, request.app.state.redis)


async def get_pipeline(
    router: ModalityRouter = Depends(get_router),
) -> ConversionPipeline:
    return ConversionPipeline(router)


async def get_chat_service(
    request: Request, router: ModalityRouter = Depends(get_router)
) -> ChatService:
    return ChatService(router, request.app.state.redis)


async def get_conversion_service(
    router: ModalityRouter = Depends(get_router),
    pipeline: ConversionPipeline = Depends(get_pipeline),
) -> ConversionService:
    return ConversionService(router, pipeline)


async def get_file_service(
    session: AsyncSession = Depends(get_db),
) -> FileService:
    return FileService(session)


async def get_usage_service(
    session: AsyncSession = Depends(get_db),
) -> UsageService:
    return UsageService(session)


async def get_usage_reports(
    session: AsyncSession = Depends(get_read_session),
) -> UsageService:
    """Usage history from the read replica. It may trail the primary by a moment."""
    return UsageService(session)


def get_video_jobs(
    request: Request, gateway_key: GatewayKeyContext | None = Depends(get_gateway_key)
) -> VideoJobService:
    return VideoJobService(request.app.state.job_queue, request.app.state.redis, gateway_key)
