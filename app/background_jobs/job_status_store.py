"""Job status shared between the API and the workers, kept in Redis."""

from redis.asyncio import Redis

STATUS_TTL_SECONDS = 24 * 3600


class JobStatusStore:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def update(self, job_id: str, **fields: str) -> None:
        pipe = self.redis.pipeline()
        pipe.hset(f"job:{job_id}", mapping=fields)
        pipe.expire(f"job:{job_id}", STATUS_TTL_SECONDS)
        await pipe.execute()

    async def get(self, job_id: str) -> dict[str, str]:
        return await self.redis.hgetall(f"job:{job_id}")
