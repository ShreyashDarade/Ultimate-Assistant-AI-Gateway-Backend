"""Core middleware — request ID, request logging, and Prometheus instrumentation."""

import time
import uuid

import structlog
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.observability.logging_setup import get_logger
from app.core.observability.prometheus_metrics import REQUEST_COUNT, REQUEST_LATENCY

logger = get_logger(__name__)


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Generate or propagate an X-Request-ID header, and bind it to structlog."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))

        # Bind to structlog context so every log in this request includes it.
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        # Store on request state for downstream access.
        request.state.request_id = request_id

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Log method, path, status, and duration for every HTTP request."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = time.monotonic()
        response = await call_next(request)
        duration_ms = int((time.monotonic() - start) * 1000)

        # Skip noisy health/metrics endpoints.
        path = request.url.path
        if path != "/metrics" and not path.startswith("/health"):
            logger.info(
                "http_request",
                method=request.method,
                path=path,
                status=response.status_code,
                duration_ms=duration_ms,
                client=request.client.host if request.client else None,
            )

        return response


def _route_template(request: Request) -> str:
    """The path with ids replaced by their names, so metrics do not grow a series per id."""
    if "route" not in request.scope:
        return "unmatched"
    names = {str(value): f"{{{name}}}" for name, value in request.path_params.items()}
    return "/".join(names.get(part, part) for part in request.url.path.split("/"))


class PrometheusMiddleware(BaseHTTPMiddleware):
    """Increment HTTP request counters and observe latency histograms."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = time.monotonic()
        status = "500"  # an unhandled error raises through here before it becomes a response
        try:
            response = await call_next(request)
            status = str(response.status_code)
            return response
        finally:
            endpoint = _route_template(request)
            REQUEST_COUNT.labels(method=request.method, endpoint=endpoint, status=status).inc()
            REQUEST_LATENCY.labels(method=request.method, endpoint=endpoint).observe(
                time.monotonic() - start
            )
