"""Video jobs — queue generation work and report its progress to the owner."""

import uuid

from arq import ArqRedis
from redis.asyncio import Redis

from app.background_jobs.job_status_store import JobStatusStore
from app.core.exceptions import NotFoundError
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext
from app.features.usage.usage_meter import UsageMeter


class VideoJobService:
    def __init__(self, queue: ArqRedis, redis: Redis, gateway_key: GatewayKeyContext | None = None):
        self.queue = queue
        self.gateway_key = gateway_key
        self.meter = UsageMeter(redis, gateway_key)
        self.statuses = JobStatusStore(redis)

    async def enqueue(
        self,
        user_id: uuid.UUID,
        prompt: str,
        image_url: str | None,
        model: str | None,
        provider: str | None,
        options: dict,
    ) -> str:
        await self.meter.ensure_within_budget(user_id)
        job_id = uuid.uuid4().hex
        # Recorded before queueing, so a client that polls at once never sees a 404.
        await self.statuses.update(job_id, status="queued", user_id=str(user_id))
        await self.queue.enqueue_job(
            "generate_video", str(user_id), prompt, image_url, model, provider, options,
            self.gateway_key.model_dump_json() if self.gateway_key else None,
            _job_id=job_id,
        )
        return job_id

    async def get(self, job_id: str, user_id: uuid.UUID) -> dict[str, str]:
        job = await self.statuses.get(job_id)
        if not job or job.get("user_id") != str(user_id):
            raise NotFoundError("Job", job_id)
        return job
 