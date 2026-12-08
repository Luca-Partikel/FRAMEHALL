"""The library scan job (WP-B10).

A scan walks every root of a library, analyses new and changed files with
the Media Engine (``framehall.media.analyze_file``, the only way FRAMEHALL
runs FFprobe on library files), reads what file names and ``.nfo`` files say
(``framehall.metadata``) and keeps items and versions in step with the
files. It never writes to the media folders.

Safety rules (Security review of B9/B10, LR-2 and section 3):

- Symbolic links are followed only when they resolve inside the server's
  media folders; a directory reached twice (a link loop) is walked once.
- FIFOs, sockets and devices are skipped by ``lstat`` before anything opens
  them. Files are opened only after resolving and checking them again.
- Depth (32), path length (4,096 bytes), entries per directory and the time
  per walk are limited; analysis has the Media Engine's per-file timeout.
- A root that is missing, unreadable, outside the media folders, or empty
  while FRAMEHALL knows files in it (an unmounted share) is skipped: its
  items stay until the root is back. The scan records the problem on the
  root (``library_roots.problem``). An empty root's items go only when an
  administrator marked it for this scan job (``remove_if_empty_job_id``) and
  it is still empty; every scan of the root clears the mark.
- File names that are not valid UTF-8 cannot be stored as text and are
  skipped (counted in the job result).

The scan is idempotent: running it again after a crash or a retry finds the
same files and makes the same changes.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import stat
import time
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final

import structlog
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import ITEMS_CHANGED
from framehall.jobs.service import enqueue
from framehall.jobs.types import JobContext, JobError
from framehall.library.jobs import (
    METADATA,
    SCAN,
    MetadataPayload,
    ScanPayload,
    ScanResult,
    metadata_idempotency_key,
)
from framehall.library.keyframes import schedule_keyframes
from framehall.library.local_artwork import apply_local_artwork, image_extension, is_artwork_name
from framehall.library.models import (
    MAX_PATH_LENGTH,
    TITLE_MAX_LENGTH,
    AnalysisState,
    ItemKind,
    Library,
    LibraryKind,
    LibraryRoot,
    MediaItem,
    MediaVersion,
    MetadataState,
    RootProblemKind,
    ScanState,
)
from framehall.library.roots import media_roots, open_inside_roots, resolve_inside_roots
from framehall.library.service import announce, remove_orphan_items
from framehall.media import MediaAnalysis, MediaError, analyze_file
from framehall.metadata import (
    AUDIO_EXTENSIONS,
    MAX_NFO_BYTES,
    SUBTITLE_FORMATS,
    VIDEO_EXTENSIONS,
    NfoData,
    ParsedMedia,
    parse_media_path,
    parse_sidecar_subtitle,
    read_nfo,
)

log = structlog.get_logger(__name__)

MAX_DEPTH: Final = 32
MAX_ENTRIES_PER_DIRECTORY: Final = 100_000
WALK_TIME_LIMIT: Final = 3 * 60 * 60.0
# Files analysed at the same time, and files written per transaction.
ANALYSIS_CONCURRENCY: Final = 4
BATCH_SIZE: Final = 50
EVENT_ITEM_LIMIT: Final = 100
# Extra walks of one scan job for scans asked for while it ran; more requests
# after that start a new job.
MAX_EXTRA_PASSES: Final = 10
_SIDECAR_EXTENSIONS: Final = frozenset(SUBTITLE_FORMATS) | {"nfo"}
_FOLDER_FLAGS: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NONBLOCK


@dataclass(frozen=True)
class FileInfo:
    size: int
    mtime_ns: int

    @property
    def fingerprint(self) -> str:
        return f"{self.size}:{self.mtime_ns}"


@dataclass
class Walk:
    """What one root holds: media files, per folder sidecar file names, and
    the images that may be artwork (``framehall.library.local_artwork``)."""

    files: dict[str, FileInfo] = field(default_factory=dict)
    sidecars: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    images: dict[str, FileInfo] = field(default_factory=dict)
    skipped: int = 0


class ScanTimeLimitError(JobError):
    code = "scan_time_limit"


def _extension(name: str) -> str:
    _, dot, extension = name.rpartition(".")
    return extension.lower() if dot else ""


def _media_extensions(kind: LibraryKind) -> frozenset[str]:
    return frozenset(AUDIO_EXTENSIONS) if kind == LibraryKind.MUSIC else frozenset(VIDEO_EXTENSIONS)


def _storable(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def walk_root(
    root: Path, allowed: Sequence[Path], kind: LibraryKind, *, time_limit: float = WALK_TIME_LIMIT
) -> Walk:
    """Find media and sidecar files below ``root`` (blocking; run in a thread)."""
    deadline = time.monotonic() + time_limit
    extensions = _media_extensions(kind)
    walk = Walk()
    roots = list(allowed)
    visited: set[tuple[int, int]] = set()
    stack: list[tuple[Path, PurePosixPath, int]] = [(root, PurePosixPath(), 0)]
    while stack:
        if time.monotonic() > deadline:
            raise ScanTimeLimitError("The folders took too long to list.")
        directory, relative_dir, depth = stack.pop()
        # Each folder is checked where it is listed, not where it was found: a
        # folder swapped for a link to somewhere else in between is skipped
        # (Security LIB-1).
        descriptor = open_inside_roots(directory, roots, _FOLDER_FLAGS)
        if descriptor is None:
            walk.skipped += 1
            continue
        try:
            _list_folder(
                walk, stack, visited, descriptor, directory, relative_dir, depth, roots, extensions
            )
        finally:
            os.close(descriptor)
    return walk


def _list_folder(
    walk: Walk,
    stack: list[tuple[Path, PurePosixPath, int]],
    visited: set[tuple[int, int]],
    descriptor: int,
    directory: Path,
    relative_dir: PurePosixPath,
    depth: int,
    allowed: list[Path],
    extensions: frozenset[str],
) -> None:
    try:
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) in visited:
            return
        visited.add((info.st_dev, info.st_ino))
        # Entries of a listing by descriptor are looked at through that same descriptor.
        with os.scandir(descriptor) as iterator:
            entries = list(itertools.islice(iterator, MAX_ENTRIES_PER_DIRECTORY))
    except OSError:
        walk.skipped += 1
        return
    media_stems: set[str] = set()
    images: list[tuple[str, FileInfo]] = []
    for entry in entries:
        name = entry.name
        if name.startswith("."):
            continue
        if not _storable(name):
            walk.skipped += 1
            continue
        relative = relative_dir / name
        if len(os.fsencode(directory / name)) > MAX_PATH_LENGTH:
            walk.skipped += 1
            continue
        try:
            mode = entry.stat(follow_symlinks=False)
            if stat.S_ISLNK(mode.st_mode):
                target = resolve_inside_roots(directory / name, allowed)
                if target is None:
                    walk.skipped += 1
                    continue
                mode = target.stat()
        except OSError:
            walk.skipped += 1
            continue
        if stat.S_ISDIR(mode.st_mode):
            if depth + 1 <= MAX_DEPTH:
                stack.append((directory / name, relative, depth + 1))
            else:
                walk.skipped += 1
            continue
        if not stat.S_ISREG(mode.st_mode):
            continue  # FIFOs, sockets and devices are never opened
        extension = _extension(name)
        if extension in extensions:
            walk.files[relative.as_posix()] = FileInfo(mode.st_size, mode.st_mtime_ns)
            media_stems.add(name.rpartition(".")[0].lower())
        elif extension in _SIDECAR_EXTENSIONS:
            walk.sidecars[relative_dir.as_posix()].append(name)
        elif image_extension(name) is not None:
            images.append((name, FileInfo(mode.st_size, mode.st_mtime_ns)))
    for image_name, image_info in images:
        if is_artwork_name(image_name, media_stems):
            walk.images[(relative_dir / image_name).as_posix()] = image_info


def read_small_file(path: Path, allowed: Sequence[Path], limit: int) -> bytes | None:
    """Read at most ``limit`` bytes of a regular file inside the media folders.

    Checks where the opened file really is and reads through that descriptor
    (Security LIB-5); ``None`` for anything else or anything larger. Never
    blocks on a FIFO.
    """
    if resolve_inside_roots(path, list(allowed)) is None:
        return None  # cheap early answer; the check that counts is on the descriptor
    descriptor = open_inside_roots(path, list(allowed), os.O_RDONLY | os.O_NONBLOCK)
    if descriptor is None:
        return None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            data = handle.read(limit + 1)
    except OSError:
        return None
    finally:
        os.close(descriptor)
    return data if len(data) <= limit else None


def normalise(text: str) -> str:
    """Comparable form of a title: NFC, case-folded, single spaces."""
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


_ARTICLES: Final = ("the ", "a ", "an ", "der ", "die ", "das ", "le ", "la ", "les ", "el ")


def sort_title(title: str) -> str:
    """Sort key: lower case without a leading article ("The Matrix" -> "matrix")."""
    key = normalise(title)
    for article in _ARTICLES:
        if key.startswith(article) and len(key) > len(article):
            return key[len(article) :][:TITLE_MAX_LENGTH]
    return key[:TITLE_MAX_LENGTH]


def _year(value: int | None) -> int | None:
    return value if value is not None and 1800 <= value <= 2200 else None


def _raised(current: int | None, found: int | None) -> int | None:
    """An ``.nfo`` may set a missing rating or raise one, never lower it (MN-5)."""
    if found is None or (current is not None and found <= current):
        return current
    return found


def inherited_rating(parent: int | None, own: int | None) -> int | None:
    """The rating of an episode: its show's, or its own ``.nfo``'s when higher.

    ``None`` (unrated) counts as no rating here, as with ``_raised``: a rated
    episode of an unrated show has its own rating (Security LIB-2).
    """
    if own is None:
        return parent
    if parent is None:
        return own
    return max(parent, own)


def _title(value: str | None, fallback: str) -> str:
    text = " ".join((value or "").split()) or fallback
    return text[:TITLE_MAX_LENGTH]


@dataclass
class _Changes:
    """Items touched in one batch, for ``items.changed`` events.

    Added and updated items are looked up when the events are made, so each
    event carries the rating the item has when the batch commits; removed
    items keep the rating they had.
    """

    added: set[uuid.UUID] = field(default_factory=set)
    updated: set[uuid.UUID] = field(default_factory=set)
    removed: dict[uuid.UUID, int | None] = field(default_factory=dict)

    async def publish(self, db: AsyncSession, library_id: uuid.UUID) -> None:
        touched = self.added | self.updated
        ratings: dict[uuid.UUID, int | None] = {}
        if touched:
            rows = await db.execute(
                select(MediaItem.id, MediaItem.age_rating).where(MediaItem.id.in_(touched))
            )
            ratings = {item_id: rating for item_id, rating in rows}
        for change, items in (
            ("added", {item_id: ratings[item_id] for item_id in self.added if item_id in ratings}),
            (
                "updated",
                {
                    item_id: ratings[item_id]
                    for item_id in self.updated - self.added
                    if item_id in ratings
                },
            ),
            ("removed", self.removed),
        ):
            by_rating: dict[int | None, list[uuid.UUID]] = defaultdict(list)
            for item_id, rating in sorted(items.items(), key=lambda pair: pair[0]):
                by_rating[rating].append(item_id)
            for rating, ids in by_rating.items():
                for first in range(0, len(ids), EVENT_ITEM_LIMIT):
                    publish_after_commit(
                        db,
                        Event(
                            ITEMS_CHANGED,
                            {
                                "library_id": library_id,
                                "item_ids": ids[first : first + EVENT_ITEM_LIMIT],
                                "change": change,
                            },
                            Audience.for_content(rating),
                        ),
                    )
        self.added.clear()
        self.updated.clear()
        self.removed.clear()


class _Upserter:
    """Finds or creates the items of parsed files within one library."""

    def __init__(self, db: AsyncSession, library: Library, changes: _Changes) -> None:
        self.db = db
        self.library = library
        self.changes = changes
        self._cache: dict[str, MediaItem] = {}

    async def item(
        self,
        key: str,
        kind: ItemKind,
        title: str,
        *,
        parent: MediaItem | None = None,
        show: MediaItem | None = None,
        **values: Any,
    ) -> MediaItem:
        item = self._cache.get(key)
        if item is None:
            item = await self.db.scalar(
                select(MediaItem).where(
                    MediaItem.library_id == self.library.id, MediaItem.match_key == key
                )
            )
        if item is None:
            item = MediaItem(
                library_id=self.library.id,
                kind=kind,
                match_key=key,
                title=title,
                sort_title=sort_title(title),
                parent_id=parent.id if parent else None,
                show_id=show.id if show else None,
                age_rating=show.age_rating if show else (parent.age_rating if parent else None),
                **values,
            )
            self.db.add(item)
            await self.db.flush()
            self.changes.added.add(item.id)
        self._cache[key] = item
        return item

    def apply_nfo(self, item: MediaItem, nfo: NfoData | None) -> None:
        """Fill the item from an ``.nfo`` file unless an administrator edited it.

        Anyone who can write into a library can write an ``.nfo``, and age
        ratings decide what a child profile may play. So an ``.nfo`` may set a
        missing age rating or raise one, never lower it. Its ``lockdata``
        keeps a metadata provider from changing the text, never the age
        rating; only an administrator's edit locks an item for scans.
        """
        if nfo is None or item.metadata_state == MetadataState.MANUAL:
            return
        before = (item.title, item.year, item.age_rating, item.own_age_rating, item.overview)
        # With <lockdata>, the file's text wins over a metadata provider's;
        # without, an item the provider filled keeps its text (framehall.library.matching).
        item.metadata_locked = nfo.locked
        if nfo.locked or item.metadata_refreshed_at is None:
            self._apply_nfo_text(item, nfo)
        if item.kind == ItemKind.EPISODE:
            # An episode's rating follows its show; its own only ever raises it.
            item.own_age_rating = _raised(item.own_age_rating, nfo.age_rating)
        else:
            item.age_rating = _raised(item.age_rating, nfo.age_rating)
        if nfo.external_ids:
            item.external_ids = {**item.external_ids, **nfo.external_ids}
        if before != (item.title, item.year, item.age_rating, item.own_age_rating, item.overview):
            self.changes.updated.add(item.id)

    @staticmethod
    def _apply_nfo_text(item: MediaItem, nfo: NfoData) -> None:
        if nfo.title:
            item.title = _title(nfo.title, item.title)
            item.sort_title = sort_title(nfo.sort_title or item.title)
        if nfo.original_title:
            item.original_title = _title(nfo.original_title, item.title)
        if _year(nfo.year) is not None:
            item.year = nfo.year
        if nfo.release_date:
            item.release_date = nfo.release_date
        if nfo.overview:
            item.overview = nfo.overview
        if nfo.genres:
            item.genres = [genre[:100] for genre in nfo.genres][:50]
        if nfo.studios:
            item.studios = [studio[:200] for studio in nfo.studios][:50]

    async def for_file(self, parsed: ParsedMedia, relative: str, nfos: _NfoReader) -> MediaItem:
        """The playable item a file belongs to, creating its show, season,
        artist or album on the way."""
        stem = PurePosixPath(relative).stem
        if parsed.kind == "movie":
            title = _title(parsed.title, stem)
            key = f"movie:{normalise(title)}:{parsed.year or ''}"
            item = await self.item(key, ItemKind.MOVIE, title, year=_year(parsed.year))
            self._merge_ids(item, parsed.external_ids)
            self.apply_nfo(item, await nfos.movie(relative))
            return item
        if parsed.kind == "episode":
            show_title = _title(parsed.show_title, "Unknown show")
            show = await self.item(
                f"show:{normalise(show_title)}:{parsed.show_year or ''}",
                ItemKind.SHOW,
                show_title,
                year=_year(parsed.show_year),
            )
            self.apply_nfo(show, await nfos.show(relative))
            season_number = parsed.season_number
            if season_number is None:
                season_number = parsed.air_date.year if parsed.air_date else 1
            season = await self.item(
                f"season:{show.id}:{season_number}",
                ItemKind.SEASON,
                "Specials" if season_number == 0 else f"Season {season_number}",
                parent=show,
                show=show,
                season_number=season_number,
            )
            numbers = parsed.episode_numbers
            if numbers:
                key = f"episode:{show.id}:{season_number}:{numbers[0]}"
            elif parsed.air_date:
                key = f"episode:{show.id}:date:{parsed.air_date.isoformat()}"
            else:
                key = f"episode:{show.id}:file:{normalise(stem)}"
            episode = await self.item(
                key,
                ItemKind.EPISODE,
                _title(parsed.title, stem),
                parent=season,
                show=show,
                season_number=season_number,
                episode_number=numbers[0] if numbers else None,
                episode_number_end=numbers[-1] if len(numbers) > 1 else None,
                release_date=parsed.air_date,
            )
            self.apply_nfo(episode, await nfos.episode(relative))
            rating = inherited_rating(show.age_rating, episode.own_age_rating)
            if episode.age_rating != rating:
                episode.age_rating = rating
                self.changes.updated.add(episode.id)
            return episode
        if parsed.kind == "track":
            artist_name = _title(parsed.artist, "Unknown artist")
            artist = await self.item(
                f"artist:{normalise(artist_name)}", ItemKind.ARTIST, artist_name
            )
            album_title = _title(parsed.album, "Unknown album")
            album = await self.item(
                f"album:{artist.id}:{normalise(album_title)}:{parsed.album_year or ''}",
                ItemKind.ALBUM,
                album_title,
                parent=artist,
                year=_year(parsed.album_year),
            )
            title = _title(parsed.title, stem)
            return await self.item(
                f"track:{album.id}:{parsed.disc_number or ''}:{parsed.track_number or ''}:"
                f"{normalise(title)}",
                ItemKind.TRACK,
                title,
                parent=album,
                disc_number=parsed.disc_number,
                track_number=parsed.track_number,
            )
        title = _title(parsed.title, stem)
        item = await self.item(
            f"video:{normalise(relative)}",
            ItemKind.VIDEO,
            title,
            year=_year(parsed.year),
            release_date=parsed.air_date,
        )
        return item

    def _merge_ids(self, item: MediaItem, ids: dict[str, str]) -> None:
        if ids and item.metadata_state != MetadataState.MANUAL:
            merged = {**ids, **item.external_ids}
            if merged != item.external_ids:
                item.external_ids = merged


class _NfoReader:
    """Reads the ``.nfo`` files next to library files, once each."""

    def __init__(self, root: Path, walk: Walk, allowed: Sequence[Path]) -> None:
        self.root = root
        self.walk = walk
        self.allowed = allowed
        self._cache: dict[str, NfoData | None] = {}

    async def _read(self, relative_dir: str, name: str) -> NfoData | None:
        if name not in self.walk.sidecars.get(relative_dir, ()):
            return None
        key = f"{relative_dir}/{name}"
        if key not in self._cache:
            path = self.root / relative_dir / name
            data = await asyncio.to_thread(read_small_file, path, self.allowed, MAX_NFO_BYTES)
            nfo: NfoData | None = None
            if data is not None:
                try:
                    nfo = read_nfo(data)
                except ValueError:
                    nfo = None
            self._cache[key] = nfo
        return self._cache[key]

    @staticmethod
    def _split(relative: str) -> tuple[str, str]:
        path = PurePosixPath(relative)
        parent = path.parent.as_posix()
        return ("." if parent == "." else parent), path.stem

    async def movie(self, relative: str) -> NfoData | None:
        directory, stem = self._split(relative)
        return await self._read(directory, f"{stem}.nfo") or await self._read(
            directory, "movie.nfo"
        )

    async def episode(self, relative: str) -> NfoData | None:
        directory, stem = self._split(relative)
        return await self._read(directory, f"{stem}.nfo")

    async def show(self, relative: str) -> NfoData | None:
        directory = PurePosixPath(relative).parent
        for candidate in (directory, directory.parent):
            key = candidate.as_posix()
            found = await self._read("." if key == "." else key, "tvshow.nfo")
            if found is not None:
                return found
            if key == ".":
                break
        return None


def _sidecars(walk: Walk, relative: str) -> list[dict[str, Any]]:
    path = PurePosixPath(relative)
    directory = path.parent.as_posix()
    found = []
    for name in sorted(walk.sidecars.get("." if directory == "." else directory, ())):
        if _extension(name) == "nfo":
            continue
        subtitle = parse_sidecar_subtitle(name, path.stem)
        if subtitle is None:
            continue
        found.append(
            {
                "path": (path.parent / name).as_posix(),
                "language": subtitle.language,
                "forced": subtitle.forced,
                "sdh": subtitle.sdh,
                "default": subtitle.default,
                "format": subtitle.format,
                "label": subtitle.label,
            }
        )
    return found


def _apply_analysis(version: MediaVersion, analysis: MediaAnalysis) -> None:
    version.analysis = analysis.model_dump(mode="json")
    version.analysis_state = AnalysisState.ANALYZED
    version.analysis_error = None
    version.analyzed_at = datetime.now(UTC)
    version.container = analysis.container[:100]
    version.duration_seconds = analysis.duration_seconds
    version.bitrate = analysis.bitrate
    video = analysis.video_streams[0] if analysis.video_streams else None
    version.width = video.width if video else None
    version.height = video.height if video else None
    version.video_codec = video.codec[:32] if video else None
    version.hdr = video.hdr_format.value[:32] if video else None


async def _analyse(path: Path, allowed: Sequence[Path]) -> MediaAnalysis | str:
    try:
        return await analyze_file(path, allowed_roots=list(allowed))
    except MediaError as exc:
        return exc.code


@SCAN.handler
async def run_scan(payload: ScanPayload, context: JobContext) -> ScanResult:
    sessions = context.sessions
    async with sessions() as db:
        library = await db.get(Library, payload.library_id, with_for_update=True)
        if library is None:
            return ScanResult()  # deleted while waiting
        library.scan_state = ScanState.RUNNING
        library.scan_job_id = context.job_id
        library.scan_started_at = func.now()
        library.scan_error = None
        library.scan_again = False
        announce(db, library.id, "scan_started")
        await db.commit()
    try:
        result = await _scan(payload, context)
        # Files added while this scan ran (an import) may lie in folders it had
        # already walked: walk again when someone asked for a scan meanwhile.
        for _ in range(MAX_EXTRA_PASSES):
            if not await _take_scan_again(sessions, payload.library_id):
                break
            result = await _scan(payload.model_copy(update={"full": False}), context)
    except Exception as exc:
        code = exc.code if isinstance(exc, JobError) else "internal_error"
        await _finish(sessions, payload.library_id, ScanState.FAILED, code)
        raise
    await _finish(sessions, payload.library_id, ScanState.IDLE, None)
    await _queue_metadata(sessions, context.settings, payload.library_id)
    return result


async def _queue_metadata(
    sessions: async_sessionmaker[AsyncSession], settings: Settings, library_id: uuid.UUID
) -> None:
    """Match what the scan found at the metadata providers (``library.metadata``).

    Checks only that providers are configured: the scan worker holds no TMDB
    key, the metadata worker does and decides which providers can answer.
    """
    if not settings.metadata_providers:
        return
    async with sessions() as db:
        library = await db.get(Library, library_id)
        if library is None or library.kind == LibraryKind.MUSIC:
            return
        payload = MetadataPayload(library_id=library_id)
        await enqueue(db, METADATA, payload, idempotency_key=metadata_idempotency_key(payload))
        await db.commit()


async def _take_scan_again(
    sessions: async_sessionmaker[AsyncSession], library_id: uuid.UUID
) -> bool:
    async with sessions() as db:
        library = await db.get(Library, library_id, with_for_update=True)
        if library is None or not library.scan_again:
            return False
        library.scan_again = False
        await db.commit()
        return True


async def _finish(
    sessions: async_sessionmaker[AsyncSession],
    library_id: uuid.UUID,
    state: ScanState,
    error: str | None,
) -> None:
    async with sessions() as db:
        library = await db.get(Library, library_id, with_for_update=True)
        if library is None:
            return
        library.scan_state = state
        library.scan_finished_at = func.now()
        library.scan_error = error
        announce(db, library.id, "scan_finished" if state == ScanState.IDLE else "scan_failed")
        await db.commit()


async def _scan(payload: ScanPayload, context: JobContext) -> ScanResult:
    settings = context.settings
    allowed = media_roots(settings)
    result = ScanResult()
    async with context.sessions() as db:
        library = await db.get(Library, payload.library_id)
        if library is None:
            return result
        roots = list(
            await db.scalars(select(LibraryRoot).where(LibraryRoot.library_id == library.id))
        )
        db.expunge(library)
    for root in roots:
        await _scan_root(context, library, root, allowed, full=payload.full, result=result)
    async with context.sessions() as db:
        changes = _Changes()
        for item in await remove_orphan_items(db, library.id):
            changes.removed[item.id] = item.age_rating
        result.removed += len(changes.removed)
        await changes.publish(db, library.id)
        await db.commit()
    return result


async def _scan_root(
    context: JobContext,
    library: Library,
    root: LibraryRoot,
    allowed: list[Path],
    *,
    full: bool,
    result: ScanResult,
) -> None:
    # An administrator's mark counts for the scan job it names, once.
    remove_if_empty = await _take_removal_mark(context, root.id)
    root_path = Path(root.path)
    real = resolve_inside_roots(root_path, allowed)
    if real is None or real != root_path or not real.is_dir():
        result.unavailable_roots += 1
        log.warning("library_root_unavailable", library_id=str(library.id), root_id=str(root.id))
        await _record_problem(context, root.id, RootProblemKind.UNAVAILABLE)
        return
    walk = await asyncio.to_thread(walk_root, real, allowed, library.kind)
    result.skipped += walk.skipped
    result.files += len(walk.files)

    async with context.sessions() as db:
        known = {
            version.relative_path: (version.id, f"{version.size_bytes}:{version.mtime_ns}")
            for version in await db.scalars(
                select(MediaVersion).where(MediaVersion.root_id == root.id)
            )
        }
    if not walk.files and known:
        if not remove_if_empty:
            # An empty root that held files is most likely an unmounted share:
            # keep its entries until an administrator confirms they are gone.
            result.empty_roots += 1
            log.warning("library_root_empty", library_id=str(library.id), root_id=str(root.id))
            await _record_problem(context, root.id, RootProblemKind.EMPTY)
            return
        result.emptied_roots += 1
        log.info("library_root_emptied", library_id=str(library.id), root_id=str(root.id))
    await _record_problem(context, root.id, None)

    gone = [known[relative][0] for relative in known if relative not in walk.files]
    pending: list[tuple[str, ParsedMedia]] = []
    for relative in sorted(walk.files):
        try:
            parsed = parse_media_path(PurePosixPath(relative), library.kind.value)
        except ValueError:
            parsed = None
        if parsed is None:  # samples, trailers and other extras are no items
            result.skipped += 1
            if relative in known:
                gone.append(known[relative][0])
            continue
        stored = known.get(relative)
        if full or stored is None or stored[1] != walk.files[relative].fingerprint:
            pending.append((relative, parsed))
    nfos = _NfoReader(real, walk, allowed)
    done = 0
    semaphore = asyncio.Semaphore(ANALYSIS_CONCURRENCY)

    async def analyse(relative: str) -> MediaAnalysis | str:
        async with semaphore:
            return await _analyse(real / relative, allowed)

    for start in range(0, len(pending), BATCH_SIZE):
        batch = pending[start : start + BATCH_SIZE]
        analyses = await asyncio.gather(*(analyse(relative) for relative, _ in batch))
        async with context.sessions() as db:
            changes = _Changes()
            upserter = _Upserter(db, library, changes)
            for (relative, parsed), analysis in zip(batch, analyses, strict=True):
                added = await _store_file(
                    db, upserter, root, relative, parsed, walk, nfos, analysis, known.get(relative)
                )
                if added:
                    result.added += 1
                else:
                    result.updated += 1
                if isinstance(analysis, str):
                    result.failed += 1
            await _propagate_ratings(db, library.id)
            await changes.publish(db, library.id)
            await db.commit()
        done += len(batch)
        await context.report_progress(done, len(pending))
    if gone:
        async with context.sessions() as db:
            await db.execute(delete(MediaVersion).where(MediaVersion.id.in_(gone)))
            await db.commit()
    artwork = await apply_local_artwork(
        context.sessions,
        context.settings,
        library_id=library.id,
        root_id=root.id,
        root=real,
        images=walk.images,
        allowed=allowed,
        read=read_small_file,
    )
    result.artwork_stored += artwork.stored
    result.artwork_removed += artwork.removed
    result.skipped += artwork.unreadable
    if artwork.changed:
        async with context.sessions() as db:
            changes = _Changes()
            changes.updated |= artwork.changed
            await changes.publish(db, library.id)
            await db.commit()


async def _take_removal_mark(context: JobContext, root_id: uuid.UUID) -> bool:
    """Whether an administrator marked the root for removal if empty for this
    scan job. Clears any mark: one left by another job is stale."""
    async with context.sessions() as db:
        marked = await db.scalar(
            select(LibraryRoot.remove_if_empty_job_id)
            .where(LibraryRoot.id == root_id)
            .with_for_update()
        )
        if marked is None:
            return False
        await db.execute(
            update(LibraryRoot).where(LibraryRoot.id == root_id).values(remove_if_empty_job_id=None)
        )
        await db.commit()
    return marked == context.job_id


async def _record_problem(
    context: JobContext, root_id: uuid.UUID, problem: RootProblemKind | None
) -> None:
    async with context.sessions() as db:
        await db.execute(
            update(LibraryRoot)
            .where(LibraryRoot.id == root_id, LibraryRoot.problem.is_distinct_from(problem))
            .values(problem=problem)
        )
        await db.commit()


async def _store_file(
    db: AsyncSession,
    upserter: _Upserter,
    root: LibraryRoot,
    relative: str,
    parsed: ParsedMedia,
    walk: Walk,
    nfos: _NfoReader,
    analysis: MediaAnalysis | str,
    known: tuple[uuid.UUID, str] | None,
) -> bool:
    """Store one file as a version of its item; True when the file is new."""
    item = await upserter.for_file(parsed, relative, nfos)
    info = walk.files[relative]
    version = await db.get(MediaVersion, known[0]) if known else None
    added = version is None
    if version is None:
        version = MediaVersion(
            item_id=item.id,
            library_id=upserter.library.id,
            root_id=root.id,
            relative_path=relative,
            file_name=PurePosixPath(relative).name,
            size_bytes=info.size,
            mtime_ns=info.mtime_ns,
        )
        db.add(version)
    elif version.item_id != item.id:
        version.item_id = item.id  # renamed into another item
    version.size_bytes = info.size
    version.mtime_ns = info.mtime_ns
    version.edition = parsed.edition[:200] if parsed.edition else None
    version.part = parsed.part
    version.external_subtitles = _sidecars(walk, relative)
    if isinstance(analysis, str):
        version.analysis = None
        version.analysis_state = AnalysisState.FAILED
        version.analysis_error = analysis[:64]
        version.analyzed_at = datetime.now(UTC)
    else:
        _apply_analysis(version, analysis)
        if analysis.duration_seconds is not None and (
            item.duration_seconds is None or analysis.duration_seconds > item.duration_seconds
        ):
            item.duration_seconds = analysis.duration_seconds
    await db.flush()
    if not isinstance(analysis, str) and upserter.library.kind != LibraryKind.MUSIC:
        await schedule_keyframes(db, version)
    if not added:
        upserter.changes.updated.add(item.id)
    return added


async def _propagate_ratings(db: AsyncSession, library_id: uuid.UUID) -> None:
    """Seasons and episodes take their show's age rating, or their own when it is
    higher (``inherited_rating``)."""
    show = MediaItem.__table__.alias("show")
    # GREATEST ignores NULL, as inherited_rating does.
    rating = func.greatest(show.c.age_rating, MediaItem.own_age_rating)
    await db.execute(
        update(MediaItem)
        .where(
            MediaItem.library_id == library_id,
            MediaItem.show_id == show.c.id,
            MediaItem.age_rating.is_distinct_from(rating),
        )
        .values(age_rating=rating)
        .execution_options(synchronize_session=False)
    )
