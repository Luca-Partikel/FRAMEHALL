"""Opening library files for serving (Direct Play, downloads, subtitles).

Library folders are not FRAMEHALL's: they are often network shares where
users create, move and link files while the server runs. A path checked once
at scan time says nothing about what it points to later, so a file is opened
like this every time it is served:

1. :func:`~framehall.media.paths.resolve_media_file` resolves every link and
   checks that the result is a regular file inside a library root.
2. The resolved path is opened again one component at a time, starting at the
   root's directory, with links refused for every component. A directory or
   file replaced by a link between the check and the open (to point out of
   the root) makes the open fail instead of following it.
3. The final component is opened read-only without blocking (a FIFO swapped
   in would otherwise hang the server), and the descriptor must be a regular
   file.

Everything after that reads from the descriptor, never from the path again.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field
from email.utils import formatdate
from pathlib import Path

from framehall.media.errors import MediaPathError
from framehall.media.paths import resolve_media_file

__all__ = ["OpenMediaFile", "file_fingerprint", "open_media_file"]

_NOFOLLOW = os.O_NOFOLLOW
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_OPEN_FLAGS = (
    os.O_RDONLY
    | os.O_CLOEXEC
    | os.O_NOFOLLOW
    | os.O_NOCTTY
    # A FIFO put in place of the file would block open() without it. Reads
    # from regular files ignore the flag.
    | os.O_NONBLOCK
)


@dataclass(slots=True)
class OpenMediaFile:
    """A library file opened for reading, with the metadata it was opened with.

    Read with ``os.pread(file.fd, ...)``; close with :meth:`close` or a
    ``with`` block. ``size`` and ``mtime_ns`` are taken from the descriptor
    right after opening, so the validators below describe exactly the file
    that is read.
    """

    fd: int
    path: Path
    size: int
    mtime_ns: int
    _closed: bool = field(default=False, repr=False)

    @property
    def fingerprint(self) -> str:
        """``size:mtime_ns``; stored with the analysis to notice changed files."""
        return file_fingerprint(self.size, self.mtime_ns)

    @property
    def etag(self) -> str:
        """Strong entity tag: changes whenever size or modification time change."""
        return f'"{self.size:x}-{self.mtime_ns:x}"'

    @property
    def last_modified(self) -> str:
        """``Last-Modified`` header value (HTTP date)."""
        return formatdate(self.mtime_ns / 1_000_000_000, usegmt=True)

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            os.close(self.fd)

    def __enter__(self) -> OpenMediaFile:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def file_fingerprint(size: int, mtime_ns: int) -> str:
    """Identity of a file's content as far as the file system tells it."""
    return f"{size}:{mtime_ns}"


def open_media_file(path: str | os.PathLike[str], allowed_roots: Sequence[Path]) -> OpenMediaFile:
    """Open a library file read-only, checking it lies inside a root at open time.

    Raises :class:`~framehall.media.errors.MediaFileNotFoundError` when the
    file does not exist and :class:`~framehall.media.errors.MediaPathError`
    for every other refusal (outside the roots, not a regular file, a link
    swapped in after the check, unreadable). Blocking: call it from a worker
    thread in async code.
    """
    real = resolve_media_file(path, allowed_roots)
    root = _containing_root(real, allowed_roots)
    if root is None:  # a root vanished between the two checks
        msg = f"media path is outside the library roots: {path}"
        raise MediaPathError(msg)
    parts = real.relative_to(root).parts
    try:
        fd = _open_beneath(root, parts)
    except OSError as exc:
        # ELOOP or ENOTDIR: a component became a link after the check.
        msg = f"media file cannot be opened: {path}"
        raise MediaPathError(msg) from exc

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            msg = f"media path is not a regular file: {path}"
            raise MediaPathError(msg)
    except BaseException:
        os.close(fd)
        raise
    return OpenMediaFile(fd=fd, path=real, size=info.st_size, mtime_ns=info.st_mtime_ns)


def _open_beneath(root: Path, parts: tuple[str, ...]) -> int:
    """Open ``root/parts...`` without following a link in any of ``parts``."""
    if not parts:
        raise IsADirectoryError(str(root))
    directory = os.open(root, _DIRECTORY_FLAGS)
    try:
        for part in parts[:-1]:
            child = os.open(part, _DIRECTORY_FLAGS | _NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(parts[-1], _OPEN_FLAGS, dir_fd=directory)
    finally:
        os.close(directory)


def _containing_root(real: Path, allowed_roots: Sequence[Path]) -> Path | None:
    """The deepest resolved root that contains ``real``."""
    roots = [root for root in (_real_root(r) for r in allowed_roots) if root is not None]
    inside = [root for root in roots if real.is_relative_to(root)]
    return max(inside, key=lambda root: len(root.parts), default=None)


def _real_root(root: Path) -> Path | None:
    try:
        return Path(root).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
