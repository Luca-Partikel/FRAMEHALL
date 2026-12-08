"""Request id middleware.

Every request gets an id: a well-formed incoming ``X-Request-ID`` is kept
(so ids can be correlated across a reverse proxy), anything else is replaced.
The id is bound to every log line of the request and returned in the
response header.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import MutableMapping
from typing import Any

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
_SCOPE_KEY = "framehall.request_id"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def request_id_from_scope(scope: MutableMapping[str, Any]) -> str | None:
    value = scope.get(_SCOPE_KEY)
    return value if isinstance(value, str) else None


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        incoming = None
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                incoming = value.decode("latin-1")
                break
        request_id = incoming if incoming and _VALID_ID.match(incoming) else uuid.uuid4().hex
        # Stored on the shared scope so error handlers outside this middleware see it.
        scope[_SCOPE_KEY] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            await self.app(scope, receive, send_with_id)


class NoStoreMiddleware:
    """``Cache-Control: no-store`` on API responses that do not set their own caching.

    API responses carry tokens and personal data; neither browsers nor
    intermediaries should keep them. Endpoints that serve cacheable content
    (artwork, media segments) set their own ``Cache-Control`` header.
    """

    def __init__(self, app: ASGIApp, prefix: str = "/api/") -> None:
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not str(scope.get("path", "")).startswith(self.prefix):
            await self.app(scope, receive, send)
            return

        async def send_with_cache_control(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_cache_control)


class SecurityHeadersMiddleware:
    """Headers every HTTP response of Core carries unless it sets its own.

    ``nosniff`` keeps browsers from reading a response as another type than
    the one sent (FILE-06); ``X-Frame-Options`` keeps other sites from framing
    Core's pages (WEB-03). Studio responses add their full policy
    (framehall.studio).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
            await send(message)

        await self.app(scope, receive, send_with_headers)
