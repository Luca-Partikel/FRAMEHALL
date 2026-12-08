"""The library scan job (WP-B10) on generated media files."""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.events.bus import PUBLISHER, Event
from framehall.jobs.models import Job
from framehall.jobs.service import enqueue
from framehall.jobs.types import JOB_TYPES, JobContext, Progress
from framehall.jobs.worker import Worker, WorkerConfig
from framehall.library import roots, scan
from framehall.library.jobs import (
    METADATA,
    SCAN,
    ScanPayload,
    ScanResult,
    scan_idempotency_key,
)
from framehall.library.models import (
    AnalysisState,
    ItemKind,
    Library,
    LibraryKind,
    LibraryRoot,
    MediaItem,
    MediaVersion,
    MetadataState,
    ScanState,
)
from framehall.library.scan import MAX_DEPTH, read_small_file, run_scan, sort_title, walk_root
from tests.conftest import SettingsFactory
from tests.fixtures.media import CATALOG, MediaFixtureCache

Sessions = async_sessionmaker[AsyncSession]


class RecordingPublisher:
    """Stands in for the event publisher; keeps what would have been sent."""

    def __init__(self) -> None:
        self.events: list[Event] = []

    def submit(self, events: Any) -> None:
        self.events.extend(events)


@pytest.fixture
def publisher() -> RecordingPublisher:
    return RecordingPublisher()


@pytest.fixture
def sessions(db_engine: AsyncEngine, publisher: RecordingPublisher) -> Sessions:
    return create_sessionmaker(db_engine, info={PUBLISHER: publisher})


@pytest.fixture
def sample(media_cache: MediaFixtureCache) -> Callable[[str, Path], Path]:
    """Copy a generated media file to ``target`` (creating folders)."""
    fixtures = {fixture.name: fixture for fixture in CATALOG}

    def place(name: str, target: Path) -> Path:
        source = media_cache.ensure(fixtures[name])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        return target

    return place


async def _library(
    sessions: Sessions, kind: LibraryKind, *roots: Path, name: str = "Bibliothek"
) -> uuid.UUID:
    async with sessions() as db:
        library = Library(name=name, kind=kind)
        db.add(library)
        await db.flush()
        db.add_all(LibraryRoot(library_id=library.id, path=str(root)) for root in roots)
        await db.commit()
        return library.id


async def _scan(
    sessions: Sessions,
    settings: Settings,
    library_id: uuid.UUID,
    *,
    full: bool = False,
    marks: Sequence[str] = (),
) -> tuple[ScanResult, list[Progress]]:
    """Run a scan; ``marks`` names roots marked for removal if empty for it."""
    progress: list[Progress] = []

    async def report(value: Progress) -> None:
        progress.append(value)

    context = JobContext(
        job_id=uuid.uuid4(),
        job_type=SCAN.name,
        attempt=1,
        max_attempts=1,
        sessions=sessions,
        _report=report,
        _settings=lambda: settings,
    )
    async with sessions() as db:
        # The library row points at a real job, like one queued through the API.
        job = await enqueue(db, SCAN, ScanPayload(library_id=library_id))
        await db.commit()
        context.job_id = job.id
    for name in marks:
        await _mark(sessions, library_id, name, job.id)
    result = await run_scan(ScanPayload(library_id=library_id, full=full), context)
    assert isinstance(result, ScanResult)
    return result, progress


async def _mark(sessions: Sessions, library_id: uuid.UUID, name: str, job_id: uuid.UUID) -> None:
    async with sessions() as db:
        await db.execute(
            update(LibraryRoot)
            .where(LibraryRoot.library_id == library_id, LibraryRoot.path.endswith(f"/{name}"))
            .values(remove_if_empty_job_id=job_id)
        )
        await db.commit()


async def _items(sessions: Sessions, library_id: uuid.UUID) -> list[MediaItem]:
    async with sessions() as db:
        return list(
            await db.scalars(
                select(MediaItem)
                .where(MediaItem.library_id == library_id)
                .order_by(MediaItem.kind, MediaItem.sort_title)
            )
        )


async def _versions(sessions: Sessions, library_id: uuid.UUID) -> list[MediaVersion]:
    async with sessions() as db:
        return list(
            await db.scalars(
                select(MediaVersion)
                .where(MediaVersion.library_id == library_id)
                .order_by(MediaVersion.relative_path)
            )
        )


NFO_RELOADED = b"""<?xml version="1.0" encoding="UTF-8"?>
<movie><title>The Matrix Reloaded</title><year>2003</year><mpaa>DE:16</mpaa>
<plot>Neo and the rebel leaders estimate...</plot><genre>Action</genre>
<uniqueid type="tmdb" default="true">604</uniqueid></movie>
"""
NFO_SHOW = b"""<?xml version="1.0" encoding="UTF-8"?>
<tvshow><title>Dark</title><year>2017</year><mpaa>FSK 16</mpaa></tvshow>
"""


async def test_a_movie_library_scan(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
    publisher: RecordingPublisher,
    tmp_path: Path,
) -> None:
    root = media_dir / "Filme"
    matrix = root / "The Matrix (1999)"
    sample("h264_aac_mp4", matrix / "The Matrix (1999).mp4")
    sample("hevc_multi_mkv", matrix / "The Matrix (1999) - 2160p.mkv")
    (matrix / "The Matrix (1999).de.forced.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHallo\n"
    )
    reloaded = root / "The Matrix Reloaded (2003)"
    sample("h264_aac_mp4", reloaded / "The Matrix Reloaded (2003).mp4")
    (reloaded / "The Matrix Reloaded (2003).nfo").write_bytes(NFO_RELOADED)
    sample("h264_aac_mp4", reloaded / "sample.mp4")  # an extra, not an item
    (root / "Broken (2010)").mkdir()
    (root / "Broken (2010)" / "Broken (2010).mkv").write_bytes(b"not a video at all" * 100)
    os.mkfifo(root / "Pipe (2011).mkv")  # never opened (a FIFO would block the scan)
    outside = tmp_path / "outside"
    sample("h264_aac_mp4", outside / "Secret (2000).mp4")
    (root / "Secret (2000)").symlink_to(outside)  # leaves the media folders
    (root / "Loop").mkdir()
    (root / "Loop" / "again").symlink_to(root / "Loop")  # a link loop
    (root / ".hidden (2001).mp4").write_bytes(b"x")

    library_id = await _library(sessions, LibraryKind.MOVIES, root)
    result, progress = await _scan(sessions, settings, library_id)

    assert result.files == 5
    assert result.added == 4
    assert result.failed == 1  # Broken (2010)
    assert result.skipped >= 2  # sample.mp4 and the link out of the media folders
    assert progress[-1].current == progress[-1].total == 4  # sample.mp4 is never analysed

    items = await _items(sessions, library_id)
    assert [(item.kind, item.title, item.year) for item in items] == [
        (ItemKind.MOVIE, "Broken", 2010),
        (ItemKind.MOVIE, "The Matrix", 1999),
        (ItemKind.MOVIE, "The Matrix Reloaded", 2003),
    ]
    reloaded_item = items[2]
    assert reloaded_item.age_rating == 16
    assert reloaded_item.overview == "Neo and the rebel leaders estimate..."
    assert reloaded_item.genres == ["Action"]
    assert reloaded_item.external_ids == {"tmdb": "604"}
    assert reloaded_item.sort_title == "matrix reloaded"
    assert items[1].duration_seconds is not None

    versions = await _versions(sessions, library_id)
    by_path = {version.relative_path: version for version in versions}
    assert set(by_path) == {
        "Broken (2010)/Broken (2010).mkv",
        "The Matrix (1999)/The Matrix (1999) - 2160p.mkv",
        "The Matrix (1999)/The Matrix (1999).mp4",
        "The Matrix Reloaded (2003)/The Matrix Reloaded (2003).mp4",
    }
    broken = by_path["Broken (2010)/Broken (2010).mkv"]
    assert broken.analysis_state == AnalysisState.FAILED
    assert broken.analysis_error == "media_unreadable"
    uhd = by_path["The Matrix (1999)/The Matrix (1999) - 2160p.mkv"]
    assert uhd.analysis_state == AnalysisState.ANALYZED
    assert uhd.video_codec == "hevc"
    assert uhd.edition == "2160p"
    assert uhd.container == "matroska"
    assert uhd.analysis is not None
    assert uhd.analysis["audio_streams"]
    hd = by_path["The Matrix (1999)/The Matrix (1999).mp4"]
    assert hd.item_id == uhd.item_id  # two files, one movie
    assert hd.external_subtitles == [
        {
            "path": "The Matrix (1999)/The Matrix (1999).de.forced.srt",
            "language": "deu",
            "forced": True,
            "sdh": False,
            "default": False,
            "format": "subrip",
            "label": None,
        }
    ]

    async with sessions() as db:
        library = await db.get_one(Library, library_id)
        assert library.scan_state == ScanState.IDLE
        assert library.scan_finished_at is not None
        assert library.scan_error is None
    types = [
        (event.type, event.data.get("change"))
        for event in publisher.events
        if event.type != "jobs.changed"
    ]
    assert ("library.updated", "scan_started") in types
    assert types[-1] == ("library.updated", "scan_finished")
    added = [event for event in publisher.events if event.type == "items.changed"]
    # One event per age rating: children never learn ids of items they may not see.
    assert {event.audience.age_rating for event in added} == {None, 16}
    assert all(event.audience.content for event in added)
    assert sorted(str(item_id) for event in added for item_id in event.data["item_ids"]) == sorted(
        str(item.id) for item in items
    )
    for event in publisher.events:
        assert "Matrix" not in str(event.envelope())  # ids and codes only

    # A second scan finds nothing new and analyses nothing again.
    publisher.events.clear()
    again, _ = await _scan(sessions, settings, library_id)
    assert (again.added, again.updated, again.removed, again.failed) == (0, 0, 0, 0)
    assert not [event for event in publisher.events if event.type == "items.changed"]


async def test_changes_between_scans(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    root = media_dir / "Filme"
    first = sample("h264_aac_mp4", root / "Alpha (2001)" / "Alpha (2001).mp4")
    sample("h264_aac_mp4", root / "Beta (2002)" / "Beta (2002).mp4")
    library_id = await _library(sessions, LibraryKind.MOVIES, root)
    await _scan(sessions, settings, library_id)
    items = {item.title: item for item in await _items(sessions, library_id)}
    assert set(items) == {"Alpha", "Beta"}

    # Renamed within the same movie: the item (and its progress) stays.
    first.rename(first.with_name("Alpha (2001) - Director's Cut.mp4"))
    # Deleted: its item goes.
    shutil.rmtree(root / "Beta (2002)")
    # Added.
    sample("hevc_multi_mkv", root / "Gamma (2003)" / "Gamma (2003).mkv")
    result, _ = await _scan(sessions, settings, library_id)
    assert (result.added, result.removed) == (2, 1)
    after = {item.title: item for item in await _items(sessions, library_id)}
    assert set(after) == {"Alpha", "Gamma"}
    assert after["Alpha"].id == items["Alpha"].id
    versions = await _versions(sessions, library_id)
    assert [version.edition for version in versions] == ["Director's Cut", None]

    # A replaced file (new size or time) is analysed again.
    gamma = root / "Gamma (2003)" / "Gamma (2003).mkv"
    os.utime(gamma, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    result, _ = await _scan(sessions, settings, library_id)
    assert (result.added, result.updated) == (0, 1)
    # A full scan analyses everything again.
    result, _ = await _scan(sessions, settings, library_id, full=True)
    assert result.updated == 2


def _nfo(rating: str, *, locked: bool = False) -> bytes:
    lock = "<lockdata>true</lockdata>" if locked else ""
    return (
        f"<movie><title>Alpha</title><year>2001</year><mpaa>{rating}</mpaa>{lock}</movie>"
    ).encode()


async def test_nfo_files_raise_age_ratings_but_never_lower_or_lock_them(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    folder = media_dir / "Filme" / "Alpha (2001)"
    sample("h264_aac_mp4", folder / "Alpha (2001).mp4")
    nfo = folder / "Alpha (2001).nfo"
    nfo.write_bytes(_nfo("DE:16"))
    library_id = await _library(sessions, LibraryKind.MOVIES, media_dir / "Filme")
    await _scan(sessions, settings, library_id)

    async def alpha() -> MediaItem:
        [item] = await _items(sessions, library_id)
        return item

    assert (await alpha()).age_rating == 16

    # Anyone with write access to the share could try to unlock a film for children.
    nfo.write_bytes(_nfo("DE:0", locked=True))
    await _scan(sessions, settings, library_id, full=True)
    item = await alpha()
    assert item.age_rating == 16
    assert item.metadata_state == MetadataState.UNMATCHED

    nfo.write_bytes(_nfo("DE:18"))
    await _scan(sessions, settings, library_id, full=True)
    assert (await alpha()).age_rating == 18


async def test_a_provider_filled_item_keeps_its_text_unless_the_nfo_is_locked(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    folder = media_dir / "Filme" / "Alpha (2001)"
    sample("h264_aac_mp4", folder / "Alpha (2001).mp4")
    nfo = folder / "Alpha (2001).nfo"
    nfo.write_bytes(_nfo("DE:12"))
    library_id = await _library(sessions, LibraryKind.MOVIES, media_dir / "Filme")
    await _scan(sessions, settings, library_id)
    async with sessions() as db:
        item = await db.scalar(select(MediaItem).where(MediaItem.library_id == library_id))
        assert item is not None
        assert not item.metadata_locked
        # What the metadata job does once it has matched the film.
        item.title, item.metadata_refreshed_at = "Alpha: The Film", datetime.now(UTC)
        await db.commit()

    # Without <lockdata>, the provider's text stays; the rating still rises.
    nfo.write_bytes(_nfo("DE:16"))
    await _scan(sessions, settings, library_id, full=True)
    [item] = await _items(sessions, library_id)
    assert (item.title, item.age_rating, item.metadata_locked) == ("Alpha: The Film", 16, False)

    # With it, the file's text wins and the provider must leave the text alone.
    nfo.write_bytes(_nfo("DE:16", locked=True))
    await _scan(sessions, settings, library_id, full=True)
    [item] = await _items(sessions, library_id)
    assert (item.title, item.metadata_locked) == ("Alpha", True)


async def test_a_scan_queues_metadata_matching(
    sessions: Sessions,
    make_settings: SettingsFactory,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    sample("h264_aac_mp4", media_dir / "Filme" / "Alpha (2001).mp4")
    sample("h264_aac_mp4", media_dir / "Musik" / "Band" / "Album" / "01 Song.mp4")
    movies = await _library(sessions, LibraryKind.MOVIES, media_dir / "Filme")
    music = await _library(sessions, LibraryKind.MUSIC, media_dir / "Musik", name="Musik")

    async def queued() -> list[dict[str, Any]]:
        async with sessions() as db:
            jobs = await db.scalars(select(Job).where(Job.type == METADATA.name))
            return [job.payload for job in jobs]

    disabled = make_settings(media_roots=[media_dir], metadata_providers="")
    await _scan(sessions, disabled, movies)
    assert await queued() == []

    enabled = make_settings(media_roots=[media_dir])
    await _scan(sessions, enabled, music)
    assert await queued() == []
    # The scan worker holds no TMDB key; the metadata worker that has it decides.
    keyless = make_settings(media_roots=[media_dir], metadata_providers="tmdb")
    assert keyless.tmdb_api_key is None
    await _scan(sessions, keyless, movies)
    expected = [{"library_id": str(movies), "item_id": None, "refresh": False, "match": None}]
    assert await queued() == expected
    await _scan(sessions, enabled, movies)
    await _scan(sessions, enabled, movies)
    # One unfinished job per library.
    assert await queued() == expected


async def test_an_episode_keeps_its_own_higher_age_rating(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    """Security LIB-2: an episode's own .nfo may raise its rating above the show's."""
    root = media_dir / "Serien"
    season = root / "Dark (2017)" / "Season 01"
    sample("h264_aac_mp4", season / "Dark - S01E01.mp4")
    sample("h264_aac_mp4", season / "Dark - S01E02.mp4")
    show_nfo = root / "Dark (2017)" / "tvshow.nfo"
    show_nfo.write_bytes(b"<tvshow><title>Dark</title><mpaa>FSK 6</mpaa></tvshow>")
    episode_nfo = season / "Dark - S01E02.nfo"
    episode_nfo.write_bytes(b"<episodedetails><mpaa>FSK 16</mpaa></episodedetails>")
    library_id = await _library(sessions, LibraryKind.SHOWS, root)

    async def ratings() -> dict[str, int | None]:
        return {item.title: item.age_rating for item in await _items(sessions, library_id)}

    await _scan(sessions, settings, library_id)
    expected = {"Dark": 6, "Season 1": 6, "Dark - S01E01": 6, "Dark - S01E02": 16}
    assert await ratings() == expected
    # The show is rated higher later: the episode follows once the show passes it.
    show_nfo.write_bytes(b"<tvshow><title>Dark</title><mpaa>FSK 18</mpaa></tvshow>")
    await _scan(sessions, settings, library_id, full=True)
    assert set((await ratings()).values()) == {18}
    # An episode .nfo never lowers its rating, as for movies (MN-5).
    episode_nfo.write_bytes(b"<episodedetails><mpaa>FSK 0</mpaa></episodedetails>")
    await _scan(sessions, settings, library_id, full=True)
    async with sessions() as db:
        own = await db.scalar(
            select(MediaItem.own_age_rating).where(MediaItem.title == "Dark - S01E02")
        )
    assert own == 16


async def _root_states(
    sessions: Sessions, library_id: uuid.UUID
) -> dict[str, tuple[str | None, bool]]:
    """Each root's problem and whether it is still marked for removal."""
    async with sessions() as db:
        rows = await db.execute(
            select(LibraryRoot.path, LibraryRoot.problem, LibraryRoot.remove_if_empty_job_id).where(
                LibraryRoot.library_id == library_id
            )
        )
        return {Path(path).name: (problem, mark is not None) for path, problem, mark in rows}


async def test_an_unmounted_root_keeps_its_items(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    root = media_dir / "NAS"
    sample("h264_aac_mp4", root / "Alpha (2001).mp4")
    library_id = await _library(sessions, LibraryKind.MOVIES, root)
    await _scan(sessions, settings, library_id)
    assert len(await _items(sessions, library_id)) == 1
    assert await _root_states(sessions, library_id) == {"NAS": (None, False)}

    # The share is not mounted: the mount point is an empty folder.
    hidden = media_dir / "unmounted"
    root.rename(hidden)
    root.mkdir()
    result, _ = await _scan(sessions, settings, library_id)
    assert (result.empty_roots, result.unavailable_roots, result.emptied_roots) == (1, 0, 0)
    assert len(await _items(sessions, library_id)) == 1
    assert await _root_states(sessions, library_id) == {"NAS": ("empty", False)}
    # The folder is gone entirely.
    root.rmdir()
    result, _ = await _scan(sessions, settings, library_id)
    assert (result.empty_roots, result.unavailable_roots) == (0, 1)
    assert len(await _items(sessions, library_id)) == 1
    assert await _root_states(sessions, library_id) == {"NAS": ("unavailable", False)}
    # A root that is no longer inside the media folders is not scanned either.
    hidden.rename(root)
    narrowed = settings.model_copy(update={"media_roots": [media_dir / "elsewhere"]})
    (media_dir / "elsewhere").mkdir()
    result, _ = await _scan(sessions, narrowed, library_id)
    assert result.unavailable_roots == 1
    assert len(await _items(sessions, library_id)) == 1
    assert await _root_states(sessions, library_id) == {"NAS": ("unavailable", False)}
    # Back again: the problem is cleared.
    result, _ = await _scan(sessions, settings, library_id)
    assert (result.empty_roots, result.unavailable_roots) == (0, 0)
    assert await _root_states(sessions, library_id) == {"NAS": (None, False)}


async def test_a_marked_empty_root_loses_its_entries_once(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    nas, local = media_dir / "NAS", media_dir / "Local"
    sample("h264_aac_mp4", nas / "Alpha (2001).mp4")
    sample("h264_aac_mp4", local / "Beta (2002).mp4")
    library_id = await _library(sessions, LibraryKind.MOVIES, nas, local)
    await _scan(sessions, settings, library_id)
    assert [item.title for item in await _items(sessions, library_id)] == ["Alpha", "Beta"]

    # An administrator confirmed the empty NAS folder for this scan: its entry goes.
    (nas / "Alpha (2001).mp4").unlink()
    result, _ = await _scan(sessions, settings, library_id)
    assert result.empty_roots == 1
    result, _ = await _scan(sessions, settings, library_id, marks=["NAS"])
    assert (result.emptied_roots, result.empty_roots, result.removed) == (1, 0, 1)
    assert [item.title for item in await _items(sessions, library_id)] == ["Beta"]
    assert await _root_states(sessions, library_id) == {
        "NAS": (None, False),
        "Local": (None, False),
    }

    # A marked root that has files keeps them; the mark is used up.
    result, _ = await _scan(sessions, settings, library_id, marks=["Local"])
    assert (result.emptied_roots, result.removed) == (0, 0)
    assert [item.title for item in await _items(sessions, library_id)] == ["Beta"]
    assert await _root_states(sessions, library_id) == {
        "NAS": (None, False),
        "Local": (None, False),
    }

    # A marked root the scan cannot reach keeps everything.
    local.rename(media_dir / "away")
    result, _ = await _scan(sessions, settings, library_id, marks=["Local"])
    assert (result.unavailable_roots, result.emptied_roots) == (1, 0)
    assert await _root_states(sessions, library_id) == {
        "NAS": (None, False),
        "Local": ("unavailable", False),
    }

    # A mark left for another scan job (one that failed before this root) is
    # cleared unused, even though the root is empty now.
    local.mkdir()
    await _mark(sessions, library_id, "Local", uuid.uuid4())
    result, _ = await _scan(sessions, settings, library_id)
    assert (result.empty_roots, result.emptied_roots) == (1, 0)
    assert [item.title for item in await _items(sessions, library_id)] == ["Beta"]
    assert await _root_states(sessions, library_id) == {
        "NAS": (None, False),
        "Local": ("empty", False),
    }


async def test_a_show_library_scan(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    root = media_dir / "Serien"
    show = root / "Dark (2017)"
    sample("h264_aac_mp4", show / "Season 01" / "Dark - S01E01 - Secrets.mp4")
    sample("h264_aac_mp4", show / "Season 01" / "Dark - S01E02-E03 - Lies.mp4")
    sample("h264_aac_mp4", show / "Season 02" / "Dark - S02E01.mp4")
    (show / "tvshow.nfo").write_bytes(NFO_SHOW)
    library_id = await _library(sessions, LibraryKind.SHOWS, root)
    await _scan(sessions, settings, library_id)

    items = await _items(sessions, library_id)
    shows = [item for item in items if item.kind == ItemKind.SHOW]
    seasons = sorted(
        (item for item in items if item.kind == ItemKind.SEASON), key=lambda s: s.season_number or 0
    )
    episodes = sorted(
        (item for item in items if item.kind == ItemKind.EPISODE),
        key=lambda e: (e.season_number or 0, e.episode_number or 0),
    )
    assert [(s.title, s.year, s.age_rating) for s in shows] == [("Dark", 2017, 16)]
    assert [(s.title, s.season_number, s.parent_id) for s in seasons] == [
        ("Season 1", 1, shows[0].id),
        ("Season 2", 2, shows[0].id),
    ]
    assert [
        (e.title, e.season_number, e.episode_number, e.episode_number_end) for e in episodes
    ] == [("Secrets", 1, 1, None), ("Lies", 1, 2, 3), ("Dark - S02E01", 2, 1, None)]
    assert {e.show_id for e in episodes} == {shows[0].id}
    assert episodes[0].parent_id == seasons[0].id
    # Seasons and episodes carry the show's rating, so content filters need no joins.
    assert {item.age_rating for item in items} == {16}


async def test_music_and_video_libraries(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    media_cache: MediaFixtureCache,
) -> None:
    music = media_dir / "Musik"
    album = music / "Daft Punk" / "Discovery (2001)"
    album.mkdir(parents=True)
    audio = await _audio_file(media_cache, album / "01 - One More Time.m4a")
    shutil.copyfile(audio, album / "02 - Aerodynamic.m4a")
    (album / "cover.jpg").write_bytes(b"jpeg")
    library_id = await _library(sessions, LibraryKind.MUSIC, music, name="Musik")
    await _scan(sessions, settings, library_id)
    items = await _items(sessions, library_id)
    assert [(item.kind, item.title) for item in items] == [
        (ItemKind.ALBUM, "Discovery"),
        (ItemKind.ARTIST, "Daft Punk"),
        (ItemKind.TRACK, "Aerodynamic"),
        (ItemKind.TRACK, "One More Time"),
    ]
    tracks = [item for item in items if item.kind == ItemKind.TRACK]
    assert sorted(track.track_number or 0 for track in tracks) == [1, 2]


async def _audio_file(media_cache: MediaFixtureCache, target: Path) -> Path:
    import asyncio

    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=1",
        "-c:a",
        "aac",
        str(target),
    )
    assert await process.wait() == 0
    return target


def test_walk_limits(media_dir: Path, settings: Settings) -> None:
    deep = media_dir
    for level in range(MAX_DEPTH + 2):
        deep = deep / f"d{level}"
    deep.mkdir(parents=True)
    (deep / "Too Deep (2000).mkv").write_bytes(b"x")
    (media_dir / "d0" / "Shallow (2000).mkv").write_bytes(b"x")
    walk = walk_root(media_dir, [media_dir], LibraryKind.MOVIES)
    assert list(walk.files) == ["d0/Shallow (2000).mkv"]
    assert walk.skipped == 1


def test_a_folder_swapped_after_its_check_is_not_listed(
    media_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security LIB-1: the walk checks each folder where it lists it, not where it found it."""
    outside = tmp_path / "outside"
    (outside / "deep").mkdir(parents=True)
    (outside / "Secret (2000).mkv").write_bytes(b"x")
    (outside / "deep" / "Deeper (2000).mkv").write_bytes(b"x")
    for name in ("Real", "Other"):
        (media_dir / name).mkdir()
        (media_dir / name / f"{name} (2000).mkv").write_bytes(b"x")
    (media_dir / "Link").symlink_to(media_dir / "Other")
    check, opener = roots.resolve_inside_roots, roots.open_inside_roots

    def retarget_after_check(path: Path, allowed: list[Path]) -> Path | None:
        result = check(path, allowed)
        if path.name == "Link":  # a link, pointed elsewhere right after its check
            path.unlink()
            path.symlink_to(outside)
        return result

    def swap_before_listing(path: Path, allowed: list[Path], flags: int) -> int | None:
        if path.name == "Real":  # a checked folder, renamed away and replaced by a link
            path.rename(path.with_name("Real.moved"))
            path.symlink_to(outside)
        return opener(path, allowed, flags)

    monkeypatch.setattr(scan, "resolve_inside_roots", retarget_after_check)
    monkeypatch.setattr(scan, "open_inside_roots", swap_before_listing)
    walk = walk_root(media_dir, [media_dir], LibraryKind.MOVIES)
    assert list(walk.files) == ["Other/Other (2000).mkv"]
    assert walk.skipped == 2


def test_sidecars_are_read_where_they_really_are(
    media_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security LIB-5: the check that counts is on the opened file, not on its path."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Film.nfo").write_bytes(b"outside")
    folder = media_dir / "Film"
    folder.mkdir()
    (folder / "Film.nfo").write_bytes(b"inside")
    (media_dir / "Other.nfo").write_bytes(b"linked")
    (folder / "Other.nfo").symlink_to(media_dir / "Other.nfo")
    (folder / "Escape.nfo").symlink_to(outside / "Film.nfo")
    assert read_small_file(folder / "Film.nfo", [media_dir], 100) == b"inside"
    assert read_small_file(folder / "Other.nfo", [media_dir], 100) == b"linked"
    assert read_small_file(folder / "Escape.nfo", [media_dir], 100) is None
    assert read_small_file(folder / "Film.nfo", [media_dir], 5) is None  # too large

    check = roots.resolve_inside_roots

    def swap_after_check(path: Path, allowed: list[Path]) -> Path | None:
        result = check(path, allowed)
        folder.rename(media_dir / "Film.moved")
        folder.symlink_to(outside)
        return result

    monkeypatch.setattr(scan, "resolve_inside_roots", swap_after_check)
    assert read_small_file(folder / "Film.nfo", [media_dir], 100) is None


def test_sort_titles() -> None:
    assert sort_title("The Matrix") == "matrix"
    assert sort_title("Der Untergang") == "untergang"
    assert sort_title("  Ä  Film ") == "ä film"
    assert sort_title("The") == "the"


async def test_the_worker_runs_scans_from_the_queue(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> None:
    sample("h264_aac_mp4", media_dir / "Alpha (2001).mp4")
    library_id = await _library(sessions, LibraryKind.MOVIES, media_dir)
    async with sessions() as db:
        job = await enqueue(
            db,
            SCAN,
            ScanPayload(library_id=library_id),
            idempotency_key=scan_idempotency_key(library_id),
        )
        await db.commit()
    assert JOB_TYPES.get(SCAN.name) is SCAN
    assert SCAN.has_handler
    config = WorkerConfig(queues={"media": 1}, poll_interval=0.05, retention=None)
    await Worker(sessions, config, settings=settings, name="test").run(burst=True)
    async with sessions() as db:
        stored = await db.get_one(type(job), job.id)
        assert stored.state.value == "succeeded", stored.error
        assert stored.result is not None
        assert stored.result["added"] == 1
        library = await db.get_one(Library, library_id)
        assert library.scan_state == ScanState.IDLE
        assert library.scan_job_id == job.id


async def test_a_deleted_library_ends_its_scan(sessions: Sessions, settings: Settings) -> None:
    library_id = await _library(sessions, LibraryKind.MOVIES)
    async with sessions() as db:
        await db.delete(await db.get_one(Library, library_id))
        await db.commit()
    context = JobContext(
        job_id=uuid.uuid4(),
        job_type=SCAN.name,
        attempt=1,
        max_attempts=1,
        sessions=sessions,
        _report=_ignore,
        _settings=lambda: settings,
    )
    assert await run_scan(ScanPayload(library_id=library_id), context) == ScanResult()


async def _ignore(progress: Progress) -> None:
    return None
