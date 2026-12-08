"""Safe access to administrator-configured directories.

Every path a user or a remote server supplies is relative to a configured
root and must stay inside it after symlinks are resolved. FRAMEHALL only
reads from source directories; originals are never modified, moved or
deleted (ARCHITECTURE section 1).
"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import ClassVar, Final, Literal

import structlog

from framehall.sources.errors import SourceError
from framehall.sources.media import kind_for_extension
from framehall.sources.models import ItemKind

log = structlog.get_logger(__name__)

MAX_PATH_LENGTH: Final = 4096
MAX_NAME_BYTES: Final = 255
ROOT_NAME_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_WINDOWS_DRIVE: Final = re.compile(r"^[A-Za-z]:")
_FILENAME_UNSAFE: Final = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_WINDOWS_RESERVED: Final = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{number}" for number in range(1, 10)}
    | {f"lpt{number}" for number in range(1, 10)}
)


class PathRejection(StrEnum):
    INVALID = "invalid_path"
    TOO_LONG = "path_too_long"
    ABSOLUTE = "absolute_path"
    TRAVERSAL = "path_traversal"
    OUTSIDE_ROOT = "outside_root"
    UNKNOWN_ROOT = "unknown_root"
    NOT_FOUND = "not_found"
    NOT_A_DIRECTORY = "not_a_directory"
    NOT_A_FILE = "not_a_file"
    SPECIAL_FILE = "special_file"
    ALREADY_EXISTS = "already_exists"
    PROTECTED = "protected_directory"


class PathRejectedError(SourceError):
    """A path was refused. The message never contains the path."""

    code: ClassVar[str] = "path_rejected"

    def __init__(self, reason: PathRejection) -> None:
        super().__init__(f"The path was refused: {reason.value}.")
        self.reason = reason


def _reject(reason: PathRejection) -> PathRejectedError:
    return PathRejectedError(reason)


def check_relative_path(raw: str) -> PurePosixPath:
    """Parse a user-supplied path relative to a root, without filesystem access.

    Refuses absolute paths (POSIX, Windows drive and UNC forms), ``..``
    components, backslashes, NUL and control characters, over-long paths and
    names. Empty and ``.`` components are dropped; an empty result means the
    root itself.
    """
    if len(raw) > MAX_PATH_LENGTH:
        raise _reject(PathRejection.TOO_LONG)
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in raw):
        raise _reject(PathRejection.INVALID)
    if raw.startswith("/") or _WINDOWS_DRIVE.match(raw):
        raise _reject(PathRejection.ABSOLUTE)
    if "\\" in raw:
        raise _reject(PathRejection.INVALID)
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise _reject(PathRejection.TRAVERSAL)
    if any(len(part.encode("utf-8", "surrogateescape")) > MAX_NAME_BYTES for part in parts):
        raise _reject(PathRejection.TOO_LONG)
    return PurePosixPath(*parts)


@dataclass(frozen=True, slots=True)
class LocalRoot:
    """A configured directory, stored as its resolved real path."""

    name: str
    path: Path

    @classmethod
    def open(cls, name: str, path: Path, *, protected: Iterable[Path] = ()) -> LocalRoot:
        """Open a root. Refuses system directories and any directory that is,
        contains or lies inside one of the ``protected`` directories (the
        server's configuration and data directories)."""
        if not ROOT_NAME_PATTERN.fullmatch(name):
            raise _reject(PathRejection.INVALID)
        if not path.is_absolute():
            raise _reject(PathRejection.INVALID)
        try:
            real = path.resolve(strict=True)
        except FileNotFoundError:
            raise _reject(PathRejection.NOT_FOUND) from None
        except (OSError, RuntimeError):
            raise _reject(PathRejection.INVALID) from None
        if not real.is_dir():
            raise _reject(PathRejection.NOT_A_DIRECTORY)
        if is_protected_root(real, protected):
            raise _reject(PathRejection.PROTECTED)
        return cls(name=name, path=real)

    def contains(self, path: Path) -> bool:
        return path == self.path or path.is_relative_to(self.path)


# Never roots themselves; the trees below the second set are never roots either.
_SYSTEM_DIRECTORIES: Final = frozenset(
    Path(item)
    for item in (
        "/", "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib32", "/lib64", "/media",
        "/mnt", "/opt", "/proc", "/root", "/run", "/sbin", "/srv", "/sys", "/tmp", "/usr",  # noqa: S108
        "/var", "/var/lib", "/var/log",
    )
)  # fmt: skip
_SYSTEM_TREES: Final = tuple(
    Path(item) for item in ("/boot", "/dev", "/etc", "/proc", "/root", "/run", "/sys")
)


def is_protected_root(real: Path, protected: Iterable[Path] = ()) -> bool:
    """Whether a resolved directory must not be a source root."""
    if real in _SYSTEM_DIRECTORIES or any(real.is_relative_to(tree) for tree in _SYSTEM_TREES):
        return True
    for item in protected:
        try:
            guarded = item.resolve()
        except (OSError, RuntimeError):
            guarded = item
        if real == guarded or guarded.is_relative_to(real) or real.is_relative_to(guarded):
            return True
    return False


def resolve_inside(root: LocalRoot, relative: str, *, expect: Literal["file", "directory"]) -> Path:
    """Resolve ``relative`` inside ``root``, following symlinks, and check the result.

    The resolved path must stay inside the root (a symlink pointing outside
    is refused) and be a regular file or a directory as expected; devices,
    FIFOs and sockets are refused.
    """
    candidate = root.path.joinpath(check_relative_path(relative))
    try:
        real = candidate.resolve(strict=True)
        mode = real.stat().st_mode
    except FileNotFoundError:
        raise _reject(PathRejection.NOT_FOUND) from None
    except (OSError, RuntimeError):
        raise _reject(PathRejection.INVALID) from None
    if not root.contains(real):
        raise _reject(PathRejection.OUTSIDE_ROOT)
    if stat.S_ISDIR(mode):
        if expect != "directory":
            raise _reject(PathRejection.NOT_A_FILE)
    elif stat.S_ISREG(mode):
        if expect != "file":
            raise _reject(PathRejection.NOT_A_DIRECTORY)
    else:
        raise _reject(PathRejection.SPECIAL_FILE)
    return real


def move_without_replacing(source: Path, target: Path) -> None:
    """Move the regular file ``source`` to ``target``; never replace a file.

    Uses a hard link without following symbolic links, so an existing
    ``target`` (also a link someone planted) raises ``ALREADY_EXISTS``.
    """
    try:
        os.link(source, target, follow_symlinks=False)
    except FileExistsError:
        raise _reject(PathRejection.ALREADY_EXISTS) from None
    except OSError:
        # Filesystems without hard links (some network shares). The standard
        # library has no rename that refuses to replace, so a file created
        # between this check and the rename would be replaced.
        if os.path.lexists(target):
            raise _reject(PathRejection.ALREADY_EXISTS) from None
        os.rename(source, target)
        return
    os.unlink(source)


def safe_filename(
    raw: str,
    *,
    fallback: str = "download",
    max_bytes: int = MAX_NAME_BYTES,
    has_extension: bool = True,
) -> str:
    """A single file name that is safe on Linux, macOS and Windows shares.

    Drops any directory part (``../../etc/passwd`` becomes ``passwd``),
    replaces reserved and control characters, strips leading dots and
    trailing dots and spaces, avoids Windows device names and keeps the name
    within ``max_bytes`` (255 by default) while preserving the extension.
    With ``has_extension=False`` (directory names, file names without their
    extension) a dot is ordinary text.
    """
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    # Format characters (U+202E, U+200B) make a name display unlike what it is.
    name = "".join(char for char in name if unicodedata.category(char) != "Cf")
    name = _FILENAME_UNSAFE.sub("_", name).strip().lstrip(".").rstrip(". ")
    if not name:
        return fallback
    stem, dot, extension = name.rpartition(".") if has_extension else ("", "", "")
    if not dot:
        stem, extension = name, ""
    # Windows reserves device names with any extension too ("con.txt").
    if stem.split(".", 1)[0].lower() in _WINDOWS_RESERVED:
        stem = f"_{stem}"
    suffix = f".{extension}" if dot else ""
    if len(suffix.encode("utf-8")) > max_bytes // 2:
        suffix = ""
    while len((stem + suffix).encode("utf-8")) > max_bytes and stem:
        stem = stem[:-1]
    if not suffix:
        stem = stem.rstrip(". ")
    return (stem or fallback) + suffix


_OPEN_FLAGS: Final = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOCTTY", 0)
    | getattr(os, "O_NONBLOCK", 0)
)
_PROC_FD: Final = Path("/proc/self/fd")


@dataclass(frozen=True, slots=True)
class OpenedFile:
    """A source file opened read-only after the checks of ``open_inside``.

    Read through ``fd``; ``path`` is where it was found. Close it with
    ``close()`` or use it as a context manager.
    """

    fd: int
    path: Path
    size_bytes: int
    device: int
    inode: int

    def close(self) -> None:
        os.close(self.fd)

    def __enter__(self) -> OpenedFile:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def open_inside(root: LocalRoot, relative: str) -> OpenedFile:
    """Open a regular file inside ``root`` for reading, safe against swaps.

    ``resolve_inside`` checks a path, but on a share that others can write
    to a directory can be replaced by a symbolic link between that check and
    an open (security review note N4). So after opening, the descriptor
    itself is checked: it must be a regular file, the same file (device and
    inode) that was checked, and, where ``/proc`` shows it, still inside the
    root. Media import and the download manager open local files only
    through this function.
    """
    real = resolve_inside(root, relative, expect="file")
    try:
        checked = real.stat(follow_symlinks=False)
        fd = os.open(real, _OPEN_FLAGS)
    except FileNotFoundError:
        raise _reject(PathRejection.NOT_FOUND) from None
    except OSError:
        raise _reject(PathRejection.INVALID) from None
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise _reject(PathRejection.SPECIAL_FILE)
        if (opened.st_dev, opened.st_ino) != (checked.st_dev, checked.st_ino):
            raise _reject(PathRejection.OUTSIDE_ROOT)
        where = _descriptor_path(fd)
        if where is not None and not root.contains(where):
            raise _reject(PathRejection.OUTSIDE_ROOT)
    except BaseException:
        os.close(fd)
        raise
    return OpenedFile(
        fd=fd, path=real, size_bytes=opened.st_size, device=opened.st_dev, inode=opened.st_ino
    )


def _descriptor_path(fd: int) -> Path | None:
    """The path the kernel reports for ``fd``, or ``None`` without ``/proc``."""
    try:
        target = os.readlink(_PROC_FD / str(fd))
    except OSError:
        return None
    return Path(target) if target.startswith("/") else None


@dataclass(frozen=True, slots=True)
class LocalFile:
    relative_path: str
    kind: ItemKind
    size_bytes: int
    modified_at: datetime


@dataclass(frozen=True, slots=True)
class ScanResult:
    files: tuple[LocalFile, ...]
    truncated: bool
    skipped: int


def scan_directory(
    root: LocalRoot,
    relative: str,
    *,
    max_depth: int,
    include_hidden: bool,
    max_entries: int,
) -> ScanResult:
    """List media files below ``relative`` in a stable order (blocking I/O).

    Symlinks are followed only when their target stays inside the root, and
    each directory is visited once, so link loops terminate. Hidden entries
    are skipped unless ``include_hidden`` is set. At most ``max_entries``
    files are returned.
    """
    start = resolve_inside(root, relative, expect="directory")
    start_relative = PurePosixPath(*start.relative_to(root.path).parts)
    files: list[LocalFile] = []
    skipped = 0
    visited: set[tuple[int, int]] = set()
    stack: list[tuple[Path, PurePosixPath, int]] = [(start, start_relative, 0)]
    while stack:
        directory, directory_relative, depth = stack.pop()
        identity = directory.stat()
        if (identity.st_dev, identity.st_ino) in visited:
            continue
        visited.add((identity.st_dev, identity.st_ino))
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            log.warning("source_scan_directory_unreadable", root=root.name)
            skipped += 1
            continue
        subdirectories: list[tuple[Path, PurePosixPath, int]] = []
        for entry in entries:
            if not include_hidden and entry.name.startswith("."):
                continue
            entry_relative = directory_relative / entry.name
            try:
                real = Path(entry.path).resolve(strict=True) if entry.is_symlink() else None
                if real is not None and not root.contains(real):
                    skipped += 1
                    continue
                info = (real or Path(entry.path)).stat()
            except (OSError, RuntimeError):
                skipped += 1
                continue
            if stat.S_ISDIR(info.st_mode):
                if depth < max_depth:
                    subdirectories.append((real or Path(entry.path), entry_relative, depth + 1))
                continue
            if not stat.S_ISREG(info.st_mode):
                skipped += 1
                continue
            kind = kind_for_extension(entry.name)
            if kind is None:
                continue
            if len(files) >= max_entries:
                return ScanResult(files=tuple(files), truncated=True, skipped=skipped)
            files.append(
                LocalFile(
                    relative_path=str(entry_relative),
                    kind=kind,
                    size_bytes=info.st_size,
                    modified_at=datetime.fromtimestamp(info.st_mtime, UTC),
                )
            )
        stack.extend(reversed(subdirectories))
    return ScanResult(files=tuple(files), truncated=False, skipped=skipped)
