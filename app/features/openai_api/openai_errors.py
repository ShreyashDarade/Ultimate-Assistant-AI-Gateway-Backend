"""Errors under /v1 in OpenAI's format, so its SDKs raise the right exception."""

from collections.abc import Mapping

from fastapi import HTTPException, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import ORJSONResponse, Response

from app.core.exceptions import AppException, app_exception_handler, unhandled_exception_handler

_TYPES = {
    401: "authentication_error",
    402: "insufficient_quota",
    403: "permission_error",
    404: "not_found_error",
    429: "rate_limit_error",
}


def _is_openai_path(request: Request) -> bool:
    return request.url.path.startswith("/v1/")


def error_body(status_code: int, message: str) -> dict:
    kind = _TYPES.get(status_code, "invalid_request_error" if status_code < 500 else "api_error")
    return {"error": {"message": message, "type": kind, "param": None, "code": kind}}


def _respond(status_code: int, message: str, headers: Mapping[str, str] | None = None) -> Response:
    return ORJSONResponse(error_body(status_code, message), status_code, headers=dict(headers or {}))


async def handle_app_exception(request: Request, exc: AppException) -> Response:
    if not _is_openai_path(request):
        return await app_exception_handler(request, exc)
    message = exc.message if exc.detail in (None, exc.message) else f"{exc.message}: {exc.detail}"
    return _respond(exc.status_code, message)


async def handle_http_exception(request: Request, exc: HTTPException) -> Response:
    if not _is_openai_path(request):
        return await http_exception_handler(request, exc)
    return _respond(exc.status_code, str(exc.detail), exc.headers)


async def handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
    if not _is_openai_path(request):
        return await request_validation_exception_handler(request, exc)
    first = exc.errors()[0]
    where = ".".join(str(part) for part in first["loc"] if part != "body")
    return _respond(400, f"{where}: {first['msg']}")


async def handle_unexpected_error(request: Request, exc: Exception) -> Response:
    response = await unhandled_exception_handler(request, exc)
    return _respond(500, "Internal server error") if _is_openai_path(request) else response
