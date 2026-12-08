"""RFC 9457 problem details for every error response.

Errors carry a stable machine-readable ``code`` next to the HTTP status.
Internal details (exception messages, stack traces, input values) never reach
the client; unexpected errors are logged with the request id instead.
"""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException as StarletteHTTPException

from framehall.api.middleware import REQUEST_ID_HEADER, request_id_from_scope

PROBLEM_MEDIA_TYPE = "application/problem+json"

log = structlog.get_logger(__name__)

_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


class FieldError(BaseModel):
    field: str
    message: str


class ProblemDetails(BaseModel):
    """RFC 9457 problem details; ``AppError.extensions`` add members (e.g. ``reasons``)."""

    model_config = ConfigDict(extra="allow")

    type: str = "about:blank"
    title: str
    status: int
    code: str
    detail: str | None = None
    instance: str | None = None
    errors: list[FieldError] | None = None


class AppError(Exception):
    """An expected error with a client-facing status, code and message."""

    def __init__(
        self,
        status: int,
        code: str,
        detail: str | None = None,
        *,
        title: str | None = None,
        headers: Mapping[str, str] | None = None,
        extensions: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(detail or code)
        self.status = status
        self.code = code
        self.detail = detail
        self.title = title or HTTPStatus(status).phrase
        self.headers = dict(headers or {})
        self.extensions = {
            key: value
            for key, value in (extensions or {}).items()
            if key not in ProblemDetails.model_fields
        }


def code_for_status(status: int) -> str:
    return _STATUS_CODES.get(status, f"http_{status}")


def problem_response(
    request: Request,
    problem: ProblemDetails,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    response_headers = dict(headers or {})
    request_id = request_id_from_scope(request.scope)
    if request_id:
        response_headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(
        content=problem.model_dump(exclude_none=True),
        status_code=problem.status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=response_headers,
    )


async def _app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)  # noqa: S101 - registered for AppError only
    problem = ProblemDetails(
        title=exc.title, status=exc.status, code=exc.code, detail=exc.detail, **exc.extensions
    )
    return problem_response(request, problem, exc.headers)


async def _http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 - registered for it only
    status = exc.status_code
    phrase = HTTPStatus(status).phrase
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail != phrase else None
    problem = ProblemDetails(
        title=phrase, status=status, code=code_for_status(status), detail=detail
    )
    return problem_response(request, problem, exc.headers)


def _field_name(location: tuple[Any, ...] | list[Any]) -> str:
    return ".".join(str(part) for part in location)


async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - registered for it only
    errors = [
        FieldError(field=_field_name(error.get("loc", ())), message=str(error.get("msg", "")))
        for error in exc.errors()
    ]
    problem = ProblemDetails(
        title="Unprocessable Content",
        status=422,
        code="validation_error",
        detail="The request is invalid.",
        errors=errors,
    )
    return problem_response(request, problem)


async def _unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    log.error(
        "unhandled_exception",
        request_id=request_id_from_scope(request.scope),
        method=request.method,
        path=request.url.path,
        exc_info=exc,
    )
    problem = ProblemDetails(
        title="Internal Server Error",
        status=500,
        code="internal_error",
        detail="An unexpected error occurred.",
    )
    return problem_response(request, problem)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(Exception, _unhandled_error_handler)
