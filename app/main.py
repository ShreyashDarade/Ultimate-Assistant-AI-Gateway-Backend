"""FastAPI app factory + middleware wiring."""

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse
from starlette.exceptions import HTTPException

from app.api.api_router import api_router
from app.api.health_routes import router as health_router
from app.api.metrics_routes import router as metrics_router
from app.core.application_lifespan import lifespan
from app.core.exceptions import AppException
from app.core.observability.http_middleware import (
    PrometheusMiddleware,
    RequestIDMiddleware,
    RequestLoggingMiddleware,
)
from app.core.settings import settings
from app.features.openai_api.openai_errors import (
    handle_app_exception,
    handle_http_exception,
    handle_unexpected_error,
    handle_validation_error,
)
from app.features.openai_api.openai_routes import router as openai_router


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version="0.2.0",
        description="Multi-provider, any-to-any, BYOK AI assistant gateway",
        default_response_class=ORJSONResponse,
        lifespan=lifespan,
        docs_url="/docs" if settings.DEBUG else None,
        redoc_url="/redoc" if settings.DEBUG else None,
    )

    # ── Middleware (order matters — outermost first) ──
    # 1. Request ID — outermost so every log has it.
    app.add_middleware(RequestIDMiddleware)
    # 2. Request logging — logs after response is complete.
    app.add_middleware(RequestLoggingMiddleware)
    # 3. Prometheus instrumentation.
    app.add_middleware(PrometheusMiddleware)
    # 4. CORS.
    allow_origins = ["*"] if settings.DEBUG else settings.cors_origins_list
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        # Credentials cannot be combined with the wildcard origin per the spec.
        allow_credentials=allow_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Exception handlers ───────────────────────────
    app.add_exception_handler(AppException, handle_app_exception)
    app.add_exception_handler(HTTPException, handle_http_exception)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(Exception, handle_unexpected_error)

    # ── Routes ───────────────────────────────────────
    app.include_router(api_router)
    app.include_router(openai_router)
    app.include_router(health_router)
    app.include_router(metrics_router)

    return app
