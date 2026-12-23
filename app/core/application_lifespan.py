from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI
from redis.asyncio import Redis

from app.core.observability.logging_setup import get_logger, setup_logging
from app.core.observability.tracing import setup_telemetry
from app.core.settings import settings
from app.db.database_session import engine, replica_engine
from app.providers.registry.client_pool import ClientPool
from app.providers.registry.provider_registry import ProviderRegistry
from app.providers.resilience.circuit_breaker import circuit_breaker

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # ── Startup ──────────────────────────────────────
    setup_logging()
    setup_telemetry()
    logger.info("starting", app=settings.APP_NAME, env=settings.APP_ENV)

    # Redis
    app.state.redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    await app.state.redis.ping()
    circuit_breaker.redis = app.state.redis
    logger.info("redis_connected")

    # Background job queue
    app.state.job_queue = await create_pool(RedisSettings.from_dsn(settings.REDIS_URL))

    # HTTP client pool (shared httpx clients per provider)
    app.state.client_pool = ClientPool()
    await app.state.client_pool.startup()
    logger.info("client_pool_ready")

    # Provider registry (loads all adapters, builds capability map)
    app.state.registry = ProviderRegistry(app.state.client_pool)
    app.state.registry.load_all()
    logger.info("provider_registry_loaded", providers=len(app.state.registry.providers))

    yield

    # ── Shutdown ─────────────────────────────────────
    logger.info("shutting_down")
    await app.state.client_pool.shutdown()
    await app.state.job_queue.aclose()
    await app.state.redis.aclose()
    await engine.dispose()
    await replica_engine.dispose()
    logger.info("shutdown_complete")
