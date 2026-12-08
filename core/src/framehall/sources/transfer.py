"""Downloading one file over HTTP into a directory, resumably and safely.

Used by the providers that download plain files (direct URL, MediathekView).

- Data goes to ``<name>.part``; the server's validator (a strong ``ETag`` or
  ``Last-Modified``) is kept in ``<name>.part.validator``. A later attempt
  resumes with ``Range`` and ``If-Range``, so a file that changed on the
  server starts over instead of being spliced from two versions. Without a
  validator the download starts over.
- Bodies must not be content-encoded (``Accept-Encoding: identity``), so byte
  offsets refer to the file itself.
- Partial and validator files are opened without following symbolic links
  and without blocking, and must be regular files with a single link.
- The finished file is published with a hard link and never replaces an
  existing file.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient, SafeResponse
from framehall.sources.numbers import parse_decimal
from framehall.sources.paths import MAX_NAME_BYTES, PathRejectedError, PathRejection, safe_filename
from framehall.sources.urls import UrlPolicy, ValidatedUrl

PARTIAL_SUFFIX: Final = ".part"
VALIDATOR_SUFFIX: Final = ".part.validator"
MAX_VALIDATOR_BYTES: Final = 512
IDENTITY: Final = {"Accept-Encoding": "identity"}

type ProgressCallback = Callable[[int, int | None], None]
"""Called with ``(bytes on disk, expected total or None)``."""

type MediaCheck = Callable[[SafeResponse, str], str]
"""Checks that a response is the expected kind of file; returns its content
type or raises ``FetchError(NOT_MEDIA)``. Gets the response and file name."""


@dataclass(frozen=True, slots=True)
class DownloadOutcome:
    """A finished download. ``content_type`` is ``None`` when the partial file
    was already complete and the server sent no body."""

    path: Path
    size_bytes: int
    resumed: bool
    content_type: str | None


def content_length(response: SafeResponse) -> int | None:
    value = response.headers.get("content-length", "")
    return parse_decimal(value)


def content_range_total(value: str | None) -> int | None:
    # "bytes 0-0/12345" or "bytes */12345"
    if not value or "/" not in value:
        return None
    total = value.rsplit("/", 1)[1].strip()
    return parse_decimal(total)


def content_range_start(value: str | None) -> int | None:
    if not value or not value.startswith("bytes "):
        return None
    start = value[6:].split("-", 1)[0].strip()
    return parse_decimal(start)


def validator_of(response: SafeResponse) -> str | None:
    """A validator usable with ``If-Range``: a strong ETag, else Last-Modified."""
    etag = response.headers.get("etag", "").strip()
    if etag.startswith('"') and etag.endswith('"') and len(etag) > 2:
        candidate = etag
    else:
        candidate = response.headers.get("last-modified", "").strip()
    if not candidate or len(candidate) > MAX_VALIDATOR_BYTES or not candidate.isprintable():
        return None
    return candidate if candidate.isascii() else None


def _open_regular(path: Path, flags: int, *, truncate: bool = False) -> int:
    """Open without following links or blocking; refuse anything but a plain file.

    ``truncate`` empties the file only after the checks, so a planted hard
    link to another file is refused before anything is changed.
    """
    if flags & os.O_TRUNC:
        msg = "pass truncate=True instead of O_TRUNC"
        raise ValueError(msg)
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as error:
        if isinstance(error, FileNotFoundError):
            raise
        raise PathRejectedError(PathRejection.SPECIAL_FILE) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PathRejectedError(PathRejection.SPECIAL_FILE)
        if truncate:
            os.ftruncate(fd, 0)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _partial_size(partial: Path) -> int:
    try:
        info = partial.lstat()
    except FileNotFoundError:
        return 0
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise PathRejectedError(PathRejection.SPECIAL_FILE)
    return info.st_size


def _read_validator(path: Path) -> str | None:
    try:
        fd = _open_regular(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        data = os.read(fd, MAX_VALIDATOR_BYTES + 1)
    finally:
        os.close(fd)
    text = data.decode("ascii", errors="replace").strip()
    if len(data) > MAX_VALIDATOR_BYTES or not text or not text.isprintable():
        return None
    return text


def _write_validator(path: Path, value: str | None) -> None:
    if value is None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        return
    fd = _open_regular(path, os.O_WRONLY | os.O_CREAT, truncate=True)
    try:
        _write_all(fd, value.encode("ascii"))
    finally:
        os.close(fd)


def _truncate(partial: Path) -> None:
    os.close(_open_regular(partial, os.O_WRONLY, truncate=True))


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _publish(partial: Path, target: Path) -> None:
    """Move the finished partial file into place without replacing anything."""
    try:
        os.link(partial, target, follow_symlinks=False)
    except FileExistsError:
        raise PathRejectedError(PathRejection.ALREADY_EXISTS) from None
    except OSError:
        # Filesystems without hard links (some network shares). The standard
        # library has no rename that refuses to replace, so a file created
        # between this check and the rename would be replaced.
        if os.path.lexists(target):
            raise PathRejectedError(PathRejection.ALREADY_EXISTS) from None
        os.rename(partial, target)
        return
    os.unlink(partial)


async def _write_body(
    response: SafeResponse,
    partial: Path,
    offset: int,
    limit: int,
    expected: int | None,
    progress: ProgressCallback | None,
) -> int:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if offset else 0)
    fd = await asyncio.to_thread(_open_regular, partial, flags, truncate=not offset)
    written = offset
    try:
        async for chunk in response.iter_bytes(max_bytes=limit - offset):
            await asyncio.to_thread(_write_all, fd, chunk)
            written += len(chunk)
            if progress is not None:
                progress(written, expected)
        await asyncio.to_thread(os.fsync, fd)
    finally:
        await asyncio.to_thread(os.close, fd)
    return written


async def download_file(
    client: SafeHttpClient,
    url: ValidatedUrl,
    policy: UrlPolicy,
    directory: Path,
    filename: str,
    *,
    max_bytes: int,
    check_media: MediaCheck,
    progress: ProgressCallback | None = None,
) -> DownloadOutcome:
    """Download ``url`` into ``directory`` as ``filename`` (made safe).

    The caller has checked the download permission and chosen a directory
    inside a configured destination.
    """
    if not directory.is_absolute():
        raise PathRejectedError(PathRejection.INVALID)
    directory = await asyncio.to_thread(directory.resolve, True)
    if not await asyncio.to_thread(directory.is_dir):
        raise PathRejectedError(PathRejection.NOT_A_DIRECTORY)
    name = safe_filename(filename, max_bytes=MAX_NAME_BYTES - len(VALIDATOR_SUFFIX))
    target = directory / name
    partial = directory / f"{name}{PARTIAL_SUFFIX}"
    validator_path = directory / f"{name}{VALIDATOR_SUFFIX}"
    if await asyncio.to_thread(os.path.lexists, target):
        raise PathRejectedError(PathRejection.ALREADY_EXISTS)
    offset = await asyncio.to_thread(_partial_size, partial)
    validator = await asyncio.to_thread(_read_validator, validator_path) if offset else None
    if offset and validator is None:
        offset = 0  # cannot tell whether the file changed: start over
    headers = dict(IDENTITY)
    if offset and validator is not None:
        headers |= {"Range": f"bytes={offset}-", "If-Range": validator}

    async with client.stream("GET", url, policy, headers=headers) as response:
        status = response.status_code
        content_range = response.headers.get("content-range")
        if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
            raise FetchError(FetchFailure.PROTOCOL)
        resumed = False
        if status == 206 and offset:
            if content_range_start(content_range) != offset:
                await asyncio.to_thread(_truncate, partial)
                raise FetchError(FetchFailure.PROTOCOL)
            resumed = True
        elif status == 200:
            offset = 0
            await asyncio.to_thread(_write_validator, validator_path, validator_of(response))
        elif (
            status == 416
            and offset
            and offset <= max_bytes
            and content_range_total(content_range) == offset
        ):
            resumed = True  # already complete; only publishing was missing
        elif status == 416 and offset:
            await asyncio.to_thread(_truncate, partial)
            raise FetchError(FetchFailure.HTTP_STATUS, status=status)
        else:
            raise FetchError(FetchFailure.HTTP_STATUS, status=status)

        content_type: str | None = None
        written = offset
        if status != 416:
            content_type = check_media(response, name)
            length = content_length(response)
            expected = offset + length if length is not None else None
            if expected is not None and expected > max_bytes:
                raise FetchError(FetchFailure.TOO_LARGE)
            written = await _write_body(response, partial, offset, max_bytes, expected, progress)
            if expected is not None and written != expected:
                raise FetchError(FetchFailure.PROTOCOL)
    await asyncio.to_thread(_publish, partial, target)
    await asyncio.to_thread(_write_validator, validator_path, None)
    return DownloadOutcome(
        path=target, size_bytes=written, resumed=resumed, content_type=content_type
    )
