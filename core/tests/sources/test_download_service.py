"""Download manager service: creating, starting, pausing, cancelling and
recovering downloads in PostgreSQL."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from framehall.jobs.models import Job, JobState
from framehall.library.jobs import SCAN
from framehall.library.models import Library, ScanState
from framehall.sources import DownloadNotPermittedError, RightsBasis
from framehall.sources.downloads.jobtypes import CLEANUP, DOWNLOAD, TICK
from framehall.sources.downloads.model import DownloadState, Priority
from framehall.sources.downloads.service import (
    NewDownload,
    cancel_download,
    create_download,
    dispatch,
    observe_import_root,
    pause_download,
    request_scan,
    resume_download,
    retry_download,
)
from framehall.sources.downloads.storage import StorageStatus
from framehall.sources.errors import DestinationError, DownloadExistsError, DownloadStateError
from framehall.sources.tables import SourceDownload, SourceImportRoot, target_key
from tests.conftest import SettingsFactory
from tests.sources.conftest import FakeResolver
from tests.sources.download_env import FILM_URL, OTHER_URL, DownloadEnv, Sessions, make_env

ALLOWED = RightsBasis.RIGHTS_HOLDER


@pytest.fixture
async def env(
    make_settings: SettingsFactory, sessions: Sessions, resolver: FakeResolver, tmp_path: Path
) -> DownloadEnv:
    settings = make_settings(media_roots=[tmp_path / "media"])
    return await make_env(settings, sessions, resolver, tmp_path)


def _claimed() -> dict[str, object]:
    """Columns of a job a worker has claimed."""
    return {
        "state": JobState.RUNNING,
        "lease_owner": "test-worker",
        "lease_expires_at": func.now() + timedelta(minutes=1),
        "attempts": 1,
    }


async def _create(env: DownloadEnv, url: str = FILM_URL, **kwargs: object) -> SourceDownload:
    async with env.sessions() as db:
        request = NewDownload(url=url, rights_basis=kwargs.pop("rights_basis", ALLOWED), **kwargs)  # type: ignore[arg-type]
        row = await create_download(
            db, env.registry, env.settings, env.config, request, user_id=None
        )
        await db.commit()
        return row


async def _jobs(env: DownloadEnv, job_type: str) -> list[Job]:
    async with env.sessions() as db:
        return list(await db.scalars(select(Job).where(Job.type == job_type).order_by(Job.id)))


async def _row(env: DownloadEnv, download_id: uuid.UUID) -> SourceDownload:
    async with env.sessions() as db:
        row = await db.get(SourceDownload, download_id)
        assert row is not None
        return row


async def test_a_new_download_starts_at_once(env: DownloadEnv) -> None:
    row = await _create(env)
    assert row.state == DownloadState.RUNNING
    assert row.attempts == 1
    assert row.title == "Heat (1995)"
    assert row.target_stem == "Heat (1995) [https___videos.example.com_films_Heat%20(1995).mp4]"
    assert row.destination_root == str(env.downloads)
    assert row.library_id is None
    assert row.target_key == target_key("direct-url", FILM_URL, str(env.downloads))
    assert row.rights_basis == ALLOWED
    assert row.rights_recorded_at is not None
    assert row.deadline_at is not None
    assert row.started_at is not None
    assert row.deadline_at - row.started_at == timedelta(hours=6)
    (job,) = await _jobs(env, DOWNLOAD.name)
    assert job.id == row.job_id
    assert job.queue == "sources"
    assert job.payload == {"download_id": str(row.id)}
    (tick,) = await _jobs(env, TICK.name)
    assert tick.state == JobState.QUEUED


async def test_the_template_decides_the_file_name(env: DownloadEnv) -> None:
    row = await _create(env, filename_template="Direkt/{title}")
    assert row.target_stem == "Direkt/Heat (1995)"


async def test_the_download_permission_is_checked_first(env: DownloadEnv) -> None:
    with pytest.raises(DownloadNotPermittedError, match="rights_basis_required"):
        await _create(env, rights_basis=None)
    async with env.sessions() as db:
        assert list(await db.scalars(select(SourceDownload))) == []


async def test_one_unfinished_download_per_item_and_destination(env: DownloadEnv) -> None:
    await env.add_library(env.import_root)
    await _create(env)
    with pytest.raises(DownloadExistsError):
        await _create(env)
    imported = await _create(env, destination=env.import_root)
    assert imported.library_id is not None
    assert imported.destination_root == str(env.import_root)


@pytest.mark.parametrize(
    ("destination", "reason"),
    [("/etc", "not_configured"), ("relative", "not_configured"), (None, "no_library")],
)
async def test_destinations_are_checked(
    env: DownloadEnv, destination: str | None, reason: str
) -> None:
    target = Path(destination) if destination is not None else env.import_root
    with pytest.raises(DestinationError) as caught:
        await _create(env, destination=target)
    assert caught.value.reason == reason


async def test_limits_hold_back_downloads(env: DownloadEnv) -> None:
    rows = [
        await _create(env, url=f"https://videos.example.com/films/{number}.mp4")
        for number in range(1, 5)
    ]
    states = [row.state for row in rows]
    # Two per provider by default.
    assert states == [DownloadState.RUNNING] * 2 + [DownloadState.QUEUED] * 2
    assert len(await _jobs(env, DOWNLOAD.name)) == 2
    # The first finishes; dispatch then starts the next in line.
    async with env.sessions() as db:
        await db.execute(
            update(SourceDownload)
            .where(SourceDownload.id == rows[0].id)
            .values(state=DownloadState.SUCCEEDED, deadline_at=None)
        )
        await dispatch(db, env.config)
        await db.commit()
    assert (await _row(env, rows[2].id)).state == DownloadState.RUNNING
    assert (await _row(env, rows[3].id)).state == DownloadState.QUEUED


async def test_priority_goes_first(env: DownloadEnv) -> None:
    for number in (1, 2):
        await _create(env, url=f"https://videos.example.com/films/{number}.mp4")
    low = await _create(env, url="https://videos.example.com/films/3.mp4", priority=Priority.LOW)
    high = await _create(env, url="https://videos.example.com/films/4.mp4", priority=Priority.HIGH)
    async with env.sessions() as db:
        await db.execute(
            update(SourceDownload)
            .where(SourceDownload.state == DownloadState.RUNNING)
            .values(state=DownloadState.SUCCEEDED, deadline_at=None)
        )
        await dispatch(db, env.config)
        await db.commit()
    assert (await _row(env, high.id)).state == DownloadState.RUNNING
    assert (await _row(env, low.id)).state == DownloadState.RUNNING


async def test_free_space_holds_back_downloads(env: DownloadEnv) -> None:
    env.config = env.config.model_copy(update={"min_free_gib": 100_000})
    row = await _create(env, url=OTHER_URL)
    assert row.state == DownloadState.QUEUED
    assert row.expected_bytes == 5000
    roomy = StorageStatus(total_bytes=10**15, free_bytes=10**15)
    async with env.sessions() as db:
        plan = await dispatch(db, env.config, storage=lambda _root: roomy)
        await db.commit()
    assert [item.id for item in plan.start] == [str(row.id)]


async def test_pause_resume_and_cancel(env: DownloadEnv) -> None:
    row = await _create(env)
    first_job = row.job_id
    async with env.sessions() as db:
        paused = await pause_download(db, env.config, row.id)
        await db.commit()
    assert paused.state == DownloadState.PAUSED
    (job,) = await _jobs(env, DOWNLOAD.name)
    assert job.state == JobState.CANCELLED  # was still waiting: cancelled at once
    async with env.sessions() as db:
        resumed = await resume_download(db, env.config, row.id)
        await db.commit()
    assert resumed.state == DownloadState.RUNNING
    assert resumed.job_id != first_job
    async with env.sessions() as db:
        cancelled = await cancel_download(db, env.config, row.id)
        await db.commit()
    assert cancelled.state == DownloadState.CANCELLED
    (cleanup,) = await _jobs(env, CLEANUP.name)
    assert cleanup.payload == {"download_id": str(row.id)}
    async with env.sessions() as db:
        with pytest.raises(DownloadStateError):
            await pause_download(db, env.config, row.id)


async def test_a_running_attempt_is_asked_to_stop(env: DownloadEnv) -> None:
    row = await _create(env)
    async with env.sessions() as db:
        # A worker has claimed the job.
        await db.execute(update(Job).where(Job.id == row.job_id).values(**_claimed()))
        await db.commit()
    async with env.sessions() as db:
        await pause_download(db, env.config, row.id)
        await db.commit()
    (job,) = await _jobs(env, DOWNLOAD.name)
    assert job.state == JobState.RUNNING
    assert job.interruption == "cancel"


async def test_retry_now_and_the_retry_limit(env: DownloadEnv) -> None:
    row = await _create(env)
    async with env.sessions() as db:
        await cancel_download(db, env.config, row.id)
        await db.commit()
    async with env.sessions() as db:
        retried = await retry_download(db, env.config, row.id)
        await db.commit()
    assert retried.state == DownloadState.RUNNING
    assert retried.failures == 0
    # A second download of the same item was created meanwhile: no retry.
    async with env.sessions() as db:
        await cancel_download(db, env.config, row.id)
        await db.commit()
    await _create(env)
    async with env.sessions() as db:
        with pytest.raises(DownloadExistsError):
            await retry_download(db, env.config, row.id)


async def test_a_lost_attempt_goes_back_to_the_queue(env: DownloadEnv) -> None:
    row = await _create(env)
    async with env.sessions() as db:
        # The worker crashed: the job framework failed the one-attempt job.
        await db.execute(
            update(Job)
            .where(Job.id == row.job_id)
            .values(state=JobState.FAILED, finished_at=Job.created_at)
        )
        await dispatch(db, env.config)
        await db.commit()
    recovered = await _row(env, row.id)
    assert recovered.state == DownloadState.RUNNING  # interrupted, then started again
    assert recovered.attempts == 2
    assert recovered.failures == 1
    assert recovered.failure_code == "download_interrupted"
    assert recovered.job_id != row.job_id


async def test_an_overdue_attempt_fails(env: DownloadEnv) -> None:
    row = await _create(env)
    async with env.sessions() as db:
        await db.execute(update(Job).where(Job.id == row.job_id).values(**_claimed()))
        await db.execute(
            update(SourceDownload)
            .where(SourceDownload.id == row.id)
            .values(
                started_at=SourceDownload.started_at - timedelta(hours=7),
                deadline_at=SourceDownload.deadline_at - timedelta(hours=7),
            )
        )
        await dispatch(db, env.config)
        await db.commit()
    expired = await _row(env, row.id)
    assert expired.state == DownloadState.FAILED
    assert (expired.failure_code, expired.failure_reason) == ("download_aborted", "time_limit")
    (job,) = await _jobs(env, DOWNLOAD.name)
    assert job.interruption == "cancel"


async def test_one_tick_waits_while_downloads_are_unfinished(env: DownloadEnv) -> None:
    for number in (1, 2, 3):
        await _create(env, url=f"https://videos.example.com/films/{number}.mp4")
    ticks = await _jobs(env, TICK.name)
    assert len(ticks) == 1
    async with env.sessions() as db:
        await db.execute(
            update(SourceDownload).values(state=DownloadState.CANCELLED, deadline_at=None)
        )
        await db.execute(
            update(Job)
            .where(Job.type == TICK.name)
            .values(state=JobState.SUCCEEDED, finished_at=func.now())
        )
        await dispatch(db, env.config)
        await db.commit()
    assert len(await _jobs(env, TICK.name)) == 1  # nothing unfinished: no new tick


async def test_scans_are_requested_once_per_library(env: DownloadEnv) -> None:
    library_id = await env.add_library(env.import_root)
    async with env.sessions() as db:
        await request_scan(db, library_id)
        await request_scan(db, library_id)
        await db.commit()
    (scan,) = await _jobs(env, SCAN.name)
    assert scan.payload == {"library_id": str(library_id), "full": False}
    async with env.sessions() as db:
        library = await db.get(Library, library_id)
    assert library is not None
    assert (library.scan_state, library.scan_job_id) == (ScanState.QUEUED, scan.id)


async def _import_env(
    make_settings: SettingsFactory,
    sessions: Sessions,
    resolver: FakeResolver,
    tmp_path: Path,
    **values: object,
) -> DownloadEnv:
    settings = make_settings(media_roots=[tmp_path / "media"])
    return await make_env(
        settings, sessions, resolver, tmp_path, configure=lambda config: config.update(values)
    )


@pytest.mark.parametrize(
    ("layout", "reason"),
    [
        ("outside_media", "not_in_media_root"),
        ("media_root_itself", "not_in_media_root"),
        ("downloads_inside", "protected_folder"),
        ("library_above", "overlaps_library"),
        ("library_below", "overlaps_library"),
    ],
)
async def test_import_roots_follow_the_security_rules(
    make_settings: SettingsFactory,
    sessions: Sessions,
    resolver: FakeResolver,
    tmp_path: Path,
    layout: str,
    reason: str,
) -> None:
    """IR-1: an import root is one library's root strictly inside a media root,
    overlapping no other library and none of FRAMEHALL's own folders."""
    media = tmp_path / "media"
    root = {
        "outside_media": tmp_path / "elsewhere",
        "media_root_itself": media,
    }.get(layout, media / "Downloads")
    root.mkdir(parents=True, exist_ok=True)
    values: dict[str, object] = {"import_roots": [root]}
    if layout == "downloads_inside":
        values["downloads_dir"] = root / "incoming"
    env = await _import_env(make_settings, sessions, resolver, tmp_path, **values)
    await env.add_library(root)
    if layout == "library_above":
        await env.add_library(media)
    if layout == "library_below":
        await env.add_library(root / "Films")
    with pytest.raises(DestinationError) as caught:
        await _create(env, destination=root)
    assert caught.value.reason == reason
    async with env.sessions() as db:
        assert list(await db.scalars(select(SourceDownload))) == []


async def test_core_records_the_import_root_it_sees(env: DownloadEnv) -> None:
    """IR-10: Core records the device and inode of the import root's real folder."""
    await env.add_library(env.import_root)
    await _create(env, destination=env.import_root)
    info = env.import_root.stat()
    async with env.sessions() as db:
        (record,) = await db.scalars(select(SourceImportRoot))
    assert record.path == str(env.import_root)
    assert (int(record.device), int(record.inode)) == (info.st_dev, info.st_ino)


async def test_an_import_root_replaced_by_a_link_is_refused(
    make_settings: SettingsFactory, sessions: Sessions, resolver: FakeResolver, tmp_path: Path
) -> None:
    """IR-1 and IR-10: Docker would mount the link's target into the downloader."""
    elsewhere = tmp_path / "media" / "Elsewhere"
    elsewhere.mkdir(parents=True)
    root = tmp_path / "media" / "Downloads"
    root.symlink_to(elsewhere, target_is_directory=True)
    env = await _import_env(make_settings, sessions, resolver, tmp_path, import_roots=[root])
    await env.add_library(root)
    with pytest.raises(DestinationError) as caught:
        await _create(env, destination=root)
    assert caught.value.reason == "unsafe_path"
    async with env.sessions() as db:
        assert list(await db.scalars(select(SourceImportRoot))) == []
        assert list(await db.scalars(select(SourceDownload))) == []


def test_core_observes_only_a_real_folder(tmp_path: Path) -> None:
    """IR-10: what Core records must be the folder itself, never a link's target."""
    real = tmp_path / "media" / "Downloads"
    real.mkdir(parents=True)
    info = real.stat()
    assert observe_import_root(real) == (info.st_dev, info.st_ino)
    link = tmp_path / "media" / "Linked"
    link.symlink_to(real, target_is_directory=True)
    inside_link = tmp_path / "Inside"
    inside_link.symlink_to(tmp_path / "media", target_is_directory=True)
    for path, reason in [
        (link, "unsafe_path"),
        (inside_link / "Downloads", "unsafe_path"),
        (tmp_path / "media" / "missing", "unavailable"),
    ]:
        with pytest.raises(DestinationError) as caught:
            observe_import_root(path)
        assert caught.value.reason == reason
