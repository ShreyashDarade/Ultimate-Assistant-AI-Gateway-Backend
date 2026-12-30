"""Prometheus endpoint."""

import os

from fastapi import APIRouter, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    Gauge,
    generate_latest,
    multiprocess,
)

from app.providers.resilience.circuit_breaker import circuit_breaker

router = APIRouter()

ARQ_QUEUE_KEY = "arq:queue"


def _process_metrics() -> bytes:
    if "PROMETHEUS_MULTIPROC_DIR" not in os.environ:
        return generate_latest(REGISTRY)
    # Several workers share one port, so add up what each of them recorded.
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    return generate_latest(registry)


async def _shared_metrics(request: Request) -> bytes:
    """State kept in Redis. Every instance reports the same value: aggregate with max()."""
    registry = CollectorRegistry()
    queue_depth = Gauge("job_queue_depth", "Background jobs waiting or running", registry=registry)
    breaker_open = Gauge(
        "circuit_breaker_open", "1 while calls to a provider are paused", ["provider"], registry=registry
    )
    queue_depth.set(await request.app.state.redis.zcard(ARQ_QUEUE_KEY))
    for name in request.app.state.registry.providers:
        breaker_open.labels(provider=name).set(await circuit_breaker.state(name) == "open")
    return generate_latest(registry)


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    body = _process_metrics()
    try:
        body += await _shared_metrics(request)
    except Exception:
        pass  # Redis is down: still report process metrics, which the alerts need most
    return Response(body, media_type=CONTENT_TYPE_LATEST)
 