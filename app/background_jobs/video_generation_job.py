"""Async video generation task — runs in arq worker."""

import uuid

from app.core.observability.logging_setup import get_logger
from app.db.database_session import async_session_factory
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext
from app.features.model_routing.modality_router import ModalityRouter
from app.providers.contracts.provider_schemas import UnifiedRequest

logger = get_logger(__name__)


async def generate_video(
    ctx: dict,
    user_id_str: str,
    prompt: str,
    image_url: str | None,
    model: str | None,
    provider: str | None,
    options: dict | None,
    gateway_key_json: str | None = None,
):
    """Long-running video generation — dispatched from API, runs in worker."""
    job_id = ctx["job_id"]
    statuses = ctx["job_statuses"]
    await statuses.update(job_id, status="processing")
    logger.info("video_gen_start", job_id=job_id, user_id=user_id_str)

    try:
        async with async_session_factory() as session:
            gateway_key = GatewayKeyContext.model_validate_json(gateway_key_json) if gateway_key_json else None
            router = ModalityRouter.create(session, ctx["registry"], ctx["app_redis"], gateway_key)
            result = await router.route(
                UnifiedRequest(prompt=prompt, model=model, input_url=image_url, options=options),
                uuid.UUID(user_id_str),
                "image" if image_url else "text",
                "video",
                provider,
                model,
            )
        await statuses.update(job_id, status="completed", result=result.file_url or "")
        logger.info("video_gen_complete", job_id=job_id)
    except Exception as e:
        await statuses.update(job_id, status="failed", error=str(e))
        logger.error("video_gen_failed", job_id=job_id, error=str(e))
        raise
 