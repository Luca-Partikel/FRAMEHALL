"""Validation of media paths against the configured library roots.

Analysis, streaming and transcoding only ever touch files that resolve,
after following every symbolic link, to a regular file inside one of the
allowed roots. A link that points outside the roots is rejected even when the
link itself lives inside a root.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from pathlib import Path

from framehall.media.errors import MediaFileNotFoundError, MediaPathError


def resolve_media_file(path: str | os.PathLike[str], allowed_roots: Sequence[Path]) -> Path:
    """Return the real path of ``path`` if it is a regular file inside a root.

    Raises :class:`MediaFileNotFoundError` when the file does not exist and
    :class:`MediaPathError` for anything else that is not allowed: no roots,
    relative paths, files outside every root, directories, devices, FIFOs and
    sockets.
    """
    if not allowed_roots:
        msg = "no library roots are configured for media access"
        raise MediaPathError(msg)

    candidate = Path(path)
    if not candidate.is_absolute():
        msg = f"media path must be absolute: {candidate}"
        raise MediaPathError(msg)
    if "\x00" in str(candidate):
        msg = "media path contains a NUL character"
        raise MediaPathError(msg)

    try:
        real = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        msg = f"media file does not exist: {candidate}"
        raise MediaFileNotFoundError(msg) from exc
    except (OSError, RuntimeError) as exc:
        # RuntimeError: symlink loop on older Pythons; OSError: ELOOP, EACCES, ...
        msg = f"media path cannot be resolved: {candidate}"
        raise MediaPathError(msg) from exc

    roots = [_resolve_root(root) for root in allowed_roots]
    if not any(real.is_relative_to(root) for root in roots if root is not None):
        msg = f"media path is outside the library roots: {candidate}"
        raise MediaPathError(msg)

    try:
        mode = real.stat().st_mode
    except OSError as exc:
        msg = f"media file cannot be read: {candidate}"
        raise MediaPathError(msg) from exc
    if not stat.S_ISREG(mode):
        msg = f"media path is not a regular file: {candidate}"
        raise MediaPathError(msg)
    return real


def _resolve_root(root: Path) -> Path | None:
    """Real path of a root; roots that do not exist allow nothing."""
    try:
        return Path(root).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
