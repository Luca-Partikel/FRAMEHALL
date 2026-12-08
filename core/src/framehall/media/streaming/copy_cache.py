"""Download copies in the transcode cache (contract section 5).

A finished copy lives at::

    downloads/<key>/copy.mp4

below the transcode cache, where ``key`` is the :func:`~framehall.media.copies.copy_key`
of the plan and the state of the file. The transcode worker writes into
``downloads/.work-<job id>/`` and renames that folder to ``key`` once the copy
is checked, so a key folder is complete as soon as it exists. Copies with the
same key are the same file: downloads of several profiles share one.

Every name comes from server state and is opened through directory
descriptors without following links. Core only reads
(:func:`open_download_copy`); the transcode worker writes.
"""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import time
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

import structlog

from framehall.media.copies import mark_subtitle_tracks
from framehall.media.errors import MediaError, MediaPathError
from framehall.media.files import OpenMediaFile
from framehall.media.streaming.subtitles import (
    _DIRECTORY_FLAGS,
    _FILE_FLAGS,
    _KEY,
    _WORK_PREFIX,
    _age,
    _check_key,
    _remove,
    _walk,
    _work_name,
)

__all__ = [
    "COPY_FILE",
    "COPY_FOLDER",
    "CopyFile",
    "copy_work_directory",
    "discard_copy_work",
    "find_copy",
    "free_bytes",
    "open_download_copy",
    "publish_copy",
    "remove_stale_copies",
]

log = structlog.get_logger(__name__)

COPY_FOLDER = "downloads"
COPY_FILE = "copy.mp4"
_OWNER_ONLY = stat.S_IRUSR | stat.S_IWUSR


@dataclass(frozen=True, slots=True)
class CopyFile:
    """A published copy: what its downloads report and serve."""

    size_bytes: int
    mtime_ns: int

    @property
    def etag(self) -> str:
        """Strong ETag, the same rule as for original files (size and modification time)."""
        return f'"{self.size_bytes:x}-{self.mtime_ns:x}"'


def open_download_copy(root: Path, key: str) -> OpenMediaFile | None:
    """Open the copy ``key`` for reading (``root``: the transcode cache); ``None`` if absent.

    Raises :class:`MediaPathError` when a link, or a file with more than one
    name, stands where the copy or its folders belong.
    """
    _check_key(key)
    try:
        key_fd = _walk(root, (COPY_FOLDER, key))
    except FileNotFoundError:
        return None
    except OSError as exc:  # a link or a file where a folder belongs
        msg = "the download cache cannot be opened"
        raise MediaPathError(msg) from exc
    try:
        try:
            fd = os.open(COPY_FILE, _FILE_FLAGS, dir_fd=key_fd)
        except FileNotFoundError:
            return None
        except OSError as exc:
            msg = "the download copy cannot be opened"
            raise MediaPathError(msg) from exc
        try:
            info = os.fstat(fd)
            # Copies are made in place; a second name means it was not.
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                msg = "the download copy is not a regular file with one name"
                raise MediaPathError(msg)
        except BaseException:
            os.close(fd)
            raise
        path = root / COPY_FOLDER / key / COPY_FILE
        return OpenMediaFile(fd=fd, path=path, size=info.st_size, mtime_ns=info.st_mtime_ns)
    finally:
        os.close(key_fd)


def find_copy(root: Path, key: str) -> CopyFile | None:
    """Size and modification time of the copy ``key``, ``None`` if it is not published."""
    opened = open_download_copy(root, key)
    if opened is None:
        return None
    with opened:
        return CopyFile(size_bytes=opened.size, mtime_ns=opened.mtime_ns)


def free_bytes(root: Path) -> int:
    """Space left for copies on the transcode cache's file system."""
    root.mkdir(parents=True, exist_ok=True)
    info = os.statvfs(root)
    return info.f_bavail * info.f_frsize


# Transcode worker


def copy_work_directory(root: Path, job_id: uuid.UUID) -> Path:
    """Create ``downloads/.work-<job>`` for one copy and return its path.

    Folders are created one at a time and never through a link; a work folder
    left by an earlier attempt of the job is replaced.
    """
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(COPY_FOLDER, stat.S_IRWXU, dir_fd=fd)
        folder_fd = os.open(COPY_FOLDER, _DIRECTORY_FLAGS, dir_fd=fd)
        try:
            work = _work_name(job_id)
            _remove(folder_fd, work)
            os.mkdir(work, stat.S_IRWXU, dir_fd=folder_fd)
        finally:
            os.close(folder_fd)
    finally:
        os.close(fd)
    return root / COPY_FOLDER / _work_name(job_id)


def publish_copy(
    root: Path, key: str, job_id: uuid.UUID, forced_subtitles: Sequence[bool]
) -> CopyFile:
    """Finish the job's copy and publish its work folder as ``key``.

    The copy must be a non-empty regular file. Its subtitle tracks get their
    flags (:func:`~framehall.media.copies.mark_subtitle_tracks`, one entry of
    ``forced_subtitles`` per track) and it becomes readable by its owner
    only. If a copy with the same key was published first, that one stays.
    Raises :class:`MediaError` for a missing or malformed copy.
    """
    _check_key(key)
    folder_fd = _walk(root, (COPY_FOLDER,))
    try:
        work = _work_name(job_id)
        work_fd = os.open(work, _DIRECTORY_FLAGS, dir_fd=folder_fd)
        try:
            _finish_file(work_fd, forced_subtitles)
        finally:
            os.close(work_fd)
        try:
            os.rename(work, key, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise
            _remove(folder_fd, work)  # the same copy was published first
    finally:
        os.close(folder_fd)
    published = find_copy(root, key)
    if published is None:
        msg = "the published download copy is missing"
        raise MediaError(msg)
    return published


def _finish_file(work_fd: int, forced_subtitles: Sequence[bool]) -> None:
    try:
        fd = os.open(COPY_FILE, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=work_fd)
    except OSError as exc:
        msg = "FFmpeg wrote no download copy"
        raise MediaError(msg) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
            msg = "the download copy is empty or not a regular file with one name"
            raise MediaError(msg)
        mark_subtitle_tracks(fd, forced_subtitles)
        os.fchmod(fd, _OWNER_ONLY)
        os.fsync(fd)
    finally:
        os.close(fd)


def discard_copy_work(root: Path, job_id: uuid.UUID) -> None:
    """Remove the job's work folder (a copy that failed or is no longer wanted)."""
    try:
        folder_fd = _walk(root, (COPY_FOLDER,))
    except FileNotFoundError:
        return
    except OSError as exc:
        if exc.errno not in (errno.ELOOP, errno.ENOTDIR):
            raise
        return  # not a folder: the sweep removes it, and nothing of ours is below
    try:
        _remove(folder_fd, _work_name(job_id))
    finally:
        os.close(folder_fd)


def remove_stale_copies(
    root: Path, keep: Collection[str], *, grace: float, work_grace: float
) -> int:
    """Remove copies no download needs, and abandoned work folders.

    A copy whose key is not in ``keep`` goes once it is ``grace`` seconds old
    (a download may have been created after ``keep`` was read); a work folder
    once it is ``work_grace`` seconds old, longer than a job runs. Links are
    removed, never followed, also one in place of the ``downloads`` folder;
    other names are left alone. Returns how many names were removed.
    """
    try:
        folder_fd = _walk(root, (COPY_FOLDER,))
    except FileNotFoundError:
        return 0
    except OSError as exc:
        if exc.errno not in (errno.ELOOP, errno.ENOTDIR):
            raise
        root_fd = _walk(root, ())
        try:
            _remove(root_fd, COPY_FOLDER)  # a link or a file: never ours
        finally:
            os.close(root_fd)
        log.warning("media_copy_folder_replaced")
        return 1
    removed = 0
    now = time.time()
    try:
        for name in os.listdir(folder_fd):
            if _KEY.fullmatch(name):
                limit = None if name in keep else grace
            elif name.startswith(_WORK_PREFIX):
                limit = work_grace
            else:
                continue
            try:
                if limit is not None and _age(folder_fd, name, now) >= limit:
                    _remove(folder_fd, name)
                    removed += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                log.warning("media_copy_not_removed", name=name, error=type(exc).__name__)
    finally:
        os.close(folder_fd)
    return removed
