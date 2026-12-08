"""WebVTT subtitles of playback sessions, kept per file in the transcode cache.

Text subtitle streams (SubRip, ASS/SSA, mov_text, WebVTT) are converted once
per file, all streams of the file in one FFmpeg pass (job ``media.subtitles``
on the transcode queue): reading a file for its subtitles means reading all
of it. The result lives below the transcode cache::

    subtitles/<version id>/<key>/<stream index>.vtt

``key`` is derived from the file's fingerprint, so a changed file is
converted again. The worker converts into ``.work-<job id>`` next to it and
renames that folder to ``key`` once every file is checked: a key folder is
complete as soon as it exists, and a stream without a file in it could not
be converted. Every file starts with an ``X-TIMESTAMP-MAP`` header that
places its cues on the HLS timeline (:data:`HLS_TIMELINE_OFFSET`); players of
the original file ignore it.

Every name below the transcode cache comes from server state and is opened
through directory descriptors without following links. Core only reads
(:func:`open_subtitle`); the transcode worker writes.
"""

from __future__ import annotations

import contextlib
import enum
import errno
import hashlib
import os
import re
import shutil
import stat
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

import structlog

from framehall.media.commands import HLS_TIMELINE_OFFSET
from framehall.media.errors import MediaPathError
from framehall.media.files import OpenMediaFile
from framehall.media.models import MediaAnalysis

__all__ = [
    "MAX_SUBTITLE_BYTES",
    "SUBTITLE_FOLDER",
    "TIMESTAMP_MAP",
    "SubtitleState",
    "discard_work",
    "open_subtitle",
    "publish_subtitles",
    "remove_stale_subtitles",
    "subtitle_key",
    "subtitle_versions",
    "subtitles_converted",
    "text_subtitle_indexes",
    "with_timestamp_map",
    "work_directory",
]

log = structlog.get_logger(__name__)

SUBTITLE_FOLDER = "subtitles"
MAX_SUBTITLE_BYTES = 16 * 1024 * 1024
"""Larger converted files are left out (a film's subtitles take a few hundred KiB)."""
TIMESTAMP_MAP = f"X-TIMESTAMP-MAP=MPEGTS:{HLS_TIMELINE_OFFSET * 90_000},LOCAL:00:00:00.000"
"""Cue time 0 is media time ``HLS_TIMELINE_OFFSET`` (90 kHz, RFC 8216 section 3.5)."""

_KEY = re.compile(r"[0-9a-f]{32}")
_VERSION = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_WORK_PREFIX = ".work-"
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


class SubtitleState(enum.Enum):
    """Why :func:`open_subtitle` returned no file."""

    PENDING = "pending"
    """The file's subtitles are not converted yet."""
    UNAVAILABLE = "unavailable"
    """They are converted, but this stream could not be."""


def subtitle_key(fingerprint: str) -> str:
    """Folder name for the subtitles of one state of a file."""
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:32]


def text_subtitle_indexes(analysis: MediaAnalysis) -> list[int]:
    """Stream indexes of the subtitles that can be converted to WebVTT."""
    return [stream.index for stream in analysis.subtitle_streams if stream.text_based]


def with_timestamp_map(data: bytes) -> bytes | None:
    """``data`` with :data:`TIMESTAMP_MAP` in its header; ``None`` if it is not WebVTT."""
    try:
        text = data.decode("utf-8").removeprefix("﻿")
    except UnicodeDecodeError:
        return None
    first, _, rest = text.partition("\n")
    first = first.rstrip("\r")
    if first != "WEBVTT" and not first.startswith(("WEBVTT ", "WEBVTT\t")):
        return None
    lines = rest.split("\n")
    header: list[str] = []
    position = 0
    while position < len(lines) and lines[position].rstrip("\r"):
        if not lines[position].startswith("X-TIMESTAMP-MAP"):
            header.append(lines[position])
        position += 1
    body = "\n".join(lines[position:])
    return ("\n".join(["WEBVTT", TIMESTAMP_MAP, *header]) + "\n" + body).encode("utf-8")


# Core: reading


def open_subtitle(
    root: Path, version_id: uuid.UUID, key: str, index: int
) -> OpenMediaFile | SubtitleState:
    """Open the converted subtitle stream ``index`` of a file (``root``: the transcode cache)."""
    _check_key(key)
    try:
        key_fd = _walk(root, (SUBTITLE_FOLDER, str(version_id), key))
    except FileNotFoundError:
        return SubtitleState.PENDING
    except OSError as exc:  # a link or a file where a folder belongs
        msg = "the subtitle cache cannot be opened"
        raise MediaPathError(msg) from exc
    try:
        name = f"{index}.vtt"
        try:
            fd = os.open(name, _FILE_FLAGS, dir_fd=key_fd)
        except FileNotFoundError:
            return SubtitleState.UNAVAILABLE
        except OSError as exc:
            msg = "the subtitle file cannot be opened"
            raise MediaPathError(msg) from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                msg = "the subtitle file is not a regular file"
                raise MediaPathError(msg)
        except BaseException:
            os.close(fd)
            raise
        path = root / SUBTITLE_FOLDER / str(version_id) / key / name
        return OpenMediaFile(fd=fd, path=path, size=info.st_size, mtime_ns=info.st_mtime_ns)
    finally:
        os.close(key_fd)


def subtitles_converted(root: Path, version_id: uuid.UUID, key: str) -> bool:
    """Whether the file's subtitles are converted (also when none could be)."""
    _check_key(key)
    try:
        fd = _walk(root, (SUBTITLE_FOLDER, str(version_id), key))
    except FileNotFoundError:
        return False
    os.close(fd)
    return True


# Transcode worker: converting


def work_directory(root: Path, version_id: uuid.UUID, job_id: uuid.UUID) -> Path:
    """Create ``subtitles/<version>/.work-<job>`` for one conversion and return its path.

    Folders are created one at a time and never through a link; a work folder
    left by an earlier attempt of the job is replaced.
    """
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in (SUBTITLE_FOLDER, str(version_id)):
            with contextlib.suppress(FileExistsError):
                os.mkdir(name, 0o700, dir_fd=fd)
            next_fd = _open_directory(name, fd)
            os.close(fd)
            fd = next_fd
        work = _work_name(job_id)
        _remove(fd, work)
        os.mkdir(work, 0o700, dir_fd=fd)
    finally:
        os.close(fd)
    return root / SUBTITLE_FOLDER / str(version_id) / work


def publish_subtitles(
    root: Path, version_id: uuid.UUID, key: str, job_id: uuid.UUID, indexes: Sequence[int]
) -> list[int]:
    """Check the converted files and publish the job's work folder as ``key``.

    Each ``<index>.vtt`` of ``indexes`` gets :data:`TIMESTAMP_MAP`; a file
    that is missing, larger than :data:`MAX_SUBTITLE_BYTES` or not WebVTT is
    left out, as is anything else in the folder. With no ``indexes`` an empty
    folder is published: the file's subtitles could not be converted. Older
    keys of the version are removed. Returns the published indexes.
    """
    _check_key(key)
    version_fd = _walk(root, (SUBTITLE_FOLDER, str(version_id)))
    try:
        work = _work_name(job_id)
        published = _check_files(version_fd, work, indexes)
        try:
            os.rename(work, key, src_dir_fd=version_fd, dst_dir_fd=version_fd)
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise
            # Another conversion of the same file was published first.
            _remove(version_fd, work)
        for name in os.listdir(version_fd):
            if _KEY.fullmatch(name) and name != key:
                _remove(version_fd, name)
    finally:
        os.close(version_fd)
    return published


def discard_work(root: Path, version_id: uuid.UUID, job_id: uuid.UUID) -> None:
    """Remove the job's work folder (a conversion that may be tried again)."""
    try:
        version_fd = _walk(root, (SUBTITLE_FOLDER, str(version_id)))
    except FileNotFoundError:
        return
    try:
        _remove(version_fd, _work_name(job_id))
    finally:
        os.close(version_fd)


def _check_files(version_fd: int, work: str, indexes: Sequence[int]) -> list[int]:
    wanted = {f"{index}.vtt": index for index in indexes}
    published: list[int] = []
    work_fd = _open_directory(work, version_fd)
    try:
        for name in sorted(os.listdir(work_fd)):
            index = wanted.get(name)
            data = _read_small(work_fd, name) if index is not None else None
            _remove(work_fd, name)
            converted = with_timestamp_map(data) if data is not None else None
            if index is None:
                continue
            if converted is None:
                log.warning("media_subtitle_left_out", stream_index=index)
                continue
            _write_new(work_fd, name, converted)
            published.append(index)
    finally:
        os.close(work_fd)
    return sorted(published)


# Transcode worker: the sweep


def subtitle_versions(root: Path) -> list[uuid.UUID]:
    """Versions that have a folder in the subtitle cache."""
    try:
        fd = _walk(root, (SUBTITLE_FOLDER,))
    except FileNotFoundError:
        return []
    try:
        return [uuid.UUID(name) for name in os.listdir(fd) if _VERSION.fullmatch(name)]
    finally:
        os.close(fd)


def remove_stale_subtitles(
    root: Path, keys: Mapping[uuid.UUID, str], *, grace: float, work_grace: float
) -> int:
    """Remove subtitles of files that are gone or changed, and abandoned work folders.

    ``keys`` holds the current key of every version that still exists. A
    version folder without one goes once it is ``grace`` seconds old, a work
    folder once it is ``work_grace`` seconds old (longer than a job runs).
    Other names are left alone. Returns how many folders were removed.
    """
    try:
        subtitles_fd = _walk(root, (SUBTITLE_FOLDER,))
    except FileNotFoundError:
        return 0
    removed = 0
    now = time.time()
    try:
        for name in os.listdir(subtitles_fd):
            if not _VERSION.fullmatch(name):
                continue
            key = keys.get(uuid.UUID(name))
            try:
                if key is None:
                    if _age(subtitles_fd, name, now) >= grace:
                        _remove(subtitles_fd, name)
                        removed += 1
                    continue
                removed += _remove_stale_keys(subtitles_fd, name, key, now, work_grace)
            except FileNotFoundError:
                continue
            except OSError as exc:
                log.warning("media_subtitles_not_removed", version=name, error=type(exc).__name__)
    finally:
        os.close(subtitles_fd)
    return removed


def _remove_stale_keys(
    subtitles_fd: int, version: str, key: str, now: float, work_grace: float
) -> int:
    try:
        version_fd = _open_directory(version, subtitles_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):  # not a folder: never ours
            _remove(subtitles_fd, version)
            return 1
        raise
    removed = 0
    try:
        for name in os.listdir(version_fd):
            stale_key = _KEY.fullmatch(name) is not None and name != key
            old_work = name.startswith(_WORK_PREFIX) and _age(version_fd, name, now) >= work_grace
            if stale_key or old_work:
                _remove(version_fd, name)
                removed += 1
    finally:
        os.close(version_fd)
    return removed


# Descriptor helpers


def _check_key(key: str) -> None:
    if not _KEY.fullmatch(key):
        msg = "invalid subtitle cache key"
        raise ValueError(msg)


def _work_name(job_id: uuid.UUID) -> str:
    return f"{_WORK_PREFIX}{job_id}"


def _open_directory(name: str, dir_fd: int) -> int:
    return os.open(name, _DIRECTORY_FLAGS, dir_fd=dir_fd)


def _walk(root: Path, names: Sequence[str]) -> int:
    """Open ``root``, then each folder of ``names`` below it without following links."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in names:
            next_fd = _open_directory(name, fd)
            os.close(fd)
            fd = next_fd
    except BaseException:
        os.close(fd)
        raise
    return fd


def _age(dir_fd: int, name: str, now: float) -> float:
    return now - os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mtime


def _remove(dir_fd: int, name: str) -> None:
    """Remove ``name`` below ``dir_fd``: a folder with its contents, a link itself."""
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(name, dir_fd=dir_fd)
    else:
        os.unlink(name, dir_fd=dir_fd)


def _read_small(dir_fd: int, name: str) -> bytes | None:
    """The contents of a regular file of at most :data:`MAX_SUBTITLE_BYTES`, else ``None``."""
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=dir_fd)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SUBTITLE_BYTES:
            return None
        data = handle.read(MAX_SUBTITLE_BYTES + 1)
    return data if len(data) <= MAX_SUBTITLE_BYTES else None


def _write_new(dir_fd: int, name: str, data: bytes) -> None:
    fd = os.open(name, _WRITE_FLAGS, 0o600, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
