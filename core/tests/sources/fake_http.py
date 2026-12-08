"""An in-process HTTP server for provider tests (no network)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import httpx

type Handler = Callable[[httpx.Request], httpx.Response]


@dataclass
class SeenRequest:
    method: str
    address: str
    host: str
    path: str
    sni: str | None
    range: str | None
    if_range: str | None = None
    accept_encoding: str | None = None


@dataclass
class FakeServer:
    """Routes requests by ``Host`` header and raw (encoded) path; records what it saw."""

    routes: dict[tuple[str, str], Handler] = field(default_factory=dict)
    seen: list[SeenRequest] = field(default_factory=list)

    def route(self, host: str, path: str, handler: Handler) -> None:
        self.routes[(host, path)] = handler

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        self.seen.append(
            SeenRequest(
                method=request.method,
                address=request.url.host,
                host=host,
                path=request.url.raw_path.decode(),
                sni=request.extensions.get("sni_hostname"),
                range=request.headers.get("range"),
                if_range=request.headers.get("if-range"),
                accept_encoding=request.headers.get("accept-encoding"),
            )
        )
        raw_path = request.url.raw_path.decode().partition("?")[0]
        handler = self.routes.get((host, raw_path))
        if handler is None:
            return httpx.Response(404)
        return handler(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


def media_file(
    body: bytes,
    *,
    content_type: str = "video/mp4",
    supports_range: bool = True,
    etag: str | None = '"v1"',
    extra_headers: Mapping[str, str] | None = None,
) -> Handler:
    """A handler that serves ``body`` like a static file server.

    Honours ``Range`` and ``If-Range`` (a range is served only while the
    ``If-Range`` validator matches ``etag``).
    """

    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": content_type, "accept-ranges": "bytes"}
        if etag is not None:
            headers["etag"] = etag
        headers |= extra_headers or {}
        requested = request.headers.get("range")
        if_range = request.headers.get("if-range")
        if if_range is not None and if_range != etag:
            requested = None
        if supports_range and requested and requested.startswith("bytes="):
            start_text, _, end_text = requested[6:].partition("-")
            start = int(start_text)
            end = int(end_text) if end_text else len(body) - 1
            if start >= len(body):
                return httpx.Response(416, headers={"content-range": f"bytes */{len(body)}"})
            part = body[start : end + 1]
            headers["content-range"] = f"bytes {start}-{start + len(part) - 1}/{len(body)}"
            headers["content-length"] = str(len(part))
            content = b"" if request.method == "HEAD" else part
            return httpx.Response(206, headers=headers, content=content)
        headers.setdefault("content-length", str(len(body)))
        content = b"" if request.method == "HEAD" else body
        return httpx.Response(200, headers=headers, content=content)

    return handler


def redirect(location: str, status: int = 302) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"location": location})

    return handler
