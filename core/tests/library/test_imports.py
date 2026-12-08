"""What imports into a library need (Source Manager): find the library of a
folder, and ask for a scan that does not miss files added during one."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.jobs.models import Job, JobState
from framehall.jobs.types import JobContext, Progress
from framehall.library import scan
from framehall.library.jobs import SCAN, ScanPayload, scan_idempotency_key
from framehall.library.models import Library, LibraryKind, LibraryRoot, MediaItem, ScanState
from framehall.library.service import (
    ImportRootError,
    import_library,
    library_for_path,
    request_scan,
)
from tests.library.test_scan import sample as sample

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
def sessions(db_engine: AsyncEngine) -> Sessions:
    return create_sessionmaker(db_engine)


async def _library(sessions: Sessions, name: str, root: Path) -> uuid.UUID:
    """``root`` must exist and be resolved."""
    async with sessions() as db:
        library = Library(name=name, kind=LibraryKind.MOVIES)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str(root)))
        await db.commit()
        return library.id


async def test_the_library_of_a_folder(
    sessions: Sessions, settings: Settings, media_dir: Path, tmp_path: Path
) -> None:
    (media_dir / "Filme").mkdir()
    (media_dir / "Downloads" / "YouTube").mkdir(parents=True)
    films = await _library(sessions, "Filme", media_dir / "Filme")
    downloads = await _library(sessions, "Downloads", media_dir / "Downloads")
    (media_dir / "Elsewhere").mkdir()
    (media_dir / "Shortcut").symlink_to(media_dir / "Downloads" / "YouTube")
    (tmp_path / "outside").mkdir()

    async def owner(path: Path) -> uuid.UUID | None:
        async with sessions() as db:
            library = await library_for_path(db, settings, path)
            return library.id if library else None

    assert await owner(media_dir / "Filme") == films
    assert await owner(media_dir / "Downloads" / "YouTube") == downloads
    assert await owner(media_dir / "Shortcut") == downloads  # resolved first
    assert await owner(media_dir / "Elsewhere") is None
    assert await owner(media_dir / "missing") is None
    assert await owner(tmp_path / "outside") is None
    # A library root outside the media folders (after a configuration change) holds nothing.
    narrowed = settings.model_copy(update={"media_roots": [media_dir / "Filme"]})
    async with sessions() as db:
        assert await library_for_path(db, narrowed, media_dir / "Downloads") is None


async def test_an_import_root_is_exactly_one_library_root(
    sessions: Sessions, settings: Settings, media_dir: Path, tmp_path: Path
) -> None:
    """Security IR-1: imports go only into a folder that is the root of one
    library, inside the media folders, with no link and no overlapping root."""
    for folder in ("Downloads", "Filme/Neu", "Serien", "Inner/Deep", "Loose"):
        (media_dir / folder).mkdir(parents=True)
    downloads = await _library(sessions, "Downloads", media_dir / "Downloads")
    await _library(sessions, "Filme", media_dir / "Filme")
    await _library(sessions, "Neu", media_dir / "Filme" / "Neu")  # inside another root
    await _library(sessions, "Deep", media_dir / "Inner" / "Deep")
    await _library(sessions, "Inner", media_dir / "Inner")  # contains another root
    await _library(sessions, "Media", media_dir)  # the media folder itself
    (media_dir / "Link").symlink_to(media_dir / "Downloads")
    (tmp_path / "outside").mkdir()

    async def reason(path: Path) -> str:
        async with sessions() as db:
            with pytest.raises(ImportRootError) as refused:
                await import_library(db, settings, path)
            assert refused.value.status == 422
            assert refused.value.code == "import_root_invalid"
            return refused.value.reason

    # The media folder holds a library too, so every root overlaps it.
    assert await reason(media_dir / "Downloads") == "overlapping_root"
    async with sessions() as db:
        await db.execute(delete(LibraryRoot).where(LibraryRoot.path == str(media_dir)))
        await db.commit()

    async with sessions() as db:
        library = await import_library(db, settings, media_dir / "Downloads")
        assert library.id == downloads
    assert await reason(media_dir / "Link") == "link"
    assert await reason(media_dir / "Filme" / ".." / "Downloads") == "link"
    assert await reason(Path("Downloads")) == "outside_media_roots"
    assert await reason(media_dir / "Downloads" / "YouTube") == "outside_media_roots"  # missing
    (media_dir / "Downloads" / "YouTube").mkdir()
    assert await reason(media_dir / "Downloads" / "YouTube") == "not_a_library_root"
    assert await reason(media_dir / "Loose") == "not_a_library_root"
    assert await reason(media_dir / "Filme") == "overlapping_root"
    assert await reason(media_dir / "Filme" / "Neu") == "overlapping_root"
    assert await reason(media_dir / "Inner") == "overlapping_root"
    assert await reason(media_dir / "Inner" / "Deep") == "overlapping_root"
    assert await reason(media_dir) == "media_root"
    assert await reason(tmp_path / "outside") == "outside_media_roots"


async def test_a_scan_asked_for_while_one_runs_walks_again(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = media_dir / "Downloads"
    sample("h264_aac_mp4", root / "Alpha (2001).mp4")
    library_id = await _library(sessions, "Downloads", root)
    async with sessions() as db:
        library = await db.get_one(Library, library_id)
        job = await request_scan(db, library)
        await db.commit()
        assert library.scan_state == ScanState.QUEUED
        # The worker claims it.
        await db.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(
                state=JobState.RUNNING,
                lease_owner="test",
                lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
                attempts=1,
            )
        )
        await db.commit()
        job_id = job.id

    walks = 0
    real_scan = scan._scan

    async def scan_and_import(payload: ScanPayload, context: JobContext) -> Any:
        nonlocal walks
        walks += 1
        result = await real_scan(payload, context)
        if walks == 1:
            # An import lands in a folder this scan has already walked.
            sample("h264_aac_mp4", root / "Beta (2002).mp4")
            async with sessions() as db:
                library = await db.get_one(Library, library_id)
                again = await request_scan(db, library)
                await db.commit()
                assert again.id == job_id  # the running scan, not a second one
                assert library.scan_again
        return result

    monkeypatch.setattr(scan, "_scan", scan_and_import)

    async def report(_: Progress) -> None:
        return None

    context = JobContext(
        job_id=job_id,
        job_type=SCAN.name,
        attempt=1,
        max_attempts=3,
        sessions=sessions,
        _report=report,
        _settings=lambda: settings,
    )
    await scan.run_scan(ScanPayload(library_id=library_id), context)
    assert walks == 2
    async with sessions() as db:
        titles = set(
            await db.scalars(select(MediaItem.title).where(MediaItem.library_id == library_id))
        )
        library = await db.get_one(Library, library_id)
        assert titles == {"Alpha", "Beta"}
        assert library.scan_again is False
        assert library.scan_state == ScanState.IDLE
        jobs = list(
            await db.scalars(
                select(Job).where(Job.idempotency_key == scan_idempotency_key(library_id))
            )
        )
        assert [job.id for job in jobs] == [job_id]
