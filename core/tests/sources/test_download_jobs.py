"""Download attempts, ticks and cleanup as jobs (``framehall.sources.jobs``),
against real PostgreSQL, real files and FFprobe, with the internet faked."""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from framehall.db.session import create_sessionmaker
from framehall.jobs.models import Job, JobState
from framehall.jobs.types import JobError
from framehall.jobs.worker import Worker, WorkerConfig
from framehall.library.jobs import SCAN
from framehall.library.models import Library, LibraryRoot, ScanState
from framehall.sources import RightsBasis
from framehall.sources import jobs as jobs_module
from framehall.sources.downloads.model import DownloadState
from framehall.sources.downloads.service import (
    NewDownload,
    cancel_download,
    create_download,
    pause_download,
)
from framehall.sources.downloads.storage import GIB, StorageStatus
from framehall.sources.downloads.workdir import STAGING_FOLDER
from framehall.sources.jobs import clean_up, run_attempt
from framehall.sources.provider import DownloadRequest
from framehall.sources.settings import get_sources_settings
from framehall.sources.tables import SourceDownload, SourceImportRoot
from framehall.sources.transfer import DownloadOutcome, ProgressCallback
from tests.conftest import SettingsFactory
from tests.fixtures.media import CATALOG, MediaFixtureCache
from tests.media.conftest import media_cache as media_cache
from tests.media.conftest import media_tools as media_tools
from tests.sources.conftest import FakeResolver
from tests.sources.download_env import (
    FILM_URL,
    DownloadEnv,
    Sessions,
    make_env,
    make_registry,
)
from tests.sources.fake_http import Handler, media_file

REAL_URL = "https://videos.example.com/films/real.mp4"
BROKEN_URL = "https://videos.example.com/films/broken.mp4"
ALLOWED = RightsBasis.RIGHTS_HOLDER


@pytest.fixture
def film(media_cache: MediaFixtureCache) -> bytes:
    fixture = next(item for item in CATALOG if item.name == "h264_aac_mp4")
    return media_cache.ensure(fixture).read_bytes()


@pytest.fixture
async def env(
    make_settings: SettingsFactory,
    sessions: Sessions,
    resolver: FakeResolver,
    tmp_path: Path,
    film: bytes,
) -> DownloadEnv:
    settings = make_settings(media_roots=[tmp_path / "media"])
    env = await make_env(settings, sessions, resolver, tmp_path)
    env.server.route("videos.example.com", "/films/real.mp4", media_file(film))
    env.server.route("videos.example.com", "/films/broken.mp4", _fails_on_get(film))
    return env


def _fails_on_get(body: bytes) -> Handler:
    """Answers HEAD like a file server and GET with 503 Service Unavailable."""
    serve = media_file(body)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(503)
        return serve(request)

    return handler


async def _create(
    env: DownloadEnv, url: str = REAL_URL, destination: Path | None = None
) -> SourceDownload:
    async with env.sessions() as db:
        request = NewDownload(
            url=url, rights_basis=ALLOWED, destination=destination, filename_template="{title}"
        )
        row = await create_download(
            db, env.registry, env.settings, env.config, request, user_id=None
        )
        await db.commit()
        return row


async def _attempt(env: DownloadEnv, row: SourceDownload) -> SourceDownload:
    assert row.job_id is not None
    await run_attempt(
        row.id,
        env.context(row.job_id),
        registry=env.registry,
        settings=env.settings,
        config=env.config,
    )
    async with env.sessions() as db:
        fresh = await db.get(SourceDownload, row.id)
        assert fresh is not None
        return fresh


def _workdir(root: Path, row: SourceDownload) -> Path:
    return root / STAGING_FOLDER / str(row.id)


async def test_an_attempt_downloads_probes_and_places_the_file(
    env: DownloadEnv, film: bytes
) -> None:
    row = await _create(env)
    done = await _attempt(env, row)
    assert done.state == DownloadState.SUCCEEDED
    assert done.relative_path == "real.mp4"
    assert done.bytes_done == done.bytes_total == len(film)
    placed = env.downloads / "real.mp4"
    assert placed.read_bytes() == film
    assert oct(placed.stat().st_mode & 0o777) == oct(0o640)
    assert not _workdir(env.downloads, row).exists()
    async with env.sessions() as db:
        assert (
            await db.scalar(select(func.count()).select_from(Job).where(Job.type == SCAN.name)) == 0
        )


async def test_an_import_lands_in_the_library_and_is_scanned(env: DownloadEnv, film: bytes) -> None:
    library_id = await env.add_library(env.import_root)
    row = await _create(env, destination=env.import_root)
    done = await _attempt(env, row)
    assert done.state == DownloadState.SUCCEEDED
    assert (env.import_root / "real.mp4").read_bytes() == film
    async with env.sessions() as db:
        (scan,) = await db.scalars(select(Job).where(Job.type == SCAN.name))
    assert scan.payload == {"library_id": str(library_id), "full": False}
    assert scan.queue == "media"


async def test_a_placed_download_is_offered_for_a_language_version_join(
    env: DownloadEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After placing its file the job looks for the other language version
    (docs/sources/LANGUAGE_VERSIONS.md). A join that went wrong keeps the
    work directory: it may hold a file that is not the download's own."""
    calls: list[tuple[uuid.UUID, str]] = []

    async def join(
        _sessions: object,
        _registry: object,
        _config: object,
        download_id: uuid.UUID,
        work: Path,
        _identity: object,
    ) -> bool:
        calls.append((download_id, str(work)))
        return True

    monkeypatch.setattr(jobs_module, "join_language_versions", join)
    row = await _create(env)
    done = await _attempt(env, row)
    assert done.state == DownloadState.SUCCEEDED
    assert [download_id for download_id, _ in calls] == [row.id]
    assert calls[0][1].startswith(f"/proc/{os.getpid()}/fd/")  # the held work directory
    assert _workdir(env.downloads, row).is_dir()


async def test_the_extension_comes_from_the_file(env: DownloadEnv, film: bytes) -> None:
    env.server.route(
        "videos.example.com",
        "/films/trailer.nfo",
        media_file(film, content_type="video/mp4"),
    )
    row = await _create(env, url="https://videos.example.com/films/trailer.nfo")
    done = await _attempt(env, row)
    assert done.relative_path == "trailer.mp4"


async def test_files_that_are_not_media_are_not_imported(env: DownloadEnv) -> None:
    row = await _create(env, url=FILM_URL)  # serves bytes that are not a video
    done = await _attempt(env, row)
    assert done.state == DownloadState.FAILED
    assert done.failure_code == "not_media"
    assert list(env.downloads.iterdir()) == [env.downloads / STAGING_FOLDER]


async def test_server_errors_are_retried_later(env: DownloadEnv) -> None:
    row = await _create(env, url=BROKEN_URL)
    done = await _attempt(env, row)
    assert done.state == DownloadState.RETRY_SCHEDULED
    assert (done.failure_code, done.failure_reason) == ("fetch_failed", "http_503")
    assert done.failure_retryable
    assert done.next_attempt_at is not None


async def test_a_full_disk_means_a_retry(env: DownloadEnv) -> None:
    row = await _create(env)
    env.config = env.config.model_copy(update={"min_free_gib": 100_000})
    done = await _attempt(env, row)
    assert done.state == DownloadState.RETRY_SCHEDULED
    assert (done.failure_code, done.failure_reason) == ("storage_full", "insufficient_space")
    assert not [
        request
        for request in env.server.seen
        if request.path.endswith("real.mp4") and request.method == "GET"
    ]


async def test_a_finished_file_from_an_earlier_attempt_is_used(
    env: DownloadEnv, film: bytes
) -> None:
    row = await _create(env)
    seen_before = len(env.server.seen)
    workdir = _workdir(env.downloads, row)
    workdir.mkdir(parents=True, mode=0o700)
    workdir.parent.chmod(0o700)
    (workdir / "real.mp4").write_bytes(film)
    done = await _attempt(env, row)
    assert done.state == DownloadState.SUCCEEDED
    assert len(env.server.seen) == seen_before
    assert (env.downloads / "real.mp4").read_bytes() == film


async def test_a_planted_link_fails_the_attempt(env: DownloadEnv, tmp_path: Path) -> None:
    """DJ-1: a partial file that is a link to another file is never resumed."""
    row = await _create(env)
    victim = tmp_path / "imported-earlier.mp4"
    victim.write_bytes(b"keep me")
    workdir = _workdir(env.downloads, row)
    workdir.mkdir(parents=True, mode=0o700)
    workdir.parent.chmod(0o700)
    (workdir / "real.mp4.part").symlink_to(victim)
    done = await _attempt(env, row)
    assert done.state == DownloadState.FAILED
    assert (done.failure_code, done.failure_reason) == ("invalid_destination", "unsafe_path")
    assert victim.read_bytes() == b"keep me"
    assert (workdir / "real.mp4.part").is_symlink()


async def test_the_destination_is_checked_again(env: DownloadEnv) -> None:
    await env.add_library(env.import_root)
    row = await _create(env, destination=env.import_root)
    async with env.sessions() as db:
        await db.execute(delete(LibraryRoot))
        await db.commit()
    done = await _attempt(env, row)
    assert done.state == DownloadState.FAILED
    assert (done.failure_code, done.failure_reason) == ("invalid_destination", "no_library")
    assert not (env.import_root / "real.mp4").exists()


async def test_a_provider_disabled_after_the_request_stops_the_download(
    env: DownloadEnv,
) -> None:
    row = await _create(env)
    await env.registry.disable("direct-url")
    done = await _attempt(env, row)
    assert done.state == DownloadState.FAILED
    assert (done.failure_code, done.failure_retryable) == ("provider_disabled", False)
    assert not (env.downloads / "real.mp4").exists()


@pytest.mark.parametrize("change", ["other_folder", "no_record"])
async def test_an_import_root_that_is_not_what_core_sees_is_not_written(
    env: DownloadEnv, change: str
) -> None:
    """IR-10: the downloader's import root must be the folder Core recorded."""
    await env.add_library(env.import_root)
    row = await _create(env, destination=env.import_root)
    async with env.sessions() as db:
        if change == "other_folder":
            await db.execute(update(SourceImportRoot).values(inode=SourceImportRoot.inode + 1))
        else:
            await db.execute(delete(SourceImportRoot))
        await db.commit()
    done = await _attempt(env, row)
    assert done.state == DownloadState.FAILED
    assert (done.failure_code, done.failure_reason) == (
        "invalid_destination",
        "import_root_changed",
    )
    assert not done.failure_retryable
    assert list(env.import_root.iterdir()) == []
    assert not [request for request in env.server.seen if request.method == "GET"]


async def test_an_import_needs_only_the_downloaders_grants(
    env: DownloadEnv, film: bytes, downloader_url: str
) -> None:
    """DL-1: an attempt, its scan request and the next dispatch run as the
    downloader's restricted database role."""
    library_id = await env.add_library(env.import_root)
    row = await _create(env, destination=env.import_root)
    assert row.job_id is not None
    engine = create_async_engine(downloader_url)
    try:
        sessions = create_sessionmaker(engine)
        registry = await make_registry(sessions, env.resolver, env.server)
        await run_attempt(
            row.id,
            env.context(row.job_id, sessions),
            registry=registry,
            settings=env.settings,
            config=env.config,
        )
    finally:
        await engine.dispose()
    async with env.sessions() as db:
        done = await db.get_one(SourceDownload, row.id)
        library = await db.get_one(Library, library_id)
    assert done.state == DownloadState.SUCCEEDED, done.failure_code
    assert (env.import_root / "real.mp4").read_bytes() == film
    assert library.scan_state == ScanState.QUEUED


async def test_a_staging_folder_swapped_during_the_attempt_fails_closed(
    env: DownloadEnv, film: bytes, tmp_path: Path
) -> None:
    """DJ-7: the owner of the root renames the staging folder and puts a link in
    its place while the download runs. Nothing reaches the library."""
    await env.add_library(env.import_root)
    row = await _create(env, destination=env.import_root)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / str(row.id)).mkdir(parents=True, mode=0o700)
    staging = env.import_root / STAGING_FOLDER
    serve = media_file(film)

    def swap_then_serve(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD" and not staging.is_symlink():
            staging.rename(env.import_root / "moved")
            staging.symlink_to(elsewhere, target_is_directory=True)
        return serve(request)

    env.server.route("videos.example.com", "/films/real.mp4", swap_then_serve)
    done = await _attempt(env, row)
    assert done.state == DownloadState.FAILED
    assert (done.failure_code, done.failure_reason) == ("invalid_destination", "unsafe_path")
    assert sorted(path.name for path in env.import_root.iterdir()) == [STAGING_FOLDER, "moved"]


@pytest.mark.parametrize(
    ("imported", "reason"), [(True, "import_root_changed"), (False, "unsafe_path")]
)
async def test_a_root_replaced_during_the_attempt_cannot_redirect_writes(
    env: DownloadEnv, film: bytes, tmp_path: Path, imported: bool, reason: str
) -> None:
    """DJ-7c: someone who may rename the root (its parent folder is theirs)
    swaps it for a folder whose staging folder is a link while the download
    runs. The provider writes through the work directory the attempt holds
    open, so nothing lands elsewhere, and placing fails closed."""
    root = env.import_root if imported else env.downloads
    if imported:
        await env.add_library(env.import_root)
    row = await _create(env, destination=env.import_root if imported else None)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / str(row.id)).mkdir(parents=True, mode=0o700)
    moved = root.with_name("moved")
    serve = media_file(film)

    def replace_root_then_serve(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD" and not moved.exists():
            root.rename(moved)
            root.mkdir()
            (root / STAGING_FOLDER).symlink_to(elsewhere, target_is_directory=True)
        return serve(request)

    env.server.route("videos.example.com", "/films/real.mp4", replace_root_then_serve)
    done = await _attempt(env, row)
    assert done.state == DownloadState.FAILED
    assert (done.failure_code, done.failure_reason) == ("invalid_destination", reason)
    assert os.listdir(elsewhere / str(row.id)) == []
    assert (_workdir(moved, row) / "real.mp4").read_bytes() == film
    assert os.listdir(root) == [STAGING_FOLDER]


async def test_a_job_whose_attempt_was_paused_does_nothing(env: DownloadEnv) -> None:
    row = await _create(env)
    async with env.sessions() as db:
        await pause_download(db, env.config, row.id)
        await db.commit()
    done = await _attempt(env, row)
    assert done.state == DownloadState.PAUSED
    assert not _workdir(env.downloads, row).exists()


async def test_cancellation_leaves_the_row_and_the_partial_files(
    env: DownloadEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()

    async def hanging(
        request: DownloadRequest, directory: Path, *, progress: ProgressCallback | None = None
    ) -> DownloadOutcome:
        (directory / "real.mp4.part").write_bytes(b"half")
        started.set()
        await asyncio.Event().wait()
        raise AssertionError  # pragma: no cover

    monkeypatch.setattr(env.registry.get("direct-url"), "fetch", hanging)
    row = await _create(env)
    task = asyncio.create_task(_attempt(env, row))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with env.sessions() as db:
        current = await db.get(SourceDownload, row.id)
    assert current is not None
    assert current.state == DownloadState.RUNNING  # a stopping worker requeues the job
    assert (_workdir(env.downloads, row) / "real.mp4.part").read_bytes() == b"half"


async def test_an_interrupted_attempt_keeps_its_folder_while_its_thread_runs(
    env: DownloadEnv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """DJ-7d: asyncio cannot stop a provider's thread. If the work directory's
    descriptor were closed at once, its number could name another folder by
    the time the thread writes through ``/proc/<pid>/fd/<n>``."""
    started, release, written = threading.Event(), threading.Event(), threading.Event()

    def late_write(directory: Path) -> None:
        started.set()
        release.wait(5)
        (directory / "late.mp4.part").write_bytes(b"late")
        written.set()

    async def lingering(
        request: DownloadRequest, directory: Path, *, progress: ProgressCallback | None = None
    ) -> DownloadOutcome:
        await asyncio.to_thread(late_write, directory)
        raise AssertionError  # pragma: no cover

    monkeypatch.setattr(env.registry.get("direct-url"), "fetch", lingering)
    row = await _create(env)
    task = asyncio.create_task(_attempt(env, row))
    assert await asyncio.to_thread(started.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    other = tmp_path / "other"
    other.mkdir()
    fd = os.open(other, os.O_RDONLY | os.O_DIRECTORY)  # takes the lowest free number
    try:
        release.set()
        assert await asyncio.to_thread(written.wait, 5)
    finally:
        os.close(fd)
    assert os.listdir(other) == []
    assert (_workdir(env.downloads, row) / "late.mp4.part").read_bytes() == b"late"


async def test_the_next_attempt_waits_until_the_interrupted_one_lets_go(
    env: DownloadEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DJ-7e: a resumed download starts only once the interrupted attempt,
    whose thread may still write into the same work directory, closed it."""
    monkeypatch.setattr("framehall.sources.jobs.HOLD_AFTER_INTERRUPTION", 0.3)
    monkeypatch.setattr("framehall.sources.jobs.LINGER_POLL", 0.02)
    started = asyncio.Event()
    lingering_at_start: list[bool] = []
    row = await _create(env)

    async def fetch(
        request: DownloadRequest, directory: Path, *, progress: ProgressCallback | None = None
    ) -> DownloadOutcome:
        lingering_at_start.append(row.id in jobs_module._lingering)
        if len(lingering_at_start) == 1:
            started.set()
            await asyncio.Event().wait()
        raise OSError(5, "boom")

    monkeypatch.setattr(env.registry.get("direct-url"), "fetch", fetch)
    task = asyncio.create_task(_attempt(env, row))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert row.id in jobs_module._lingering
    done = await _attempt(env, row)  # the job runs again, as after a worker stopped
    assert lingering_at_start == [False, False]
    assert done.failure_reason == "eio"
    assert row.id not in jobs_module._lingering


class _Timer:
    """Stands in for ``threading.Timer``: the test runs the function itself."""

    started: ClassVar[list[_Timer]] = []

    def __init__(self, interval: float, function: Callable[[], None]) -> None:
        self.function = function
        self.daemon = False

    def start(self) -> None:
        _Timer.started.append(self)


def test_a_download_lingers_until_each_interrupted_attempt_lets_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LW-2: two interrupted attempts of one download are counted, and a
    folder that fails to close still ends the wait."""
    monkeypatch.setattr("framehall.sources.jobs.threading.Timer", _Timer)
    monkeypatch.setattr(_Timer, "started", [])
    download_id = uuid.uuid4()
    first, second = ExitStack(), ExitStack()
    closed: list[str] = []
    first.callback(closed.append, "first")

    def fail() -> None:
        raise OSError(9, "bad file descriptor")

    second.callback(fail)
    jobs_module._close_later(first, download_id)
    jobs_module._close_later(second, download_id)
    first_timer, second_timer = _Timer.started
    assert first_timer.daemon
    first_timer.function()
    assert closed == ["first"]
    assert download_id in jobs_module._lingering
    with pytest.raises(OSError, match="bad file descriptor"):
        second_timer.function()
    assert download_id not in jobs_module._lingering


async def test_progress_is_written_while_downloading(
    env: DownloadEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("framehall.sources.jobs.PROGRESS_INTERVAL", 0.01)
    release = asyncio.Event()
    seen: list[int] = []

    async def slow(
        request: DownloadRequest, directory: Path, *, progress: ProgressCallback | None = None
    ) -> DownloadOutcome:
        assert progress is not None
        progress(4096, 8192)
        await release.wait()
        raise OSError(5, "boom")

    monkeypatch.setattr(env.registry.get("direct-url"), "fetch", slow)
    row = await _create(env)
    task = asyncio.create_task(_attempt(env, row))
    for _ in range(200):
        async with env.sessions() as db:
            current = await db.get(SourceDownload, row.id)
            assert current is not None
            seen.append(current.bytes_done)
        if current.bytes_done:
            break
        await asyncio.sleep(0.01)
    release.set()
    done = await task
    assert 4096 in seen
    assert env.progress[-1].current == 4096
    assert env.progress[-1].total == 8192
    assert (done.failure_code, done.failure_reason) == ("io_error", "eio")


async def test_a_download_larger_than_announced_stops_at_the_reserve(
    env: DownloadEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MediathekView announced about half the size of a 3sat HD film: once
    more than the announced size was written, the disk could fill up."""
    monkeypatch.setattr("framehall.sources.jobs.PROGRESS_INTERVAL", 0.01)
    env.config = env.config.model_copy(update={"min_free_gib": 1, "min_free_percent": 0})
    reserve = GIB
    free = {"bytes": reserve + 10_000}
    monkeypatch.setattr(
        "framehall.sources.jobs.read_storage",
        lambda root: StorageStatus(total_bytes=100 * GIB, free_bytes=free["bytes"]),
    )
    written: list[int] = []

    async def bigger(
        request: DownloadRequest, directory: Path, *, progress: ProgressCallback | None = None
    ) -> DownloadOutcome:
        assert progress is not None
        for step in range(1, 1000):
            written.append(step * 1000)
            free["bytes"] = reserve + 10_000 - step * 1000  # the reserve is reached at 10 kB
            progress(step * 1000, None)  # no Content-Length: only the announced size
            await asyncio.sleep(0.01)
        raise AssertionError("the download was not stopped")

    monkeypatch.setattr(env.registry.get("direct-url"), "fetch", bigger)
    row = await _create(env)
    async with env.sessions() as db:
        await db.execute(
            update(SourceDownload).where(SourceDownload.id == row.id).values(expected_bytes=2000)
        )
        await db.commit()
    done = await _attempt(env, row)
    assert (done.failure_reason, done.state) == (
        "insufficient_space",
        DownloadState.RETRY_SCHEDULED,
    )
    # Stopped once nothing was left above the reserve, not at the announced 2 kB.
    assert 10_000 <= written[-1] < 100_000


async def test_the_transfers_total_wins_over_the_announced_size(
    env: DownloadEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("framehall.sources.jobs.PROGRESS_INTERVAL", 0.01)
    env.config = env.config.model_copy(update={"min_free_gib": 1, "min_free_percent": 0})
    monkeypatch.setattr(
        "framehall.sources.jobs.read_storage",
        lambda root: StorageStatus(total_bytes=100 * GIB, free_bytes=GIB + 50_000),
    )
    written: list[int] = []

    async def announced_too_small(
        request: DownloadRequest, directory: Path, *, progress: ProgressCallback | None = None
    ) -> DownloadOutcome:
        assert progress is not None
        for step in range(1, 1000):
            written.append(step * 1000)
            progress(step * 1000, 100_000)  # Content-Length: 100 kB, 50 kB above the reserve
            await asyncio.sleep(0.01)
        raise AssertionError("the download was not stopped")

    monkeypatch.setattr(env.registry.get("direct-url"), "fetch", announced_too_small)
    row = await _create(env)
    async with env.sessions() as db:
        await db.execute(
            update(SourceDownload).where(SourceDownload.id == row.id).values(expected_bytes=2000)
        )
        await db.commit()
    done = await _attempt(env, row)
    assert done.failure_reason == "insufficient_space"
    assert written[-1] < 10_000  # stopped at the first check, long before the disk filled


async def test_cleanup_waits_for_the_attempt_then_removes_the_work_directory(
    env: DownloadEnv,
) -> None:
    row = await _create(env)
    assert row.job_id is not None
    async with env.sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == row.job_id)
            .values(
                state=JobState.RUNNING,
                lease_owner="test-worker",
                lease_expires_at=func.now() + timedelta(minutes=1),
                attempts=1,
            )
        )
        await db.commit()
    workdir = _workdir(env.downloads, row)
    workdir.mkdir(parents=True, mode=0o700)
    workdir.parent.chmod(0o700)
    (workdir / "real.mp4.part").write_bytes(b"half")
    async with env.sessions() as db:
        await cancel_download(db, env.config, row.id)
        await db.commit()
    context = env.context(uuid.uuid4())
    with pytest.raises(JobError, match="still stopping"):
        await clean_up(row.id, context, settings=env.settings, config=env.config)
    async with env.sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == row.job_id)
            .values(
                state=JobState.CANCELLED,
                lease_owner=None,
                lease_expires_at=None,
                interruption=None,
                finished_at=func.now(),
            )
        )
        await db.commit()
    await clean_up(row.id, context, settings=env.settings, config=env.config)
    assert not workdir.exists()


async def test_a_worker_runs_a_local_copy_end_to_end(
    env: DownloadEnv,
    sessions: Sessions,
    tmp_path: Path,
    film: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registered handlers, the stored provider settings and a real worker."""
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "Holiday.mp4").write_bytes(film)
    monkeypatch.setenv("FRAMEHALL_SOURCES_DOWNLOADS_DIR", str(env.downloads))
    get_sources_settings.cache_clear()
    try:
        await env.registry.configure("local-directory", {"roots": {"incoming": str(incoming)}})
        await env.registry.enable("local-directory")
        async with sessions() as db:
            request = NewDownload(
                provider_id="local-directory",
                external_id="incoming/Holiday.mp4",
                filename_template="Copies/{title}",
            )
            row = await create_download(
                db, env.registry, env.settings, get_sources_settings(), request, user_id=None
            )
            await db.commit()
        config = WorkerConfig(queues={"sources": 2}, poll_interval=0.05, retention=None)
        await Worker(sessions, config, settings=env.settings, name="test").run(burst=True)
    finally:
        get_sources_settings.cache_clear()
    async with sessions() as db:
        done = await db.get(SourceDownload, row.id)
        assert done is not None
        jobs = list(await db.scalars(select(Job).where(Job.queue == "sources")))
    assert done.state == DownloadState.SUCCEEDED, (done.failure_code, done.failure_reason)
    assert done.relative_path == "Copies/Holiday.mp4"
    assert (env.downloads / "Copies" / "Holiday.mp4").read_bytes() == film
    assert (incoming / "Holiday.mp4").read_bytes() == film  # the source is never changed
    states = {job.type: job.state for job in jobs}
    assert states["sources.download"] == JobState.SUCCEEDED
    assert os.listdir(env.downloads / STAGING_FOLDER) == []
