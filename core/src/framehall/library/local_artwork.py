"""Artwork from image files next to the media files: no provider, no key.

Media managers and other media servers leave images next to the files:
``poster.jpg`` or ``folder.jpg`` and ``fanart.jpg`` in a movie's or show's
folder, ``<file name>-poster.jpg`` next to a movie, ``season01-poster.jpg`` in
a show's folder, ``<file name>-thumb.jpg`` next to an episode, ``cover.jpg``
in an album's folder. A scan copies the ones it finds into the artwork store
(:mod:`framehall.library.artwork`), so Core serves them like provider images
and clients never read the media folders.

Rules:

- An image next to the files wins over a provider's image of the same kind.
  When it goes away, the item falls back to the provider: the scan asks the
  metadata job to fetch the item's images again.
- Folder-wide names (``poster.jpg``, ``fanart.jpg``, ...) count only in a
  folder whose media files all belong to one item (one movie, one show, one
  season, one album). Names that start with a media file's own name count in
  any folder.
- Only JPEG, PNG and WebP (by their first bytes, not the extension), at most
  20 MiB, regular files inside the media folders, read like ``.nfo`` files
  (``read_small_file``: links only inside the media folders, never a FIFO).
- An image whose path, size and modification time did not change is not
  read again.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Final, Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.jobs.service import enqueue
from framehall.library import artwork as store
from framehall.library.jobs import METADATA, MetadataPayload, metadata_idempotency_key
from framehall.library.models import (
    MAX_PATH_LENGTH,
    ArtworkKind,
    ItemArtwork,
    ItemKind,
    MediaItem,
    MediaVersion,
)
from framehall.metadata import season_folder_number
from framehall.metadata.providers import image_type

log = structlog.get_logger(__name__)

LOCAL_SOURCE: Final = "local"
LOCAL_PREFIX: Final = f"{LOCAL_SOURCE}:"
MAX_LOCAL_IMAGE_BYTES: Final = 20 * 1024 * 1024
# In order of preference when one name exists with several extensions.
IMAGE_EXTENSIONS: Final = ("jpg", "jpeg", "png", "webp")
_BATCH_SIZE: Final = 50
_QUERY_CHUNK: Final = 1000

# Folder-wide names, in order of preference.
_FOLDER_NAMES: Final = {
    ArtworkKind.POSTER: ("poster", "folder", "cover"),
    ArtworkKind.BACKDROP: ("fanart", "backdrop", "background"),
    ArtworkKind.LOGO: ("clearlogo", "logo"),
    ArtworkKind.THUMB: ("landscape", "thumb"),
}
# After a media file's own name: "<name>-poster.jpg"; a poster may also
# carry the file's name alone ("<name>.jpg").
_FILE_SUFFIXES: Final = {
    ArtworkKind.POSTER: ("-poster", ""),
    ArtworkKind.BACKDROP: ("-fanart", "-backdrop"),
    ArtworkKind.LOGO: ("-clearlogo", "-logo"),
    ArtworkKind.THUMB: ("-landscape", "-thumb"),
}
_EPISODE_SUFFIXES: Final = ("-thumb", "")
_SEASON_NAMES: Final = ("poster", "folder", "cover")
_ALBUM_NAMES: Final = ("cover", "folder", "front", "album", "poster")
# The names the walk keeps (besides images named like a media file).
_ARTWORK_STEM: Final = re.compile(
    r"(?:poster|folder|cover|front|album|fanart|backdrop|background|clearlogo|logo|"
    r"landscape|thumb|.+-(?:poster|fanart|backdrop|clearlogo|logo|landscape|thumb))"
)
_DISC_FOLDER: Final = re.compile(r"(?:cd|disc|disk)[\s._-]*[0-9]{1,2}", re.IGNORECASE)
_MOVIE_LIKE: Final = frozenset({ItemKind.MOVIE, ItemKind.VIDEO})

type ArtworkKey = tuple[uuid.UUID, ArtworkKind]
type ReadFile = Callable[[Path, Sequence[Path], int], bytes | None]


class FileStat(Protocol):
    @property
    def size(self) -> int: ...

    @property
    def mtime_ns(self) -> int: ...


def image_extension(name: str) -> str | None:
    """The image extension of a file name (lower case), or None."""
    _, dot, extension = name.rpartition(".")
    extension = extension.lower()
    return extension if dot and extension in IMAGE_EXTENSIONS else None


def is_artwork_name(name: str, media_stems: Set[str]) -> bool:
    """Whether the walk should keep an image file: a name this module looks
    for, or the name of a media file in its folder (``media_stems``, lower
    case, without extensions)."""
    if image_extension(name) is None:
        return False
    stem = name.rpartition(".")[0].lower()
    return stem in media_stems or _ARTWORK_STEM.fullmatch(stem) is not None


@dataclass(frozen=True)
class PlacedFile:
    """A media file of a root and the item it belongs to."""

    relative: str
    item_id: uuid.UUID
    kind: ItemKind
    parent_id: uuid.UUID | None = None
    show_id: uuid.UUID | None = None
    season_number: int | None = None


def _folder(relative: str) -> str:
    return PurePosixPath(relative).parent.as_posix()


def _join(parts: Sequence[str]) -> str:
    return PurePosixPath(*parts).as_posix() if parts else "."


class _Images:
    """The images of a root by folder and lower-case name without extension."""

    def __init__(self, images: Iterable[str]) -> None:
        self._by_folder: dict[str, dict[str, list[tuple[int, str]]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for relative in images:
            path = PurePosixPath(relative)
            extension = image_extension(path.name)
            if extension is None:
                continue
            stem = path.name.rpartition(".")[0].lower()
            self._by_folder[path.parent.as_posix()][stem].append(
                (IMAGE_EXTENSIONS.index(extension), relative)
            )

    def __bool__(self) -> bool:
        return bool(self._by_folder)

    def pick(self, folder: str, stems: Iterable[str]) -> str | None:
        names = self._by_folder.get(folder)
        if not names:
            return None
        for stem in stems:
            found = names.get(stem)
            if found:
                return min(found)[1]
        return None


def _show_folders(relative: str) -> tuple[str | None, str]:
    """The season folder (if any) and the show folder of an episode file,
    like the file name parser finds them."""
    parts = PurePosixPath(relative).parent.parts
    for index in range(len(parts) - 1, -1, -1):
        if season_folder_number(parts[index]) is not None:
            return _join(parts[: index + 1]), _join(parts[:index])
    return None, _join(parts)


def _album_folder(relative: str) -> str:
    parts = PurePosixPath(relative).parent.parts
    if parts and _DISC_FOLDER.fullmatch(parts[-1]):
        return _join(parts[:-1])
    return _join(parts)


def _season_stems(number: int | None) -> list[str]:
    if number is None:
        return []
    stems = [f"season{number:02d}-poster", f"season{number}-poster"]
    if number == 0:
        stems.append("season-specials-poster")
    return list(dict.fromkeys(stems))


def find_local_artwork(files: Sequence[PlacedFile], images: Iterable[str]) -> dict[ArtworkKey, str]:
    """Which image (relative path) each item and kind takes from ``images``."""
    found_images = _Images(images)
    if not found_images:
        return {}
    files = sorted(files, key=lambda placed: placed.relative)
    found: dict[ArtworkKey, str] = {}

    def take(key: ArtworkKey, folder: str, stems: Iterable[str]) -> None:
        if key not in found and (relative := found_images.pick(folder, stems)) is not None:
            found[key] = relative

    in_folder: dict[str, set[uuid.UUID]] = defaultdict(set)
    shows: dict[str, set[uuid.UUID]] = defaultdict(set)
    seasons: dict[str, set[uuid.UUID | None]] = defaultdict(set)
    albums: dict[str, set[uuid.UUID | None]] = defaultdict(set)
    for placed in files:
        in_folder[_folder(placed.relative)].add(placed.item_id)
        if placed.kind == ItemKind.EPISODE and placed.show_id is not None:
            season_folder, show_folder = _show_folders(placed.relative)
            shows[show_folder].add(placed.show_id)
            if season_folder is not None:
                seasons[season_folder].add(placed.parent_id)
        elif placed.kind == ItemKind.TRACK:
            albums[_album_folder(placed.relative)].add(placed.parent_id)

    # Names with the file's own name first: they are the most specific.
    for placed in files:
        folder, stem = _folder(placed.relative), PurePosixPath(placed.relative).stem.lower()
        if placed.kind in _MOVIE_LIKE:
            for kind, suffixes in _FILE_SUFFIXES.items():
                take((placed.item_id, kind), folder, [stem + suffix for suffix in suffixes])
        elif placed.kind == ItemKind.EPISODE:
            take(
                (placed.item_id, ArtworkKind.THUMB),
                folder,
                [stem + suffix for suffix in _EPISODE_SUFFIXES],
            )
    for placed in files:
        folder = _folder(placed.relative)
        if placed.kind in _MOVIE_LIKE and in_folder[folder] == {placed.item_id}:
            for kind, names in _FOLDER_NAMES.items():
                take((placed.item_id, kind), folder, names)
        elif placed.kind == ItemKind.EPISODE and placed.show_id is not None:
            season_folder, show_folder = _show_folders(placed.relative)
            if placed.parent_id is not None:
                season_key = (placed.parent_id, ArtworkKind.POSTER)
                if season_folder is not None and seasons[season_folder] == {placed.parent_id}:
                    take(season_key, season_folder, _SEASON_NAMES)
                if shows[show_folder] == {placed.show_id}:
                    take(season_key, show_folder, _season_stems(placed.season_number))
            if shows[show_folder] == {placed.show_id}:
                for kind, names in _FOLDER_NAMES.items():
                    take((placed.show_id, kind), show_folder, names)
        elif placed.kind == ItemKind.TRACK and placed.parent_id is not None:
            album_folder = _album_folder(placed.relative)
            if albums[album_folder] == {placed.parent_id}:
                take((placed.parent_id, ArtworkKind.POSTER), album_folder, _ALBUM_NAMES)
    return found


def local_source_url(root_id: uuid.UUID, relative: str, info: FileStat) -> str:
    """What a local image's row keeps as its source: root, size, time and path,
    so an unchanged file is not read again."""
    return f"{LOCAL_PREFIX}{root_id}:{info.size}:{info.mtime_ns}:{relative}"


def is_local(source_url: str | None) -> bool:
    return source_url is not None and source_url.startswith(LOCAL_PREFIX)


@dataclass
class LocalArtworkResult:
    stored: int = 0
    removed: int = 0
    unreadable: int = 0
    # Items whose images changed, for items.changed events.
    changed: set[uuid.UUID] = field(default_factory=set)


@dataclass(frozen=True)
class _Copied:
    key: ArtworkKey
    source_url: str
    file_name: str
    content_type: str
    size: int


async def _placed_files(
    sessions: async_sessionmaker[AsyncSession], root_id: uuid.UUID
) -> list[PlacedFile]:
    async with sessions() as db:
        rows = await db.execute(
            select(
                MediaVersion.relative_path,
                MediaItem.id,
                MediaItem.kind,
                MediaItem.parent_id,
                MediaItem.show_id,
                MediaItem.season_number,
            )
            .join(MediaItem, MediaItem.id == MediaVersion.item_id)
            .where(MediaVersion.root_id == root_id)
        )
        return [PlacedFile(*row) for row in rows]


async def _rows(
    db: AsyncSession, root_id: uuid.UUID, item_ids: set[uuid.UUID]
) -> dict[ArtworkKey, ItemArtwork]:
    """Rows of the items that have a local image now, and this root's local rows."""
    prefix = f"{LOCAL_PREFIX}{root_id}:"
    rows = {
        (row.item_id, row.kind): row
        for row in await db.scalars(
            select(ItemArtwork).where(ItemArtwork.source_url.startswith(prefix, autoescape=True))
        )
    }
    ids = sorted(item_ids)
    for start in range(0, len(ids), _QUERY_CHUNK):
        chunk = ids[start : start + _QUERY_CHUNK]
        for row in await db.scalars(select(ItemArtwork).where(ItemArtwork.item_id.in_(chunk))):
            rows[(row.item_id, row.kind)] = row
    return rows


def _ours(row: ItemArtwork | None, root_id: uuid.UUID) -> bool:
    return row is not None and row.source_url.startswith(f"{LOCAL_PREFIX}{root_id}:")


async def apply_local_artwork(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    library_id: uuid.UUID,
    root_id: uuid.UUID,
    root: Path,
    images: Mapping[str, FileStat],
    allowed: Sequence[Path],
    read: ReadFile,
) -> LocalArtworkResult:
    """Store the local images of one root's items and drop the ones that went
    away; ``images`` maps the root's image files to their size and time."""
    result = LocalArtworkResult()
    files = await _placed_files(sessions, root_id) if images else []
    found = find_local_artwork(files, images)
    async with sessions() as db:
        rows = await _rows(db, root_id, {item_id for item_id, _ in found})
        wanted: list[tuple[ArtworkKey, str, str]] = []
        for key, relative in sorted(found.items(), key=lambda pair: pair[1]):
            source_url = local_source_url(root_id, relative, images[relative])
            row = rows.get(key)
            if row is not None and row.source_url == source_url:
                continue
            if row is not None and is_local(row.source_url) and not _ours(row, root_id):
                continue  # another root's image came first; that root keeps it
            if len(source_url) > MAX_PATH_LENGTH or images[relative].size > MAX_LOCAL_IMAGE_BYTES:
                result.unreadable += 1
                continue
            wanted.append((key, relative, source_url))
        gone = [key for key, row in rows.items() if _ours(row, root_id) and found.get(key) is None]
    for start in range(0, len(wanted), _BATCH_SIZE):
        copied = await _copy(settings, root, allowed, read, wanted[start : start + _BATCH_SIZE])
        result.unreadable += len(wanted[start : start + _BATCH_SIZE]) - len(copied)
        await _store(sessions, settings, root_id, copied, result)
    if gone:
        await _remove(sessions, settings, library_id, root_id, gone, result)
    return result


async def _copy(
    settings: Settings,
    root: Path,
    allowed: Sequence[Path],
    read: ReadFile,
    wanted: Sequence[tuple[ArtworkKey, str, str]],
) -> list[_Copied]:
    copied: list[_Copied] = []
    for key, relative, source_url in wanted:
        data = await asyncio.to_thread(read, root / relative, allowed, MAX_LOCAL_IMAGE_BYTES)
        content_type = image_type(data) if data else None
        if data is None or content_type is None:
            log.info("local_artwork_not_used", path=relative)
            continue
        name = await asyncio.to_thread(store.write_artwork, settings, data, content_type)
        copied.append(_Copied(key, source_url, name, content_type, len(data)))
    return copied


async def _store(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    root_id: uuid.UUID,
    copied: Sequence[_Copied],
    result: LocalArtworkResult,
) -> None:
    replaced: list[str] = []
    unused: list[str] = []
    committed = False
    try:
        async with sessions() as db:
            for image in copied:
                item_id, kind = image.key
                if await db.get(MediaItem, item_id) is None:
                    unused.append(image.file_name)  # removed meanwhile
                    continue
                row = await db.get(ItemArtwork, image.key, with_for_update=True)
                if row is None:
                    db.add(
                        ItemArtwork(
                            item_id=item_id,
                            kind=kind,
                            version=1,
                            source=LOCAL_SOURCE,
                            source_url=image.source_url,
                            file_name=image.file_name,
                            content_type=image.content_type,
                            size_bytes=image.size,
                        )
                    )
                elif is_local(row.source_url) and not _ours(row, root_id):
                    unused.append(image.file_name)
                    continue
                else:
                    replaced.append(row.file_name)
                    row.version += 1
                    row.source = LOCAL_SOURCE
                    row.source_url = image.source_url
                    row.file_name = image.file_name
                    row.content_type = image.content_type
                    row.size_bytes = image.size
                result.stored += 1
                result.changed.add(item_id)
            await db.commit()
            committed = True
    except BaseException:
        if not committed:
            # Nothing refers to the new files: take them back.
            await asyncio.to_thread(
                store.remove_artwork, settings, [image.file_name for image in copied]
            )
        raise
    await asyncio.to_thread(store.remove_artwork, settings, [*replaced, *unused])


async def _remove(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    library_id: uuid.UUID,
    root_id: uuid.UUID,
    gone: Sequence[ArtworkKey],
    result: LocalArtworkResult,
) -> None:
    """Drop local images that went away; matched items get their provider's back."""
    removed: list[str] = []
    refresh: set[uuid.UUID] = set()
    async with sessions() as db:
        for key in gone:
            row = await db.get(ItemArtwork, key, with_for_update=True)
            if row is None or not _ours(row, root_id):
                continue
            removed.append(row.file_name)
            await db.delete(row)
            result.removed += 1
            result.changed.add(key[0])
            item = await db.get(MediaItem, key[0])
            if item is not None:
                top = item if item.show_id is None else await db.get(MediaItem, item.show_id)
                if top is not None and top.metadata_provider is not None:
                    refresh.add(top.id)
        if settings.metadata_providers:
            for item_id in sorted(refresh):
                payload = MetadataPayload(library_id=library_id, item_id=item_id, refresh=True)
                await enqueue(
                    db, METADATA, payload, idempotency_key=metadata_idempotency_key(payload)
                )
        await db.commit()
    await asyncio.to_thread(store.remove_artwork, settings, removed)
