"""The transcode worker's stream jobs: runs that fail or are replaced, and the sweep."""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, select, update

from framehall.config import Settings
from framehall.jobs.models import Job, JobState
from framehall.jobs.service import enqueue
from framehall.jobs.types import PermanentJobError
from framehall.library.models import MediaVersion
from framehall.media import MAX_RUNS, MediaError, PieceKind, StreamLayout
from framehall.media.streaming import jobs as stream_jobs
from framehall.media.streaming.jobs import (
    STREAM,
    SWEEP,
    StreamPayload,
    SweepPayload,
    SweepResult,
    make_room,
    prepare_stream_directory,
    remove_ended_streams,
)
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from tests.media.streaming.conftest import (
    Films,
    run_stream_job,
    select_profile,
    session_row,
    start_session,
)
from tests.playback.conftest import Sessions, run_job


async def _transcode_session(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> tuple[str, uuid.UUID]:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.hevc))
    assert (body["mode"], body["delivery"]) == ("transcode", "hls")
    row = await session_row(sessions, body["id"])
    assert row.transcode_job_id is not None
    return body["id"], row.transcode_job_id


async def test_a_failed_run_ends_the_session(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    session_id, job_id = await _transcode_session(client, viewer, films, sessions, settings)
    (films.root / "Hevc (2003)" / "Hevc (2003).mkv").unlink()
    with pytest.raises(PermanentJobError) as caught:
        await run_stream_job(sessions, settings, job_id)
    assert caught.value.message == "The stream could not be converted."
    row = await session_row(sessions, session_id)
    assert (row.state, row.ended_reason) == (PlaybackState.ENDED, EndedReason.FAILED)
    assert row.error_code == caught.value.code
    assert caught.value.code.startswith("media_")


async def test_a_run_outside_the_media_folders_is_refused(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    tmp_path: Path,
) -> None:
    session_id, job_id = await _transcode_session(client, viewer, films, sessions, settings)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    moved = settings.model_copy(update={"media_roots": [elsewhere]})
    with pytest.raises(PermanentJobError) as caught:
        await run_stream_job(sessions, moved, job_id)
    assert caught.value.code == "media_root_unavailable"
    row = await session_row(sessions, session_id)
    assert (row.ended_reason, row.error_code) == (EndedReason.FAILED, "media_root_unavailable")


async def test_runs_of_ended_replaced_or_changed_sessions_do_nothing(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    session_id, job_id = await _transcode_session(client, viewer, films, sessions, settings)
    # A run the session no longer points at (replaced by a seek).
    async with sessions() as db:
        other = await enqueue(db, STREAM, StreamPayload(session_id=uuid.UUID(session_id), piece=0))
        await db.commit()
    assert (await run_stream_job(sessions, settings, other.id)).skipped == "superseded"

    # The file changed since the session started.
    async with sessions() as db:
        row = await db.get_one(PlaybackSession, uuid.UUID(session_id))
        await db.execute(
            update(MediaVersion)
            .where(MediaVersion.id == row.version_id)
            .values(mtime_ns=MediaVersion.mtime_ns + 1)
        )
        await db.commit()
    assert (await run_stream_job(sessions, settings, job_id)).skipped == "file_changed"
    row = await session_row(sessions, session_id)
    assert row.ended_reason == EndedReason.FILE_CHANGED

    # The session ended: nothing runs.
    async with sessions() as db:
        late = await enqueue(db, STREAM, StreamPayload(session_id=uuid.UUID(session_id), piece=0))
        await db.commit()
    assert (await run_stream_job(sessions, settings, late.id)).skipped == "session_ended"
    stream = Path(settings.data_dir) / "transcode" / session_id
    assert not stream.exists()


async def test_starting_a_session_queues_the_sweep(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await _transcode_session(client, viewer, films, sessions, settings)
    await start_session(client, viewer, sessions, settings, item_id=str(films.hevc))
    async with sessions() as db:
        sweeps = list(await db.scalars(select(Job).where(Job.type == SWEEP.name)))
    # One per minute: both starts share it (two if a minute ended in between).
    assert 1 <= len(sweeps) <= 2
    sweep = sweeps[0]
    assert (sweep.queue, sweep.state) == ("transcode", JobState.QUEUED)
    assert sweep.idempotency_key is not None
    assert sweep.idempotency_key.startswith("stream-sweep:")
    assert sweep.run_after > datetime.now(UTC) + timedelta(seconds=30)


def _old(path: Path) -> None:
    moment = time.time() - 600
    os.utime(path, (moment, moment), follow_symlinks=False)


async def test_the_sweep_ends_stale_sessions_and_removes_their_streams(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    tmp_path: Path,
) -> None:
    live_id, _ = await _transcode_session(client, viewer, films, sessions, settings)
    idle = await start_session(client, viewer, sessions, settings, item_id=str(films.hevc))
    async with sessions() as db:
        await db.execute(
            update(PlaybackSession)
            .where(PlaybackSession.id == uuid.UUID(idle["id"]))
            .values(last_request_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await db.commit()

    cache = Path(settings.data_dir) / "transcode"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.m4s").write_bytes(b"keep")
    young = str(uuid.uuid4())
    for name in (live_id, idle["id"], young, "not-a-session"):
        (cache / name / "run_0000").mkdir(parents=True)
        (cache / name / "run_0000" / "gop_000000.m4s").write_bytes(b"piece")
    linked = cache / str(uuid.uuid4())
    linked.symlink_to(outside, target_is_directory=True)
    for name in (live_id, idle["id"], "not-a-session"):
        _old(cache / name)
    _old(linked)

    result = await run_job(sessions, settings, SWEEP, SweepPayload())
    assert result == SweepResult(ended=1, removed=2, live=1)
    assert sorted(path.name for path in cache.iterdir()) == sorted(
        [live_id, young, "not-a-session"]
    )
    assert (outside / "keep.m4s").read_bytes() == b"keep"
    row = await session_row(sessions, idle["id"])
    assert row.ended_reason == EndedReason.IDLE
    # A session is live: the sweep comes again.
    async with sessions() as db:
        queued = await db.scalar(
            select(Job).where(Job.type == SWEEP.name, Job.state == JobState.QUEUED)
        )
    assert queued is not None


def test_removing_streams_without_a_cache(tmp_path: Path) -> None:
    assert remove_ended_streams(tmp_path / "missing", set(), grace=0) == (0, 0)


def test_stream_folders_are_created_without_following_links(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    layout = StreamLayout(cache / "s1", PieceKind.GOP, root=cache)
    prepare_stream_directory(layout)
    prepare_stream_directory(layout)  # already there
    assert (cache / "s1").is_dir()
    (tmp_path / "elsewhere").mkdir()
    (cache / "s2").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    with pytest.raises(MediaError, match="not a directory"):
        prepare_stream_directory(StreamLayout(cache / "s2", PieceKind.GOP, root=cache))
    with pytest.raises(ValueError, match="transcode cache"):
        prepare_stream_directory(StreamLayout(cache / "s1", PieceKind.GOP))


def test_runs_farthest_from_a_seek_make_room(tmp_path: Path) -> None:
    layout = StreamLayout(tmp_path / "stream", PieceKind.GOP, root=tmp_path)
    layout.directory.mkdir()
    runs = [layout.create_run(piece * 10) for piece in range(MAX_RUNS)]
    make_room(layout, 35)
    assert [run.number for run in layout.runs()] == [run.number for run in runs[1:]]
    make_room(layout, 0)  # room already
    assert len(layout.runs()) == MAX_RUNS - 1
    layout.create_run(1)
    make_room(layout, 1)  # the run at 70 is farthest now
    assert 69 not in [run.first for run in layout.runs()]


async def test_a_run_stops_when_its_session_row_is_deleted(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request={"max_height": 72}
    )
    row = await session_row(sessions, body["id"])
    checks = 0
    still_wanted = stream_jobs._still_wanted

    async def delete_then_check(context: Any, session_id: uuid.UUID) -> bool:
        # A deleted account removes the row by cascade, without cancelling the run.
        nonlocal checks
        checks += 1
        async with sessions() as db:
            await db.execute(delete(PlaybackSession).where(PlaybackSession.id == session_id))
            await db.commit()
        return await still_wanted(context, session_id)

    monkeypatch.setattr(stream_jobs, "SESSION_CHECK_SECONDS", 0.0)
    monkeypatch.setattr(stream_jobs, "_still_wanted", delete_then_check)
    assert row.transcode_job_id is not None
    result = await run_stream_job(sessions, settings, row.transcode_job_id)
    assert result.skipped == "session_ended"
    assert checks == 1
    layout = StreamLayout(Path(settings.data_dir) / "transcode" / body["id"], PieceKind.SEGMENT)
    [run] = layout.runs()
    written = layout.last_piece(run, 6)
    assert written is None or written < 5  # stopped before the end


async def _claim(sessions: Sessions, job_id: uuid.UUID) -> None:
    """What a worker does when it takes a job: running, with a lease."""
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job_id, Job.state == JobState.QUEUED)
            .values(
                state=JobState.RUNNING,
                attempts=1,
                lease_owner="test-worker",
                lease_expires_at=datetime.now(UTC) + timedelta(minutes=1),
                started_at=datetime.now(UTC),
            )
        )
        await db.commit()


async def _running_runs(sessions: Sessions, session_id: str) -> list[Job]:
    async with sessions() as db:
        return list(
            await db.scalars(
                select(Job).where(
                    Job.type == STREAM.name,
                    Job.state == JobState.RUNNING,
                    Job.payload["session_id"].astext == session_id,
                )
            )
        )


async def test_seeking_never_holds_more_than_two_running_runs(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    """Security SR-1: a replaced run keeps its worker slot until it stops; a
    session starts no further run until then."""
    session_id, first = await _transcode_session(client, viewer, films, sessions, settings)
    await _claim(sessions, first)
    refused = 0
    for seek in range(10):
        piece = (seek % 5) + 1  # a different segment every time
        async with sessions() as db:
            try:
                job_id = await stream_jobs.request_run(db, uuid.UUID(session_id), piece)
            except stream_jobs.RunStoppingError:
                await db.rollback()
                refused += 1
                job_id = None
            else:
                await db.commit()
        if job_id is not None:
            await _claim(sessions, job_id)  # a worker slot is free at once
        running = await _running_runs(sessions, session_id)
        assert len(running) <= 2, seek
        if job_id is None:
            # The replaced run notices at its next check and stops.
            stopping = [job for job in running if job.interruption is not None]
            assert len(stopping) == 1
            async with sessions() as db:
                await db.execute(
                    update(Job)
                    .where(Job.id == stopping[0].id)
                    .values(
                        state=JobState.SUCCEEDED,
                        lease_owner=None,
                        lease_expires_at=None,
                        interruption=None,
                        finished_at=datetime.now(UTC),
                    )
                )
                await db.commit()
    # Every second seek found the previous run still stopping.
    assert refused == 5
    row = await session_row(sessions, session_id)
    current = await _running_runs(sessions, session_id)
    assert row.transcode_job_id in {job.id for job in current}
