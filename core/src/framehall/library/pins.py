"""Library roots pinned by identity, for opening files at use time (Security LR-2, M7-3).

The stored root path is the real path the administrator's folder resolved
to when the library was configured. Each process pins it (path, device and
inode) the first time it needs it after starting, and keeps that identity:
a root folder replaced by a link or another folder later is refused by
``open_media_file``. Device numbers of network mounts can change when they
are mounted again, which is why pins are not stored across restarts.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.config import Settings
from framehall.library.models import LibraryRoot
from framehall.library.roots import is_within, media_roots
from framehall.media import MediaError, MediaRoot

log = structlog.get_logger(__name__)

# Pins of this process by stored root path. Two requests that pin the same new
# root at once pin the same folder; the later one wins, which is harmless.
_PINS: dict[str, MediaRoot] = {}


def _pin(path: str, allowed: list[Path]) -> MediaRoot | None:
    real = Path(path)
    if not any(is_within(real, root) for root in allowed):
        return None
    try:
        return MediaRoot.pin(real)
    except (OSError, MediaError):
        return None


async def pinned_roots(db: AsyncSession, settings: Settings) -> list[MediaRoot]:
    """The pinned roots of every library, inside the configured media folders.

    A root is pinned the first time this process asks for it (at start, or
    when a library gained it) and keeps that identity; a root no library uses
    any more is forgotten. A root that is missing or no longer inside the
    media folders is left out (and tried again next time).
    """
    paths = sorted(set(await db.scalars(select(LibraryRoot.path))))
    for gone in set(_PINS) - set(paths):
        _PINS.pop(gone, None)
    missing = [path for path in paths if path not in _PINS]
    if missing:
        allowed = await asyncio.to_thread(media_roots, settings)
        for path in missing:
            pinned = await asyncio.to_thread(_pin, path, allowed)
            if pinned is None:
                log.warning("library_root_unavailable", root=path)
                continue
            _PINS[path] = pinned
    return [_PINS[path] for path in paths if path in _PINS]


def forget_pins() -> None:
    """Drop every pin (tests, and a process that must pin afresh)."""
    _PINS.clear()
