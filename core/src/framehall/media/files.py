"""Opening library files for serving (Direct Play, downloads, subtitles).

Library folders are not FRAMEHALL's: they are often network shares where
users create, move and link files while the server runs. A path checked once
at scan time says nothing about what it points to later.

The roots themselves are pinned as :class:`MediaRoot`: a real path (no links
in it) and the directory's device and inode. A root folder renamed and
replaced by a link, or by another folder, is then refused instead of moving
the library somewhere else.

A file is opened like this every time it is served:

1. :func:`~framehall.media.paths.resolve_media_file` resolves every link and
   checks that the result is a regular file, and it must lie inside a pinned
   root's stored path (never a path resolved again).
2. The root is opened by walking its stored path from ``/`` with links
   refused for every component, and the directory must still be the pinned
   one (device and inode).
3. The resolved path is opened below it one component at a time, again with
   links refused. A directory or file replaced by a link between the check
   and the open (to point out of the root) makes the open fail instead of
   following it.
4. The final component is opened read-only without blocking (a FIFO swapped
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

__all__ = ["MediaRoot", "OpenMediaFile", "file_fingerprint", "open_media_file", "pin_roots"]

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


@dataclass(frozen=True, slots=True)
class MediaRoot:
    """A library root pinned by its real path and its directory's identity.

    Pin a root with :meth:`pin` when it is configured, from the folder the
    administrator chose resolved once (``Path(chosen).resolve(strict=True)``),
    and store :attr:`path`. When the server starts, pin the stored path again:
    :meth:`pin` refuses a path with a link in it, so a root replaced by a link
    while the server was down is not followed. Device numbers of network and
    removable mounts may change when they are mounted again, which is why the
    identity is taken at start and not kept across restarts.
    """

    path: Path
    device: int
    inode: int

    @classmethod
    def pin(cls, path: str | os.PathLike[str]) -> MediaRoot:
        """Pin the directory at ``path``, an absolute path without links.

        Raises :class:`~framehall.media.errors.MediaPathError` when the path
        is relative, holds ``..``, or a component is a link, missing or not a
        directory.
        """
        root = Path(path)
        _check_real_form(root)
        directory = _walk_from_top(root)
        try:
            info = os.fstat(directory)
        finally:
            os.close(directory)
        return cls(path=root, device=info.st_dev, inode=info.st_ino)

    def open_directory(self) -> int:
        """Open the root directory, checking it is still the pinned one.

        The caller closes the returned descriptor.
        """
        directory = _walk_from_top(self.path)
        try:
            info = os.fstat(directory)
            if (info.st_dev, info.st_ino) != (self.device, self.inode):
                msg = f"library root is no longer the pinned folder: {self.path}"
                raise MediaPathError(msg)
        except BaseException:
            os.close(directory)
            raise
        return directory


def pin_roots(paths: Sequence[Path]) -> list[MediaRoot]:
    """Pin roots now, resolving links in the given paths; missing roots are left out.

    For code paths that also hand the same paths to FFprobe by name (which
    resolves them again anyway). Serving pins roots when they are configured.
    """
    roots = []
    for path in paths:
        try:
            roots.append(MediaRoot.pin(Path(path).resolve(strict=True)))
        except (OSError, RuntimeError, MediaPathError):
            continue
    return roots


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


def open_media_file(path: str | os.PathLike[str], roots: Sequence[MediaRoot]) -> OpenMediaFile:
    """Open a library file read-only, checking it lies inside a root at open time.

    Raises :class:`~framehall.media.errors.MediaFileNotFoundError` when the
    file does not exist and :class:`~framehall.media.errors.MediaPathError`
    for every other refusal (outside the roots, not a regular file, a root
    or a component swapped after the check, unreadable). Callers answering
    a request treat both alike. Blocking: call it from a worker thread in
    async code.
    """
    real = resolve_media_file(path, [root.path for root in roots])
    root = _containing_root(real, roots)
    if root is None:  # resolved through a root that was replaced by a link
        msg = f"media path is outside the library roots: {path}"
        raise MediaPathError(msg)
    parts = real.relative_to(root.path).parts
    if not parts:
        msg = f"media path is not a regular file: {path}"
        raise MediaPathError(msg)
    directory = root.open_directory()
    try:
        fd = _open_beneath(directory, parts)
    except OSError as exc:
        # ELOOP or ENOTDIR: a component became a link after the check.
        msg = f"media file cannot be opened: {path}"
        raise MediaPathError(msg) from exc
    finally:
        os.close(directory)

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            msg = f"media path is not a regular file: {path}"
            raise MediaPathError(msg)
    except BaseException:
        os.close(fd)
        raise
    return OpenMediaFile(fd=fd, path=real, size=info.st_size, mtime_ns=info.st_mtime_ns)


def _open_beneath(directory: int, parts: tuple[str, ...]) -> int:
    """Open ``parts`` below the open ``directory`` without following a link in any of them.

    ``directory`` stays open; the caller closes it.
    """
    current = directory
    try:
        for part in parts[:-1]:
            child = os.open(part, _DIRECTORY_FLAGS | _NOFOLLOW, dir_fd=current)
            if current != directory:
                os.close(current)
            current = child
        return os.open(parts[-1], _OPEN_FLAGS, dir_fd=current)
    finally:
        if current != directory:
            os.close(current)


def _check_real_form(path: Path) -> None:
    if not path.is_absolute() or ".." in path.parts or "\x00" in str(path):
        msg = f"library root must be an absolute path without '..': {path}"
        raise MediaPathError(msg)


def _walk_from_top(path: Path) -> int:
    """Open the directory ``path`` from ``/``, refusing a link in any component."""
    try:
        directory = os.open(path.anchor, _DIRECTORY_FLAGS)
    except OSError as exc:
        msg = f"library root cannot be opened: {path}"
        raise MediaPathError(msg) from exc
    try:
        for part in path.parts[1:]:
            child = os.open(part, _DIRECTORY_FLAGS | _NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
    except OSError as exc:
        os.close(directory)
        # ELOOP or ENOTDIR: a link (or a file) where a folder of the root was.
        msg = f"library root cannot be opened without following links: {path}"
        raise MediaPathError(msg) from exc
    return directory


def _containing_root(real: Path, roots: Sequence[MediaRoot]) -> MediaRoot | None:
    """The deepest pinned root whose stored path contains ``real``."""
    inside = [root for root in roots if real.is_relative_to(root.path)]
    return max(inside, key=lambda root: len(root.path.parts), default=None)
