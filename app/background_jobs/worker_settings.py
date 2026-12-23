"""arq worker settings, task registry, and resources shared by all jobs."""

from arq.connections import RedisSettings
from prometheus_client import start_http_server
from redis.asyncio import Redis

from app.background_jobs.batch_transcription_job import batch_transcribe
from app.background_jobs.file_processing_job import process_file
from app.background_jobs.job_status_store import JobStatusStore
from app.background_jobs.video_generation_job import generate_video
from app.core.observability.logging_setup import setup_logging
from app.core.observability.tracing import setup_telemetry
from app.core.settings import settings
from app.db.database_session import engine
from app.providers.registry.client_pool import ClientPool
from app.providers.registry.provider_registry import ProviderRegistry
from app.providers.resilience.circuit_breaker import circuit_breaker


async def startup(ctx: dict) -> None:
    setup_logging()
    setup_telemetry()
    # arq's own connection returns bytes; the services expect decoded strings.
    ctx["app_redis"] = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    ctx["job_statuses"] = JobStatusStore(ctx["app_redis"])
    circuit_breaker.redis = ctx["app_redis"]

    ctx["client_pool"] = ClientPool()
    await ctx["client_pool"].startup()
    ctx["registry"] = ProviderRegistry(ctx["client_pool"])
    ctx["registry"].load_all()
    start_http_server(settings.WORKER_METRICS_PORT)


async def shutdown(ctx: dict) -> None:
    await ctx["client_pool"].shutdown()
    await ctx["app_redis"].aclose()
    await engine.dispose()


class WorkerSettings:
    functions = [generate_video, batch_transcribe, process_file]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    max_jobs = 10
    job_timeout = 600  # 10 min max per job
    health_check_interval = 30  # read by `arq --check`
