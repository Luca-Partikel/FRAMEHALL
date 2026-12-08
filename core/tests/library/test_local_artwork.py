"""Artwork from image files next to the media files (no provider, no key)."""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.events.bus import PUBLISHER
from framehall.events.types import ITEMS_CHANGED
from framehall.jobs.models import Job
from framehall.jobs.service import enqueue
from framehall.jobs.types import JobContext, Progress
from framehall.library import artwork as store
from framehall.library import matching
from framehall.library.jobs import METADATA, SCAN, MetadataPayload, ScanPayload, ScanResult
from framehall.library.local_artwork import (
    LOCAL_SOURCE,
    PlacedFile,
    find_local_artwork,
    is_artwork_name,
)
from framehall.library.models import (
    ArtworkKind,
    ItemArtwork,
    ItemKind,
    Library,
    LibraryKind,
    LibraryRoot,
    MediaItem,
    MetadataState,
)
from framehall.library.scan import run_scan
from tests.fixtures.media import CATALOG, MediaFixtureCache
from tests.library.test_metadata import JPEG, PNG, TMDB, FakeImages, FakeProvider, hook_details
from tests.library.test_scan import RecordingPublisher

Sessions = async_sessionmaker[AsyncSession]

# --- which file is which image -----------------------------------------------------------


def _ids(*names: str) -> dict[str, uuid.UUID]:
    return {name: uuid.uuid4() for name in names}


def test_the_walk_keeps_only_names_that_can_be_artwork() -> None:
    stems = {"hook (1991)"}
    kept = [
        "poster.jpg",
        "Folder.JPG",
        "fanart.webp",
        "clearlogo.png",
        "Hook (1991)-poster.jpeg",
        "Hook (1991).jpg",
        "season01-poster.jpg",
        "season-specials-poster.png",
        "Dark - S01E01-thumb.jpg",
    ]
    dropped = ["IMG_0001.jpg", "poster.gif", "poster", "poster.jpg.part", "Hook.jpg", "notes.txt"]
    assert [name for name in kept if is_artwork_name(name, stems)] == kept
    assert [name for name in dropped if is_artwork_name(name, stems)] == []


def test_a_movie_folder() -> None:
    ids = _ids("hook")
    files = [PlacedFile("Hook (1991)/Hook (1991).mkv", ids["hook"], ItemKind.MOVIE)]
    images = [
        "Hook (1991)/poster.png",
        "Hook (1991)/poster.jpg",
        "Hook (1991)/fanart.jpg",
        "Hook (1991)/logo.png",
        "Hook (1991)/clearlogo.png",
        "Hook (1991)/Hook (1991)-landscape.jpg",
        "Hook (1991)/Extras/poster.jpg",
    ]
    assert find_local_artwork(files, images) == {
        # jpg before png; clearlogo before logo; the Extras folder is no movie's.
        (ids["hook"], ArtworkKind.POSTER): "Hook (1991)/poster.jpg",
        (ids["hook"], ArtworkKind.BACKDROP): "Hook (1991)/fanart.jpg",
        (ids["hook"], ArtworkKind.LOGO): "Hook (1991)/clearlogo.png",
        (ids["hook"], ArtworkKind.THUMB): "Hook (1991)/Hook (1991)-landscape.jpg",
    }
    # A name with the file's own name wins over the folder-wide one.
    with_own = [*images, "Hook (1991)/Hook (1991)-poster.webp"]
    found = find_local_artwork(files, with_own)
    assert found[(ids["hook"], ArtworkKind.POSTER)] == "Hook (1991)/Hook (1991)-poster.webp"


def test_a_folder_of_several_movies_uses_only_their_own_names() -> None:
    ids = _ids("alpha", "beta")
    files = [
        PlacedFile("Filme/Alpha (2001).mkv", ids["alpha"], ItemKind.MOVIE),
        PlacedFile("Filme/Beta (2002).mkv", ids["beta"], ItemKind.MOVIE),
    ]
    images = ["Filme/poster.jpg", "Filme/Alpha (2001).jpg", "Filme/Beta (2002)-fanart.jpg"]
    assert find_local_artwork(files, images) == {
        (ids["alpha"], ArtworkKind.POSTER): "Filme/Alpha (2001).jpg",
        (ids["beta"], ArtworkKind.BACKDROP): "Filme/Beta (2002)-fanart.jpg",
    }
    # Two files of one movie (editions) still make a folder of one movie.
    one_movie = [
        PlacedFile("Beta/Beta (2002) - Director's Cut.mkv", ids["beta"], ItemKind.MOVIE),
        PlacedFile("Beta/Beta (2002).mkv", ids["beta"], ItemKind.MOVIE),
    ]
    assert find_local_artwork(one_movie, ["Beta/folder.jpg"]) == {
        (ids["beta"], ArtworkKind.POSTER): "Beta/folder.jpg"
    }


def test_a_show_with_season_folders() -> None:
    ids = _ids("dark", "s1", "s2", "s0", "e1", "e2", "e0")

    def episode(relative: str, episode_id: str, season_id: str, number: int) -> PlacedFile:
        return PlacedFile(
            relative, ids[episode_id], ItemKind.EPISODE, ids[season_id], ids["dark"], number
        )

    files = [
        episode("Dark (2017)/Season 01/Dark - S01E01.mkv", "e1", "s1", 1),
        episode("Dark (2017)/Staffel 2/Dark - S02E01.mkv", "e2", "s2", 2),
        episode("Dark (2017)/Specials/Dark - S00E01.mkv", "e0", "s0", 0),
    ]
    images = [
        "Dark (2017)/poster.jpg",
        "Dark (2017)/fanart.jpg",
        "Dark (2017)/season01-poster.jpg",
        "Dark (2017)/season02-poster.jpg",
        "Dark (2017)/Staffel 2/folder.jpg",
        "Dark (2017)/season-specials-poster.png",
        "Dark (2017)/Season 01/Dark - S01E01-thumb.jpg",
        "Dark (2017)/Staffel 2/Dark - S02E01.jpg",
    ]
    assert find_local_artwork(files, images) == {
        (ids["dark"], ArtworkKind.POSTER): "Dark (2017)/poster.jpg",
        (ids["dark"], ArtworkKind.BACKDROP): "Dark (2017)/fanart.jpg",
        (ids["s1"], ArtworkKind.POSTER): "Dark (2017)/season01-poster.jpg",
        # The season folder's own image comes first.
        (ids["s2"], ArtworkKind.POSTER): "Dark (2017)/Staffel 2/folder.jpg",
        (ids["s0"], ArtworkKind.POSTER): "Dark (2017)/season-specials-poster.png",
        (ids["e1"], ArtworkKind.THUMB): "Dark (2017)/Season 01/Dark - S01E01-thumb.jpg",
        (ids["e2"], ArtworkKind.THUMB): "Dark (2017)/Staffel 2/Dark - S02E01.jpg",
    }


def test_shows_sharing_a_folder_get_no_folder_wide_images() -> None:
    ids = _ids("lost", "alf", "s_lost", "s_alf", "e_lost", "e_alf")
    files = [
        PlacedFile(
            "Lost - S01E01.mkv", ids["e_lost"], ItemKind.EPISODE, ids["s_lost"], ids["lost"], 1
        ),
        PlacedFile("Alf - S01E01.mkv", ids["e_alf"], ItemKind.EPISODE, ids["s_alf"], ids["alf"], 1),
    ]
    images = ["poster.jpg", "season01-poster.jpg", "Lost - S01E01-thumb.jpg"]
    assert find_local_artwork(files, images) == {
        (ids["e_lost"], ArtworkKind.THUMB): "Lost - S01E01-thumb.jpg"
    }
    # A show's folder without season folders is still the show's.
    flat = [
        PlacedFile(
            "Lost/Lost - S01E01.mkv", ids["e_lost"], ItemKind.EPISODE, ids["s_lost"], ids["lost"], 1
        )
    ]
    assert find_local_artwork(flat, ["Lost/poster.jpg", "Lost/season01-poster.jpg"]) == {
        (ids["lost"], ArtworkKind.POSTER): "Lost/poster.jpg",
        (ids["s_lost"], ArtworkKind.POSTER): "Lost/season01-poster.jpg",
    }


def test_album_covers() -> None:
    ids = _ids("album", "other", "t1", "t2", "t3", "t4")
    files = [
        PlacedFile("Band/Album/CD1/01 Song.flac", ids["t1"], ItemKind.TRACK, ids["album"]),
        PlacedFile("Band/Album/CD2/01 Song.flac", ids["t2"], ItemKind.TRACK, ids["album"]),
        PlacedFile("Mixed/01 Song.flac", ids["t3"], ItemKind.TRACK, ids["album"]),
        PlacedFile("Mixed/02 Song.flac", ids["t4"], ItemKind.TRACK, ids["other"]),
    ]
    images = ["Band/Album/front.jpg", "Band/Album/cover.jpg", "Mixed/cover.jpg"]
    assert find_local_artwork(files, images) == {
        (ids["album"], ArtworkKind.POSTER): "Band/Album/cover.jpg"
    }


# --- scans ---------------------------------------------------------------------------------


@pytest.fixture
def publisher() -> RecordingPublisher:
    return RecordingPublisher()


@pytest.fixture
def sessions(db_engine: AsyncEngine, publisher: RecordingPublisher) -> Sessions:
    return create_sessionmaker(db_engine, info={PUBLISHER: publisher})


@pytest.fixture
def video(media_cache: MediaFixtureCache) -> Callable[[Path], Path]:
    fixture = next(fixture for fixture in CATALOG if fixture.name == "h264_aac_mp4")

    def place(target: Path) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(media_cache.ensure(fixture), target)
        return target

    return place


async def _library(sessions: Sessions, root: Path) -> uuid.UUID:
    async with sessions() as db:
        library = Library(name="Filme", kind=LibraryKind.MOVIES)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str(root)))
        await db.commit()
        return library.id


async def _scan(sessions: Sessions, settings: Settings, library_id: uuid.UUID) -> ScanResult:
    async def report(value: Progress) -> None:
        del value

    async with sessions() as db:
        job = await enqueue(db, SCAN, ScanPayload(library_id=library_id))
        await db.commit()
    context = JobContext(
        job_id=job.id,
        job_type=SCAN.name,
        attempt=1,
        max_attempts=1,
        sessions=sessions,
        _report=report,
        _settings=lambda: settings,
    )
    result = await run_scan(ScanPayload(library_id=library_id), context)
    assert isinstance(result, ScanResult)
    return result


async def _movie(sessions: Sessions, library_id: uuid.UUID) -> MediaItem:
    async with sessions() as db:
        return (await db.scalars(select(MediaItem).where(MediaItem.library_id == library_id))).one()


async def _artwork(sessions: Sessions, item_id: uuid.UUID) -> dict[ArtworkKind, ItemArtwork]:
    async with sessions() as db:
        rows = await db.scalars(select(ItemArtwork).where(ItemArtwork.item_id == item_id))
        return {row.kind: row for row in rows}


async def _metadata_jobs(sessions: Sessions) -> list[tuple[str | None, dict[str, object]]]:
    async with sessions() as db:
        jobs = await db.scalars(select(Job).where(Job.type == METADATA.name))
        return [(job.idempotency_key, job.payload) for job in jobs]


def _touch(path: Path, data: bytes, when: int) -> None:
    path.write_bytes(data)
    os.utime(path, (when, when))


async def test_a_scan_keeps_images_next_to_the_files(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    video: Callable[[Path], Path],
    publisher: RecordingPublisher,
) -> None:
    films = media_dir / "Filme"
    folder = films / "Hook (1991)"
    video(folder / "Hook (1991).mp4")
    _touch(folder / "poster.jpg", JPEG, 1_700_000_000)
    _touch(folder / "fanart.png", PNG, 1_700_000_000)
    _touch(folder / "clearlogo.png", b"not an image", 1_700_000_000)
    library_id = await _library(sessions, films)
    # No providers: images next to the files need none.
    local_only = settings.model_copy(update={"metadata_providers": []})

    result = await _scan(sessions, local_only, library_id)
    assert (result.artwork_stored, result.artwork_removed) == (2, 0)
    movie = await _movie(sessions, library_id)
    artwork = await _artwork(sessions, movie.id)
    assert sorted(artwork) == [ArtworkKind.BACKDROP, ArtworkKind.POSTER]
    poster = artwork[ArtworkKind.POSTER]
    assert (poster.source, poster.version, poster.content_type) == (LOCAL_SOURCE, 1, "image/jpeg")
    assert poster.source_url.endswith(":Hook (1991)/poster.jpg")
    assert store.artwork_path(local_only, poster.file_name).read_bytes() == JPEG
    assert artwork[ArtworkKind.BACKDROP].content_type == "image/png"

    # Unchanged files are not copied again.
    publisher.events.clear()
    result = await _scan(sessions, local_only, library_id)
    assert (result.artwork_stored, result.artwork_removed) == (0, 0)
    assert (await _artwork(sessions, movie.id))[ArtworkKind.POSTER].file_name == poster.file_name
    assert [event for event in publisher.events if event.type == ITEMS_CHANGED] == []

    # A new poster is a new version; the old copy goes.
    _touch(folder / "poster.jpg", JPEG + b"new", 1_700_000_100)
    result = await _scan(sessions, local_only, library_id)
    assert result.artwork_stored == 1
    changed = (await _artwork(sessions, movie.id))[ArtworkKind.POSTER]
    assert changed.version == 2
    assert store.artwork_path(local_only, changed.file_name).read_bytes() == JPEG + b"new"
    assert not store.artwork_path(local_only, poster.file_name).exists()
    assert [
        (event.data["change"], event.data["item_ids"])
        for event in publisher.events
        if event.type == ITEMS_CHANGED
    ] == [("updated", [movie.id])]

    # Removed: the image goes; an unmatched movie has no provider image to fetch.
    (folder / "poster.jpg").unlink()
    result = await _scan(sessions, local_only, library_id)
    assert result.artwork_removed == 1
    assert ArtworkKind.POSTER not in await _artwork(sessions, movie.id)
    assert not store.artwork_path(local_only, changed.file_name).exists()
    assert await _metadata_jobs(sessions) == []


async def test_images_outside_the_media_folders_or_too_odd_are_not_used(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    tmp_path: Path,
    video: Callable[[Path], Path],
) -> None:
    films = media_dir / "Filme"
    folder = films / "Hook (1991)"
    video(folder / "Hook (1991).mp4")
    outside = tmp_path / "elsewhere.jpg"
    outside.write_bytes(JPEG)
    (folder / "poster.jpg").symlink_to(outside)
    os.mkfifo(folder / "fanart.jpg")
    (folder / "folder.jpg").mkdir()
    library_id = await _library(sessions, films)

    result = await _scan(sessions, settings, library_id)
    assert result.artwork_stored == 0
    assert await _artwork(sessions, (await _movie(sessions, library_id)).id) == {}


async def test_provider_images_never_replace_local_ones(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    video: Callable[[Path], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider, images = FakeProvider(), FakeImages()

    @asynccontextmanager
    async def open_fake(_: Settings) -> AsyncIterator[matching.Providers]:
        yield matching.Providers([provider], {"tmdb": images})

    monkeypatch.setattr(matching, "open_providers", open_fake)
    films = media_dir / "Filme"
    folder = films / "Hook (1991)"
    video(folder / "Hook (1991).mp4")
    _touch(folder / "poster.jpg", JPEG, 1_700_000_000)
    library_id = await _library(sessions, films)
    await _scan(sessions, settings, library_id)
    movie = await _movie(sessions, library_id)
    async with sessions() as db:
        item = await db.get_one(MediaItem, movie.id)
        item.metadata_state = MetadataState.MATCHED
        item.metadata_provider, item.metadata_provider_id = "tmdb", "879"
        item.metadata_refreshed_at = datetime(2026, 1, 1, tzinfo=UTC)
        await db.commit()
    provider.entries["879"] = hook_details()
    refresh = MetadataPayload(library_id=library_id, item_id=movie.id, refresh=True)

    async def report(value: Progress) -> None:
        del value

    async def run_metadata() -> None:
        context = JobContext(
            job_id=uuid.uuid4(),
            job_type=METADATA.name,
            attempt=1,
            max_attempts=1,
            sessions=sessions,
            _report=report,
            _settings=lambda: settings,
        )
        await matching.run_metadata(refresh, context)

    await run_metadata()
    artwork = await _artwork(sessions, movie.id)
    assert artwork[ArtworkKind.POSTER].source == LOCAL_SOURCE
    assert artwork[ArtworkKind.BACKDROP].source == "tmdb"
    # The provider's poster was not even downloaded.
    assert "https://image.tmdb.org/t/p/w780/hook-en.jpg" not in images.fetched
    assert "https://image.tmdb.org/t/p/w1280/hook-back.jpg" in images.fetched

    # The local poster goes: the scan asks for the provider's images again.
    (folder / "poster.jpg").unlink()
    await _scan(sessions, settings, library_id)
    assert ArtworkKind.POSTER not in await _artwork(sessions, movie.id)
    assert (f"metadata-item:{movie.id}", refresh.model_dump(mode="json")) in (
        await _metadata_jobs(sessions)
    )
    await run_metadata()
    poster = (await _artwork(sessions, movie.id))[ArtworkKind.POSTER]
    assert (poster.source, poster.source_url) == (
        "tmdb",
        "https://image.tmdb.org/t/p/w780/hook-en.jpg",
    )


async def test_a_local_image_stored_meanwhile_stays(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    video: Callable[[Path], Path],
) -> None:
    """The metadata job stores its rows after downloading; a scan may have
    stored a local image of the same kind in between."""
    films = media_dir / "Filme"
    folder = films / "Hook (1991)"
    video(folder / "Hook (1991).mp4")
    _touch(folder / "poster.jpg", JPEG, 1_700_000_000)
    library_id = await _library(sessions, films)
    await _scan(sessions, settings, library_id)
    movie = await _movie(sessions, library_id)
    local = (await _artwork(sessions, movie.id))[ArtworkKind.POSTER]
    downloaded = matching._Stored("tmdb", f"{TMDB}/hook.jpg", "a" * 32 + ".png", "image/png", 32)
    async with sessions() as db:
        replaced = await matching._store_artwork(db, {(movie.id, ArtworkKind.POSTER): downloaded})
        await db.commit()
    assert replaced == []
    kept = (await _artwork(sessions, movie.id))[ArtworkKind.POSTER]
    assert (kept.source, kept.file_name, kept.version) == (LOCAL_SOURCE, local.file_name, 1)


def test_images_kind_mapping_is_complete() -> None:
    """Every kind clients can ask for has local names."""
    files = [PlacedFile("M/M.mkv", uuid.uuid4(), ItemKind.MOVIE)]
    names = ["M/poster.jpg", "M/fanart.jpg", "M/logo.png", "M/thumb.jpg"]
    assert {kind for _, kind in find_local_artwork(files, names)} == set(ArtworkKind)
