"""Library roots and the folder picker (Security LR-1 to LR-3).

The server's ``media_roots`` setting bounds every library: a root must be an
existing, readable directory inside one of them after resolving symbolic
links. Containment is decided by path components, never by string prefix
(``/srv/media2`` is not inside ``/srv/media``). Roots never contain, nor lie
inside, FRAMEHALL's own directories.

Files below a root are checked again whenever they are opened
(``resolve_inside_roots``): media folders are often network shares where
users create symbolic links.

A path outside the media roots and a path that does not exist give the same
error, so the API does not reveal which directories exist elsewhere.
"""

from __future__ import annotations

import fcntl
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import structlog

from framehall.api.errors import AppError
from framehall.config import Settings
from framehall.library.models import MAX_PATH_LENGTH

log = structlog.get_logger(__name__)

FOLDER_PAGE_MAX: Final = 1000
# Entries read from one directory at most, folders or not (a huge directory
# must not hold a request).
FOLDER_SCAN_MAX: Final = 100_000


class InvalidLibraryRootError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "invalid_library_root",
            "The folder does not exist, is not readable or is outside the server's media "
            "folders (FRAMEHALL_MEDIA_ROOTS).",
        )


def is_within(path: Path, root: Path) -> bool:
    """Whether ``path`` is ``root`` or below it, by path components."""
    return os.path.commonpath([path, root]) == str(root)


def overlaps(first: Path, second: Path) -> bool:
    """Whether one of two resolved paths contains the other (or they are equal)."""
    return is_within(first, second) or is_within(second, first)


def opened_path(descriptor: int) -> Path | None:
    """The real path of an open file or folder, as the kernel resolved it.

    Checks on a path describe the path at check time; this describes what was
    actually opened, so a folder swapped for a link in between is noticed
    (Security LIB-1, LIB-5). ``None`` when the platform cannot tell.
    """
    try:
        target = os.readlink(f"/proc/self/fd/{descriptor}")
    except OSError:
        getpath = getattr(fcntl, "F_GETPATH", None)  # macOS
        if getpath is None:
            return None
        try:
            raw = fcntl.fcntl(descriptor, getpath, bytes(os.pathconf("/", "PC_PATH_MAX")))
        except (OSError, ValueError):
            return None
        target = os.fsdecode(raw.split(b"\0", 1)[0])
    return Path(target) if target.startswith("/") else None


def open_inside_roots(path: Path, roots: list[Path], flags: int) -> int | None:
    """Open ``path`` (following links) and return the descriptor if what was
    opened lies inside one of ``roots``; otherwise close it and return ``None``."""
    try:
        descriptor = os.open(path, flags | os.O_CLOEXEC)
    except OSError:
        return None
    real = opened_path(descriptor)
    if real is None or not any(is_within(real, root) for root in roots):
        os.close(descriptor)
        return None
    return descriptor


def _resolve(path: Path) -> Path | None:
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def protected_dirs(settings: Settings) -> list[Path]:
    """FRAMEHALL's own directories, resolved where they exist."""
    return [_resolve(item) or item.absolute() for item in settings.protected_dirs]


def media_roots(settings: Settings) -> list[Path]:
    """The configured media roots that exist, resolved.

    A root that overlaps FRAMEHALL's own directories is left out, with a
    warning in the log: no library may use it.
    """
    roots: list[Path] = []
    guarded = protected_dirs(settings)
    for configured in settings.media_roots:
        real = _resolve(configured)
        if real is None or not real.is_dir():
            continue
        if any(overlaps(real, item) for item in guarded):
            log.warning("media_root_overlaps_data_dir", media_root=str(configured))
            continue
        if real not in roots:
            roots.append(real)
    return roots


def resolve_inside_roots(path: Path, roots: list[Path]) -> Path | None:
    """The real path of ``path`` if it resolves inside one of ``roots``, else ``None``."""
    real = _resolve(path)
    if real is None or not any(is_within(real, root) for root in roots):
        return None
    return real


def resolve_library_root(raw: str, settings: Settings) -> Path:
    """Check a root an administrator entered; returns its real path.

    Raises ``InvalidLibraryRootError`` for anything that is not an existing,
    readable directory inside the media roots and outside FRAMEHALL's own
    directories.
    """
    if not raw or len(raw) > MAX_PATH_LENGTH or "\x00" in raw or not raw.startswith("/"):
        raise InvalidLibraryRootError
    real = resolve_inside_roots(Path(raw), media_roots(settings))
    if real is None:
        raise InvalidLibraryRootError
    try:
        mode = real.stat().st_mode
    except OSError:
        raise InvalidLibraryRootError from None
    if not stat.S_ISDIR(mode) or not os.access(real, os.R_OK | os.X_OK):
        raise InvalidLibraryRootError
    if any(overlaps(real, item) for item in protected_dirs(settings)):
        raise InvalidLibraryRootError
    return real


@dataclass(frozen=True)
class Folder:
    name: str
    path: str


@dataclass(frozen=True)
class FolderPage:
    path: str | None
    parent: str | None
    folders: list[Folder]
    next_cursor: str | None


def _encodable(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False  # undecodable bytes (surrogate escapes) cannot travel as JSON text
    return True


def list_folders(
    raw: str | None, settings: Settings, *, after: str | None = None, limit: int = FOLDER_PAGE_MAX
) -> FolderPage:
    """Subfolders of ``raw`` (or the media roots themselves), sorted by name.

    Only directories are listed, never files. A symbolic link is listed only
    when it points to a directory inside the media roots. Names starting with
    a dot are hidden. ``after`` is the last name of the previous page.
    """
    roots = media_roots(settings)
    if raw is None:
        folders = [Folder(name=str(root), path=str(root)) for root in sorted(roots)]
        return FolderPage(path=None, parent=None, folders=folders, next_cursor=None)

    directory = resolve_library_root(raw, settings)
    guarded = protected_dirs(settings)
    found: list[Folder] = []
    with os.scandir(directory) as entries:
        for count, entry in enumerate(entries):
            if count >= FOLDER_SCAN_MAX:
                break
            name = entry.name
            if name.startswith(".") or not _encodable(name):
                continue
            try:
                if entry.is_symlink():
                    target = resolve_inside_roots(Path(entry.path), roots)
                    if target is None or not target.is_dir():
                        continue
                elif not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            child = directory / name
            if any(overlaps(child, item) for item in guarded):
                continue
            found.append(Folder(name=name, path=str(child)))
    found.sort(key=lambda folder: (folder.name.casefold(), folder.name))
    if after is not None:
        marker = (after.casefold(), after)
        found = [folder for folder in found if (folder.name.casefold(), folder.name) > marker]
    page = found[:limit]
    next_cursor = page[-1].name if len(found) > limit else None
    parent = None
    if not any(directory == root for root in roots):
        parent = str(directory.parent)
    return FolderPage(path=str(directory), parent=parent, folders=page, next_cursor=next_cursor)
