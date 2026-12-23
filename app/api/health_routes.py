"""Health routes — liveness, readiness, and a detailed report."""

import asyncio

from fastapi import APIRouter, Request, Response
from sqlalchemy import text
from starlette import status

from app.core.observability.logging_setup import get_logger
from app.core.settings import settings
from app.db.database_session import engine

logger = get_logger(__name__)

router = APIRouter(tags=["health"])

CHECK_TIMEOUT_SECONDS = 3


async def _ping_postgres() -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _check(name: str, ping) -> str:
    try:
        await asyncio.wait_for(ping, CHECK_TIMEOUT_SECONDS)
        return "ok"
    except Exception as e:
        # Logged, not returned: driver errors can name hosts and users.
        logger.warning("health_check_failed", dependency=name, error=repr(e))
        return "error"


async def _check_dependencies(request: Request) -> dict[str, str]:
    redis, postgres = await asyncio.gather(
        _check("redis", request.app.state.redis.ping()),
        _check("postgres", _ping_postgres()),
    )
    return {"redis": redis, "postgres": postgres}


@router.get("/health/live")
async def live():
    """Is the process running? Checks nothing else, so an outage elsewhere never restarts it."""
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request, response: Response):
    """Can this instance serve traffic? Returns 503 so load balancers skip it when not."""
    checks = await _check_dependencies(request)
    is_ready = all(v == "ok" for v in checks.values())
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {**checks, "status": "ready" if is_ready else "not_ready"}


@router.get("/health")
async def health(request: Request):
    """Detailed report for people. Always 200; probes should use /health/ready."""
    checks = await _check_dependencies(request)
    return {
        "service": settings.APP_NAME,
        "version": request.app.version,
        **checks,
        "providers_loaded": len(request.app.state.registry.providers),
        "status": "healthy" if all(v == "ok" for v in checks.values()) else "degraded",
    }
