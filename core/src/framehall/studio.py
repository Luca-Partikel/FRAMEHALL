"""The Studio web app, served by Core from ``/`` (ADR-0008).

``FRAMEHALL_STUDIO_DIR`` names the built Studio (the output of ``vite
build``). Core reads it once when it starts: regular files only, no links
and no hidden names, so no request can reach a file outside it, and nothing
written there later changes what Core serves until it restarts. ``/api`` and
``/health`` stay Core's own: an unknown path there is still a JSON ``404``.
Every other ``GET`` or ``HEAD`` without a file answers ``index.html``, so the
Studio's own routes work on reload, except under ``/assets/``, where a
missing file is a ``404``: a page cached from an older release fails loudly
instead of reading HTML as a script.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from email.utils import formatdate
from pathlib import Path, PurePosixPath
from typing import Final

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Match, Route
from starlette.types import Scope

from framehall.media import plan_file_reply

INDEX: Final = "index.html"
ASSETS: Final = "assets/"
# Core's own paths: never answered with the Studio.
RESERVED_PREFIXES: Final = ("/api", "/health")
MAX_FILES: Final = 2000
MAX_TOTAL_BYTES: Final = 128 * 1024 * 1024
MAX_DEPTH: Final = 8

# Hashed file names under assets/ never change their content.
IMMUTABLE: Final = "public, max-age=31536000, immutable"
REVALIDATE: Final = "no-cache"

# React Aria adds one fixed <style> element (``touch-action`` for pressable
# elements, id ``react-aria-pressable-style``); its hash lets exactly that text
# in. If an update of React Aria changes the text, browsers block it and report
# the new hash in the console: put that one here.
REACT_ARIA_STYLE_HASH: Final = "'sha256-38RhXrc7EdReTKsOm23ZPOCUgniTUUcjky8QOOrQx6o='"
# The Studio loads nothing from other origins and runs no inline code (WEB-01,
# WEB-02); no page may frame it (WEB-03). blob: lets it show a picture chosen
# for upload before sending it.
CONTENT_SECURITY_POLICY: Final = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        f"style-src 'self' {REACT_ARIA_STYLE_HASH}",
        "img-src 'self' blob:",
        "media-src 'self'",
        "font-src 'self'",
        "connect-src 'self'",
        "manifest-src 'self'",
        "worker-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
# Referrer-Policy stays same-origin, not no-referrer: with no-referrer the
# browser sends ``Origin: null`` on the Studio's own POSTs, which the
# same-origin check of the API refuses.
SECURITY_HEADERS: Final[Mapping[str, str]] = {
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "cross-origin-opener-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "referrer-policy": "same-origin",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
}

_CONTENT_TYPES: Final[Mapping[str, str]] = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".map": "application/json",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".avif": "image/avif",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
}
_FALLBACK_TYPE: Final = "application/octet-stream"
_OPEN_FLAGS: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC


class StudioError(Exception):
    """The Studio directory cannot be served."""


@dataclass(frozen=True, slots=True)
class StudioFile:
    body: bytes
    content_type: str
    etag: str
    last_modified: str
    cache_control: str


@dataclass(frozen=True, slots=True)
class Studio:
    """The files of a built Studio by their path below ``/`` (``assets/app.js``)."""

    files: Mapping[str, StudioFile]

    @property
    def index(self) -> StudioFile:
        return self.files[INDEX]

    def find(self, path: str) -> StudioFile | None:
        """The file a request path names, ``index.html`` for the Studio's own
        routes, or ``None`` for a missing file under ``/assets/``."""
        name = path.removeprefix("/")
        found = self.files.get(name)
        if found is not None:
            return found
        if name.startswith(ASSETS):
            return None
        return self.index


def content_type(name: str) -> str:
    return _CONTENT_TYPES.get(PurePosixPath(name).suffix.lower(), _FALLBACK_TYPE)


def load_studio(directory: Path) -> Studio:
    """Read the built Studio below ``directory``; raises :class:`StudioError` if it
    has no ``index.html`` or is too large. Links and hidden names are left out."""
    files: dict[str, StudioFile] = {}
    total = 0
    pending: list[tuple[Path, int]] = [(directory, 0)]
    while pending:
        folder, depth = pending.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError as exc:
            msg = f"the Studio directory cannot be read: {folder}"
            raise StudioError(msg) from exc
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth < MAX_DEPTH:
                    pending.append((Path(entry.path), depth + 1))
                continue
            if not entry.is_file(follow_symlinks=False):
                continue  # links, sockets, devices
            name = Path(entry.path).relative_to(directory).as_posix()
            body, mtime_ns = _read(Path(entry.path))
            if body is None:
                continue
            total += len(body)
            if len(files) >= MAX_FILES or total > MAX_TOTAL_BYTES:
                msg = (
                    f"the Studio directory holds more than {MAX_FILES} files or "
                    f"{MAX_TOTAL_BYTES} bytes: {directory}"
                )
                raise StudioError(msg)
            files[name] = StudioFile(
                body=body,
                content_type=content_type(name),
                etag=f'"{hashlib.sha256(body).hexdigest()[:32]}"',
                last_modified=formatdate(mtime_ns / 1_000_000_000, usegmt=True),
                cache_control=IMMUTABLE if name.startswith(ASSETS) else REVALIDATE,
            )
    if INDEX not in files:
        msg = f"the Studio directory has no {INDEX}: {directory}"
        raise StudioError(msg)
    return Studio(files=files)


def _read(path: Path) -> tuple[bytes | None, int]:
    """The bytes of a regular file, opened without following a link."""
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except OSError:
        return None, 0  # became a link or vanished since the listing
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None, 0
        return file.read(), info.st_mtime_ns


def is_reserved(path: str) -> bool:
    """Whether ``path`` belongs to Core itself (``/api``, ``/health`` and below)."""
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in RESERVED_PREFIXES)


def reply(studio: Studio, request: Request) -> Response:
    """Answer a ``GET`` or ``HEAD`` with a Studio file (ranges for the intro videos)."""
    found = studio.find(request.url.path)
    if found is None:
        raise HTTPException(404)
    size = len(found.body)
    planned = plan_file_reply(
        method=request.method,
        size=size,
        etag=found.etag,
        last_modified=found.last_modified,
        content_type=found.content_type,
        range_header=request.headers.get("range"),
        if_range=request.headers.get("if-range"),
        if_none_match=request.headers.get("if-none-match"),
    )
    headers = dict(planned.headers)
    headers.update(SECURITY_HEADERS)
    headers["cache-control"] = found.cache_control
    body = b""
    if planned.body is not None:
        body = found.body[planned.body.start : planned.body.end + 1]
    return Response(body, status_code=planned.status, headers=headers)


class StudioRoute(Route):
    """``GET``/``HEAD`` of every path outside ``/api`` and ``/health``.

    Unlike a plain catch-all route, it does not match Core's own paths at
    all, so an unknown API path keeps its ``404`` (not ``405``) for every
    method. Add it after every other route.
    """

    def __init__(self, studio: Studio) -> None:
        async def endpoint(request: Request) -> Response:
            return reply(studio, request)

        super().__init__("/{path:path}", endpoint, methods=["GET", "HEAD"], include_in_schema=False)

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if scope["type"] == "http" and is_reserved(str(scope.get("path", ""))):
            return Match.NONE, {}
        return super().matches(scope)
