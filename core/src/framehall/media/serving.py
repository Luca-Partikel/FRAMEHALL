"""HTTP responses for stream URLs: library files, playlists and segments.

Stream URLs are fetched by players (AVPlayer, AirPlay receivers, hls.js,
the browser's media element) without FRAMEHALL's headers, so every response
here carries the same defensive headers (:func:`stream_headers`), and file
responses honour ``Range``, ``If-Range``, ``If-None-Match`` and ``HEAD``.

:func:`plan_file_reply` decides status and headers without touching the
file; :class:`MediaFileResponse` sends the chosen bytes from an
:class:`~framehall.media.files.OpenMediaFile` descriptor and always closes it,
also when the player disconnects halfway.

File reads run in worker threads under their own limiter
(:data:`MEDIA_READ_THREADS`), not the default pool that FastAPI uses for
synchronous endpoints: a read from a network share that stalls (an NFS hard
mount whose server is gone) then blocks other playback, never the API.

An :class:`AnswerWatch` given to a file response tells its owner when the
answer last sent bytes, and lets the owner end it early: the per-session
request cap of stream URLs ends the answer that moved least recently
instead of refusing a player's newest request.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import AsyncGenerator, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePath

import anyio
import anyio.to_thread
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from framehall.media.demux import Part
from framehall.media.errors import RangeNotSatisfiableError
from framehall.media.files import OpenMediaFile
from framehall.media.ranges import ByteRange, if_range_matches, parse_range

__all__ = [
    "MEDIA_READ_THREADS",
    "AnswerWatch",
    "CacheMode",
    "FileReply",
    "JoinedFilesResponse",
    "MediaFileResponse",
    "media_content_type",
    "media_read_limiter",
    "plan_file_reply",
    "stream_headers",
]

CHUNK_SIZE = 256 * 1024
# Threads reading library files for responses at the same time.
MEDIA_READ_THREADS = 16

_limiter: anyio.CapacityLimiter | None = None


def media_read_limiter() -> anyio.CapacityLimiter:
    """The limiter every file response reads under (shared, created on first use)."""
    global _limiter  # one limiter for the process
    if _limiter is None:
        _limiter = anyio.CapacityLimiter(MEDIA_READ_THREADS)
    return _limiter


# Extension -> Content-Type for files served as they are. Only media types:
# nothing from a library is ever sent as HTML, script or another type a
# browser would render or run.
_CONTENT_TYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/x-m4v",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".mk3d": "video/x-matroska",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".mts": "video/mp2t",
    ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg",
    ".ogv": "video/ogg",
    ".wmv": "video/x-ms-wmv",
    ".flv": "video/x-flv",
    ".3gp": "video/3gpp",
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
    ".mka": "audio/x-matroska",
    ".ac3": "audio/ac3",
    ".eac3": "audio/eac3",
    ".vtt": "text/vtt; charset=utf-8",
    ".srt": "application/x-subrip",
    ".ass": "text/x-ssa",
    ".ssa": "text/x-ssa",
    ".m3u8": "application/vnd.apple.mpegurl",
    ".m4s": "video/mp4",
}
_FALLBACK_TYPE = "application/octet-stream"


class CacheMode(StrEnum):
    """``Cache-Control`` of a stream response."""

    PRIVATE = "private"
    """Files and segments: may be kept by the player, never by a shared cache."""
    NO_STORE = "no-store"
    """Playlists: they change while a session runs."""


def media_content_type(path: str | PurePath) -> str:
    """Content-Type for a served file, from its extension; never an HTML type."""
    return _CONTENT_TYPES.get(PurePath(path).suffix.lower(), _FALLBACK_TYPE)


def stream_headers(content_type: str, *, cache: CacheMode = CacheMode.PRIVATE) -> dict[str, str]:
    """Headers every response under a stream URL carries.

    The URL holds a playback token, so it must not leak through ``Referer``;
    browsers must not guess another type than the one sent; shared caches must
    not keep anything.
    """
    return {
        "content-type": content_type,
        "cache-control": "private, no-store" if cache is CacheMode.NO_STORE else "private",
        "referrer-policy": "no-referrer",
        "x-content-type-options": "nosniff",
    }


@dataclass(frozen=True, slots=True)
class FileReply:
    """Status, headers and the bytes to send for one file request."""

    status: int
    headers: Mapping[str, str]
    body: ByteRange | None
    """Bytes to send; ``None`` sends no body (HEAD, 304, 416, empty file)."""


def plan_file_reply(
    *,
    method: str,
    size: int,
    etag: str,
    last_modified: str,
    content_type: str,
    range_header: str | None = None,
    if_range: str | None = None,
    if_none_match: str | None = None,
    extra_headers: Mapping[str, str] | None = None,
) -> FileReply:
    """Answer a ``GET`` or ``HEAD`` for a file of ``size`` bytes.

    - ``If-None-Match`` naming the current tag (or ``*``): ``304``.
    - ``GET`` with a satisfiable single ``Range``, ``If-Range`` absent or
      matching: ``206`` with that range. A range after the end: ``416``.
    - Anything else: ``200`` with the whole file.

    ``extra_headers`` (for example ``Content-Disposition`` for downloads) are
    added to every answer except ``304`` and ``416``.
    """
    method = method.upper()
    if method not in ("GET", "HEAD"):
        msg = f"files are served for GET and HEAD only, not {method}"
        raise ValueError(msg)

    headers = stream_headers(content_type)
    headers["accept-ranges"] = "bytes"
    headers["etag"] = etag
    headers["last-modified"] = last_modified

    if if_none_match is not None and _none_match_hits(if_none_match, etag):
        del headers["content-type"]
        return FileReply(status=304, headers=headers, body=None)

    if extra_headers:
        headers.update({key.lower(): value for key, value in extra_headers.items()})

    byte_range: ByteRange | None = None
    # Range is defined for GET only (RFC 9110 §14.2); HEAD describes the whole file.
    if (
        method == "GET"
        and range_header is not None
        and if_range_matches(if_range, etag=etag, last_modified=last_modified)
    ):
        try:
            byte_range = parse_range(range_header, size)
        except RangeNotSatisfiableError:
            headers["content-range"] = f"bytes */{size}"
            headers["content-length"] = "0"
            return FileReply(status=416, headers=headers, body=None)

    if byte_range is not None:
        headers["content-range"] = byte_range.content_range
        headers["content-length"] = str(byte_range.length)
        return FileReply(status=206, headers=headers, body=byte_range)

    headers["content-length"] = str(size)
    whole = ByteRange(start=0, end=size - 1, size=size) if size > 0 else None
    return FileReply(status=200, headers=headers, body=whole if method == "GET" else None)


def _none_match_hits(header: str, etag: str) -> bool:
    """Weak comparison of ``If-None-Match`` against the current tag (RFC 9110 §13.1.2)."""
    value = header.strip()
    if value == "*":
        return True
    current = etag.removeprefix("W/")
    return any(tag.strip().removeprefix("W/") == current for tag in value.split(","))


class AnswerWatch:
    """When an answer last sent bytes, and a way to end it early.

    :meth:`end` stops the body where it is, also while a send waits for a
    client that stopped reading (HTTP/2 flow control behind the proxy): the
    client gets fewer bytes than ``Content-Length`` and the server closes
    the connection, which ends the request at the client too. Ending before
    the body starts sends the headers and no body. Waiting code that has no
    answer yet looks at :attr:`ended` itself.
    """

    def __init__(self) -> None:
        self.moved_at = time.monotonic()
        self._ended = False
        self._scope: anyio.CancelScope | None = None

    @property
    def ended(self) -> bool:
        return self._ended

    def end(self) -> None:
        """End the answer (idempotent)."""
        self._ended = True
        if self._scope is not None:
            self._scope.cancel()

    def moved(self) -> None:
        self.moved_at = time.monotonic()

    @contextlib.contextmanager
    def running(self) -> Iterator[None]:
        """The body runs inside this: :meth:`end` stops it, also before it starts."""
        with anyio.CancelScope() as scope:
            self._scope = scope
            if self._ended:
                scope.cancel()
            try:
                yield
            finally:
                self._scope = None


class MediaFileResponse(StreamingResponse):
    """Sends a :class:`FileReply` from an open file and closes the file afterwards.

    The response owns ``file`` from construction on: it is closed when the
    response finishes, fails or the player disconnects, and also when the
    response is never sent (call :meth:`discard` then). Reads run under
    ``limiter`` (default :func:`media_read_limiter`). ``on_close`` is called
    once, after the file is closed. ``watch`` (optional) follows the body.
    """

    def __init__(
        self,
        file: OpenMediaFile,
        reply: FileReply,
        *,
        chunk_size: int = CHUNK_SIZE,
        limiter: anyio.CapacityLimiter | None = None,
        on_close: Callable[[], None] | None = None,
        watch: AnswerWatch | None = None,
    ) -> None:
        if chunk_size <= 0:
            msg = "chunk_size must be positive"
            raise ValueError(msg)
        self._file = file
        self._on_close = on_close
        self._watch = watch
        self._chunks = _read_range(file, reply.body, chunk_size, limiter or media_read_limiter())
        super().__init__(self._chunks, status_code=reply.status, headers=dict(reply.headers))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.discard()

    async def stream_response(self, send: Send) -> None:
        await _stream_watched(self, send, self._watch)

    async def discard(self) -> None:
        """Close the file without sending (idempotent)."""
        try:
            await self._chunks.aclose()
        finally:
            self._file.close()
            _call_once(self)


class JoinedFilesResponse(StreamingResponse):
    """Sends complete files one after another as one body, then closes them.

    For a segment of copied video, which is served as its keyframe pieces
    joined (see :mod:`framehall.media.layout`). The pieces never change once
    written, so ``Range`` is not offered (a ``200`` with the whole segment is
    always a valid answer). ``HEAD`` sends the headers only. Owns ``files``
    like :class:`MediaFileResponse`, and calls ``on_close`` once after closing them.

    With ``parts`` (one sequence per file), the body is those parts instead
    of the whole files: bytes, or ranges of the file (one track of the
    pieces, see :mod:`framehall.media.demux`). ``watch`` (optional) follows
    the body.
    """

    def __init__(
        self,
        files: Sequence[OpenMediaFile],
        *,
        method: str,
        content_type: str,
        parts: Sequence[Sequence[Part]] | None = None,
        chunk_size: int = CHUNK_SIZE,
        limiter: anyio.CapacityLimiter | None = None,
        on_close: Callable[[], None] | None = None,
        watch: AnswerWatch | None = None,
    ) -> None:
        if method not in {"GET", "HEAD"}:
            msg = f"method {method} is not served"
            raise ValueError(msg)
        if chunk_size <= 0:
            msg = "chunk_size must be positive"
            raise ValueError(msg)
        self._files = tuple(files)
        self._on_close = on_close
        self._watch = watch
        body: tuple[tuple[OpenMediaFile, tuple[Part, ...]], ...]
        if parts is None:
            body = tuple((file, (Part(offset=0, length=file.size),)) for file in self._files)
        else:
            if len(parts) != len(self._files):
                msg = "parts are needed for every file"
                raise ValueError(msg)
            body = tuple(zip(self._files, (tuple(each) for each in parts), strict=True))
            for file, file_parts in body:
                for part in file_parts:
                    if (
                        part.data is None
                        and not 0 <= part.offset <= part.offset + part.length <= file.size
                    ):
                        msg = "a part lies outside its file"
                        raise ValueError(msg)
        headers = stream_headers(content_type)
        headers["content-length"] = str(sum(part.size for _, each in body for part in each))
        self._chunks = _read_parts(
            body if method == "GET" else (), chunk_size, limiter or media_read_limiter()
        )
        super().__init__(self._chunks, status_code=200, headers=headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.discard()

    async def stream_response(self, send: Send) -> None:
        await _stream_watched(self, send, self._watch)

    async def discard(self) -> None:
        """Close the files without sending (idempotent)."""
        try:
            await self._chunks.aclose()
        finally:
            for file in self._files:
                file.close()
            _call_once(self)


async def _stream_watched(
    response: StreamingResponse, send: Send, watch: AnswerWatch | None
) -> None:
    """:meth:`StreamingResponse.stream_response`, with the body under ``watch``."""
    await send(
        {
            "type": "http.response.start",
            "status": response.status_code,
            "headers": response.raw_headers,
        }
    )
    with watch.running() if watch is not None else contextlib.nullcontext():
        if watch is not None:
            watch.moved()
        async for chunk in response.body_iterator:
            if isinstance(chunk, str):
                chunk = chunk.encode(response.charset)
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
            if watch is not None:
                watch.moved()
        await send({"type": "http.response.body", "body": b"", "more_body": False})


def _call_once(response: MediaFileResponse | JoinedFilesResponse) -> None:
    callback, response._on_close = response._on_close, None
    if callback is not None:
        callback()


async def _read_parts(
    body: Sequence[tuple[OpenMediaFile, Sequence[Part]]],
    chunk_size: int,
    limiter: anyio.CapacityLimiter,
) -> AsyncGenerator[bytes]:
    for file, parts in body:
        for part in parts:
            if part.data is not None:
                if part.data:
                    yield part.data
                continue
            if part.length == 0:
                continue
            wanted = ByteRange(start=part.offset, end=part.offset + part.length - 1, size=file.size)
            sent = 0
            async for chunk in _read_range(file, wanted, chunk_size, limiter):
                sent += len(chunk)
                yield chunk
            if sent < part.length:
                # A piece shorter than when it was opened: stop, so the client
                # sees a body shorter than Content-Length instead of wrong bytes.
                return


async def _read_range(
    file: OpenMediaFile,
    byte_range: ByteRange | None,
    chunk_size: int,
    limiter: anyio.CapacityLimiter,
) -> AsyncGenerator[bytes]:
    if byte_range is None:
        return
    offset = byte_range.start
    remaining = byte_range.length
    while remaining > 0:
        data = await anyio.to_thread.run_sync(
            os.pread, file.fd, min(chunk_size, remaining), offset, limiter=limiter
        )
        if not data:
            # The file shrank after it was opened. The client sees a short
            # body against Content-Length and retries; never pad with zeros.
            return
        offset += len(data)
        remaining -= len(data)
        yield data
