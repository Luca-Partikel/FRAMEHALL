"""Stored artwork: item images and photos of people from metadata providers.

Images are downloaded by the metadata job (``framehall.library.matching``)
and served by Core, so clients never contact a provider (that would hand
every viewer's address to it). Each file has a random name under
``<data>/metadata/artwork/<first two characters>/``; a changed image is a new
file with a higher version in its URL, so clients may cache an URL for good.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import uuid
from pathlib import Path
from typing import Final, Literal

import structlog

from framehall.config import Settings
from framehall.library.models import ARTWORK_FILE_PATTERN, ArtworkKind
from framehall.media import OpenMediaFile
from framehall.metadata import ImageKind

log = structlog.get_logger(__name__)

EXTENSIONS: Final = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
# Folders of the store: item images and photos of people (metadata job, scans)
# under <data>/metadata, profile pictures (Core, framehall.profiles.avatars) under
# <data>/profiles, which only Core mounts (Security AV-3).
type StoreFolder = Literal["artwork", "avatars"]
_ROOTS: Final[dict[StoreFolder, str]] = {"artwork": "metadata", "avatars": "profiles"}
_FILE_NAME: Final = re.compile(ARTWORK_FILE_PATTERN)
# TMDB serves every image size from the same path; "original" can be 4K.
_TMDB_ORIGINAL: Final = "https://image.tmdb.org/t/p/original/"
_TMDB_SIZES: Final = {
    ImageKind.POSTER: "w780",
    ImageKind.BACKDROP: "w1280",
    ImageKind.LOGO: "w500",
    ImageKind.THUMB: "w780",
    ImageKind.PROFILE: "w185",
}
_TMDB_SIZED: Final = re.compile(r"^https://image\.tmdb\.org/t/p/w[0-9]{2,4}/")


def artwork_dir(settings: Settings, folder: StoreFolder = "artwork") -> Path:
    return settings.data_dir / _ROOTS[folder] / folder


def artwork_path(settings: Settings, file_name: str, folder: StoreFolder = "artwork") -> Path:
    """Where a stored image lives; refuses names the store never makes."""
    if not _FILE_NAME.fullmatch(file_name):
        msg = "not a stored artwork file name"
        raise ValueError(msg)
    return artwork_dir(settings, folder) / file_name[:2] / file_name


_DIRECTORY_FLAGS: Final = os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS: Final = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NOCTTY | os.O_NONBLOCK


def open_artwork(
    settings: Settings, file_name: str, folder: StoreFolder = "artwork"
) -> OpenMediaFile | None:
    """Open a stored image for serving, following no link below the data folder
    (Security MA-2): the worker that writes the store talks to the internet,
    while Core can read its configuration. ``None`` if it is not a regular file
    with one name there (blocking)."""
    path = artwork_path(settings, file_name, folder)
    try:
        # <data>/metadata and <data>/profiles are mount points; below them,
        # nothing may be a link.
        directory = os.open(
            settings.data_dir / _ROOTS[folder], os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY
        )
    except OSError:
        return None
    try:
        for part in (folder, file_name[:2]):
            inner = os.open(part, _DIRECTORY_FLAGS, dir_fd=directory)
            os.close(directory)
            directory = inner
        fd = os.open(file_name, _FILE_FLAGS, dir_fd=directory)
    except OSError:
        return None
    finally:
        os.close(directory)
    try:
        info = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None
    # The store writes every file once under a new name: a second name is a
    # hard link someone made to a file elsewhere (Security MA-5).
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(fd)
        return None
    return OpenMediaFile(fd=fd, path=path, size=info.st_size, mtime_ns=info.st_mtime_ns)


def write_artwork(
    settings: Settings, data: bytes, content_type: str, folder: StoreFolder = "artwork"
) -> str:
    """Store an image under a new random name and return the name (blocking)."""
    extension = EXTENSIONS[content_type]
    name = f"{secrets.token_hex(16)}.{extension}"
    path = artwork_path(settings, name, folder)
    path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
    partial = path.with_name(f".{name}.partial")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(partial, path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return name


def remove_artwork(
    settings: Settings, file_names: list[str], folder: StoreFolder = "artwork"
) -> None:
    """Delete stored images that nothing refers to any more (blocking, best effort)."""
    for name in file_names:
        try:
            artwork_path(settings, name, folder).unlink(missing_ok=True)
        except (OSError, ValueError):
            log.warning("artwork_not_removed", file_name=name)


def sweep_artwork(settings: Settings, in_use: set[str], *, older_than: float) -> int:
    """Delete stored images no row refers to, last changed before ``older_than``
    (a Unix time, so files of a job still running stay); returns how many (blocking)."""
    removed = 0
    root = artwork_dir(settings)
    if not root.is_dir():
        return 0
    for folder in root.iterdir():
        if folder.is_symlink() or not folder.is_dir():
            continue
        for path in folder.iterdir():
            name = path.name
            stale_partial = name.startswith(".") and name.endswith(".partial")
            if not stale_partial and (not _FILE_NAME.fullmatch(name) or name in in_use):
                continue
            try:
                if path.lstat().st_mtime >= older_than:
                    continue
                path.unlink()
            except OSError:
                log.warning("artwork_not_removed", file_name=name)
                continue
            removed += 1
    return removed


def sized_url(url: str, kind: ImageKind) -> str:
    """A provider image URL in the size FRAMEHALL keeps (TMDB only; others as given)."""
    if url.startswith(_TMDB_ORIGINAL):
        return f"https://image.tmdb.org/t/p/{_TMDB_SIZES[kind]}/{url[len(_TMDB_ORIGINAL) :]}"
    if _TMDB_SIZED.match(url):
        path = url.split("/", 6)[6]
        return f"https://image.tmdb.org/t/p/{_TMDB_SIZES[kind]}/{path}"
    return url


def item_artwork_url(item_id: uuid.UUID, kind: ArtworkKind, version: int) -> str:
    return f"/api/v1/items/{item_id}/artwork/{kind.value}?v={version}"


def person_image_url(person_id: uuid.UUID, version: int) -> str:
    return f"/api/v1/people/{person_id}/image?v={version}"
