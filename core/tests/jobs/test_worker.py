"""The job worker: running, retrying, interrupting and limiting jobs (WP-B5)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import defaultdict
from datetime import timedelta

import pytest
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from framehall.api.errors import AppError
from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.jobs import (
    JobContext,
    JobError,
    JobState,
    JobStateConflictError,
    JobType,
    PermanentJobError,
    cancel_job,
    enqueue,
    pause_job,
    resume_job,
    wake_workers,
)
from framehall.jobs.models import Job
from framehall.jobs.service import WAKE_CHANNEL
from framehall.jobs.types import JobTypeRegistry
from framehall.jobs.worker import (
    ERROR_MESSAGE_MAX,
    INTERNAL_ERROR_MESSAGE,
    Worker,
    WorkerConfig,
    describe_failure,
)
from framehall.logging import configure_logging
from framehall.sources.errors import NoProviderForUrlError
from tests.jobs.conftest import (
    Echo,
    Note,
    events,
    fast_config,
    load,
    running,
    transitions,
    wait_for_state,
    wait_until,
)

Sessions = async_sessionmaker[AsyncSession]


class Count(BaseModel):
    count: int


async def _enqueue(
    sessionmaker: Sessions, job_type: JobType[Note], payload: Note | None = None, **options: object
) -> uuid.UUID:
    async with sessionmaker() as db:
        job = await enqueue(db, job_type, payload or Note(), **options)  # type: ignore[arg-type]
        await db.commit()
        return job.id


async def test_a_job_runs_and_keeps_its_result(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    echo = JobType("test.echo", Echo, registry=registry)
    contexts: list[JobContext] = []

    @echo.handler
    async def handle(payload: Echo, context: JobContext) -> Count:
        contexts.append(context)
        return Count(count=len(payload.text))

    async with sessionmaker() as db:
        job = await enqueue(db, echo, Echo(text="four"))
        await db.commit()
    await Worker(sessionmaker, fast_config(), registry=registry, name="w1").run(burst=True)

    stored = await load(sessionmaker, job.id)
    assert stored.state == JobState.SUCCEEDED
    assert stored.result == {"count": 4}
    assert stored.attempts == 1
    assert stored.error is None
    assert stored.lease_owner is None
    assert stored.started_at is not None
    assert stored.finished_at is not None
    assert [context.attempt for context in contexts] == [1]
    assert contexts[0].job_id == job.id
    history = await events(sessionmaker, job.id)
    assert [(event.from_state, event.to_state) for event in history] == [
        (None, JobState.QUEUED),
        (JobState.QUEUED, JobState.RUNNING),
        (JobState.RUNNING, JobState.SUCCEEDED),
    ]
    assert [event.worker for event in history] == [None, "w1", "w1"]


async def test_jobs_run_by_priority_then_age(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    order: list[str] = []

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        order.append(payload.text)

    for label, priority in [("low-1", -5), ("normal-1", 0), ("high", 10), ("normal-2", 0)]:
        await _enqueue(sessionmaker, note, Note(text=label), priority=priority)
    await Worker(sessionmaker, fast_config(), registry=registry).run(burst=True)
    assert order == ["high", "normal-1", "normal-2", "low-1"]


async def test_delayed_jobs_wait_for_their_time(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        return None

    job_id = await _enqueue(sessionmaker, note, delay=timedelta(seconds=1))
    await Worker(sessionmaker, fast_config(), registry=registry).run(burst=True)
    assert (await load(sessionmaker, job_id)).state == JobState.QUEUED
    async with running(Worker(sessionmaker, fast_config(), registry=registry)):
        await wait_for_state(sessionmaker, job_id, JobState.SUCCEEDED, within=5)


async def test_failed_attempts_retry_with_backoff(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType(
        "test.flaky",
        Note,
        max_attempts=3,
        retry_delay=timedelta(seconds=0.4),
        max_retry_delay=timedelta(seconds=1),
        registry=registry,
    )
    calls: list[float] = []

    @note.handler
    async def handle(payload: Note, context: JobContext) -> Count:
        calls.append(asyncio.get_running_loop().time())
        if context.attempt < 3:
            msg = f"temporary failure {context.attempt}"
            raise JobError(msg, code="provider_busy")
        assert context.is_last_attempt
        return Count(count=context.attempt)

    job_id = await _enqueue(sessionmaker, note)
    async with running(Worker(sessionmaker, fast_config(), registry=registry)):
        stored = await wait_for_state(sessionmaker, job_id, JobState.SUCCEEDED)

    assert stored.attempts == 3
    assert stored.result == {"count": 3}
    # The last failure stays on record.
    assert stored.error == {"type": "provider_busy", "message": "temporary failure 2"}
    # Waits of at least half the backoff: 0.4 s, then 0.8 s.
    assert calls[1] - calls[0] >= 0.2
    assert calls[2] - calls[1] >= 0.4
    history = await events(sessionmaker, job_id)
    assert [event.to_state.value for event in history] == [
        "queued",
        "running",
        "retry_scheduled",
        "running",
        "retry_scheduled",
        "running",
        "succeeded",
    ]
    assert history[2].details["error"] == "provider_busy"
    assert [event.attempt for event in history] == [0, 1, 1, 2, 2, 3, 3]


async def test_jobs_fail_after_their_last_attempt(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.broken", Note, max_attempts=2, retry_delay=timedelta(0), registry=registry)

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        msg = "disk on fire"
        raise RuntimeError(msg)

    job_id = await _enqueue(sessionmaker, note)
    async with running(Worker(sessionmaker, fast_config(), registry=registry)):
        stored = await wait_for_state(sessionmaker, job_id, JobState.FAILED)
    assert stored.attempts == 2
    assert stored.error == {"type": "internal_error", "message": INTERNAL_ERROR_MESSAGE}
    assert stored.finished_at is not None
    assert await transitions(sessionmaker, job_id) == [
        "queued",
        "running",
        "retry_scheduled",
        "running",
        "failed",
    ]


@pytest.mark.parametrize("kind", ["permanent", "invalid_payload"])
async def test_permanent_errors_do_not_retry(
    sessionmaker: Sessions, registry: JobTypeRegistry, kind: str
) -> None:
    note = JobType("test.note", Note, max_attempts=5, registry=registry)
    calls: list[str] = []

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        calls.append(payload.text)
        msg = "the file is not a video"
        raise PermanentJobError(msg)

    job_id = await _enqueue(sessionmaker, note)
    if kind == "invalid_payload":
        async with sessionmaker() as db:
            await db.execute(update(Job).where(Job.id == job_id).values(payload={"text": 7}))
            await db.commit()
    await Worker(sessionmaker, fast_config(), registry=registry).run(burst=True)

    stored = await load(sessionmaker, job_id)
    assert stored.state == JobState.FAILED
    assert stored.attempts == 1
    assert stored.error is not None
    if kind == "permanent":
        assert calls == ["hello"]
        assert stored.error == {"type": "permanent_error", "message": "the file is not a video"}
    else:
        assert calls == []  # the handler never sees a payload that does not validate
        assert stored.error["type"] == "invalid_payload"
        assert "Note" in stored.error["message"]
        assert "7" not in stored.error["message"]  # no payload values in errors


async def test_the_text_of_an_unknown_exception_stays_out_of_the_job(
    sessionmaker: Sessions,
    registry: JobTypeRegistry,
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(settings)  # log to the captured stderr of this test
    token, email = "fhs_SECRET-session-token", "alice@example.org"
    note = JobType("test.query", Note, max_attempts=1, registry=registry)
    seen: list[str] = []

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        async with sessionmaker() as db:
            try:
                await db.execute(
                    text("SELECT CAST(:token AS integer), :email"), {"token": token, "email": email}
                )
            except DBAPIError as exc:
                seen.append(str(exc))
                raise

    job_id = await _enqueue(sessionmaker, note)
    await Worker(sessionmaker, fast_config(), registry=registry).run(burst=True)

    assert token in seen[0]  # the exception text does carry the values
    assert email in seen[0]
    stored = await load(sessionmaker, job_id)
    assert stored.state == JobState.FAILED
    assert stored.error == {"type": "internal_error", "message": INTERNAL_ERROR_MESSAGE}
    recorded = json.dumps(
        [stored.error] + [event.details for event in await events(sessionmaker, job_id)]
    )
    assert token not in recorded
    assert email not in recorded
    output = capsys.readouterr()
    logged = output.out + output.err
    assert "job_handler_failed" in logged  # the details stay in the server log
    assert str(job_id) in logged


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (JobError("The provider is busy."), ("job_error", "The provider is busy.")),
        (JobError("Try later.", code="provider_busy"), ("provider_busy", "Try later.")),
        (PermanentJobError("Not a video."), ("permanent_error", "Not a video.")),
        (
            AppError(409, "media_locked", "The media is locked."),
            ("media_locked", "The media is locked."),
        ),
        (AppError(404, "media_not_found"), ("media_not_found", "Not Found")),
        (
            NoProviderForUrlError(),
            ("no_provider_for_url", "No enabled provider supports this URL."),
        ),
        (
            RuntimeError("/srv/framehall/media/secret.mkv"),
            ("internal_error", INTERNAL_ERROR_MESSAGE),
        ),
        (OSError(2, "No such file", "/srv/x"), ("internal_error", INTERNAL_ERROR_MESSAGE)),
    ],
)
def test_only_declared_errors_keep_their_code_and_message(
    exc: Exception, expected: tuple[str, str]
) -> None:
    code, message = expected
    assert describe_failure(exc) == {"type": code, "message": message}


def test_stored_error_messages_are_capped() -> None:
    error = describe_failure(JobError("x" * 2000))
    assert len(error["message"]) == ERROR_MESSAGE_MAX


async def test_a_timeout_is_a_failed_attempt(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType(
        "test.slow", Note, max_attempts=1, timeout=timedelta(seconds=0.2), registry=registry
    )

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        await asyncio.sleep(30)

    job_id = await _enqueue(sessionmaker, note)
    await Worker(sessionmaker, fast_config(), registry=registry).run(burst=True)
    stored = await load(sessionmaker, job_id)
    assert stored.state == JobState.FAILED
    assert stored.error is not None
    assert stored.error["type"] == "timeout"


async def test_a_running_job_is_cancelled_at_the_next_heartbeat(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.block", Note, registry=registry)
    started = asyncio.Event()
    outcome: list[str] = []

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            outcome.append("cancelled")
            raise

    job_id = await _enqueue(sessionmaker, note)
    async with running(Worker(sessionmaker, fast_config(), registry=registry)):
        await asyncio.wait_for(started.wait(), 5)
        async with sessionmaker() as db:
            requested = await cancel_job(db, job_id)
            await db.commit()
        assert requested.state == JobState.RUNNING  # the worker finishes the cancellation
        # Heartbeats come every 0.5 s with a 1.5 s lease.
        stored = await wait_for_state(sessionmaker, job_id, JobState.CANCELLED, within=3)
    assert outcome == ["cancelled"]
    assert stored.interruption is None
    assert stored.finished_at is not None
    history = await events(sessionmaker, job_id)
    assert history[-1].details == {"interrupted_by": "cancel"}


async def test_a_pausable_job_pauses_and_resumes_without_using_an_attempt(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    download = JobType("test.download", Note, pausable=True, max_attempts=1, registry=registry)
    plain = JobType("test.plain", Note, registry=registry)
    gate = asyncio.Event()
    runs: list[int] = []

    @download.handler
    async def fetch(payload: Note, context: JobContext) -> None:
        runs.append(context.attempt)
        if len(runs) == 1:
            await asyncio.sleep(60)  # paused while it waits

    @plain.handler
    async def wait(payload: Note, context: JobContext) -> None:
        await gate.wait()

    paused_id = await _enqueue(sessionmaker, download)
    plain_id = await _enqueue(sessionmaker, plain)
    config = fast_config(queues={"default": 2})
    async with running(Worker(sessionmaker, config, registry=registry)):
        await wait_until(lambda: len(runs) == 1)
        await wait_for_state(sessionmaker, plain_id, JobState.RUNNING)
        async with sessionmaker() as db:
            await pause_job(db, paused_id, registry=registry)
            with pytest.raises(JobStateConflictError, match="cannot be paused"):
                await pause_job(db, plain_id, registry=registry)
            await db.commit()
        paused = await wait_for_state(sessionmaker, paused_id, JobState.PAUSED, within=3)
        assert paused.attempts == 0  # with max_attempts=1 it can still run again

        async with sessionmaker() as db:
            await resume_job(db, paused_id)
            await db.commit()
        resumed = await wait_for_state(sessionmaker, paused_id, JobState.SUCCEEDED)
        gate.set()
    assert resumed.attempts == 1
    assert runs == [1, 1]
    assert await transitions(sessionmaker, paused_id) == [
        "queued",
        "running",
        "paused",
        "queued",
        "running",
        "succeeded",
    ]


async def test_each_queue_runs_at_most_its_concurrency(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    general = JobType("test.general", Note, registry=registry)
    media = JobType("test.media", Note, queue="media", registry=registry)
    gate = asyncio.Event()
    active: dict[str, int] = defaultdict(int)
    peak: dict[str, int] = defaultdict(int)

    async def work(queue: str) -> None:
        active[queue] += 1
        peak[queue] = max(peak[queue], active[queue])
        await gate.wait()
        active[queue] -= 1

    @general.handler
    async def run_general(payload: Note, context: JobContext) -> None:
        await work("default")

    @media.handler
    async def run_media(payload: Note, context: JobContext) -> None:
        await work("media")

    ids = [await _enqueue(sessionmaker, general) for _ in range(5)]
    ids += [await _enqueue(sessionmaker, media) for _ in range(3)]
    config = fast_config(queues={"default": 2, "media": 1})
    worker = Worker(sessionmaker, config, registry=registry)
    async with running(worker):
        await wait_until(lambda: active["default"] == 2 and active["media"] == 1)
        await asyncio.sleep(0.3)  # several polls later still no more
        assert worker.running_jobs == 3
        gate.set()
        for job_id in ids:
            await wait_for_state(sessionmaker, job_id, JobState.SUCCEEDED)
    assert dict(peak) == {"default": 2, "media": 1}


async def test_two_workers_never_run_the_same_job(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    runs: list[tuple[str, uuid.UUID]] = []

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        runs.append((payload.text, context.job_id))
        await asyncio.sleep(0.01)

    ids = [await _enqueue(sessionmaker, note, Note(text=str(n))) for n in range(30)]
    config = fast_config(queues={"default": 4})
    first = Worker(sessionmaker, config, registry=registry, name="first")
    second = Worker(sessionmaker, config, registry=registry, name="second")
    await asyncio.gather(first.run(burst=True), second.run(burst=True))

    assert sorted(job_id for _, job_id in runs) == sorted(ids)  # each exactly once
    for job_id in ids:
        assert (await load(sessionmaker, job_id)).attempts == 1
    workers = {
        event.worker
        for job_id in ids
        for event in await events(sessionmaker, job_id)
        if event.to_state == JobState.RUNNING
    }
    assert workers == {"first", "second"}


async def test_job_types_without_a_handler_stay_queued(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    declared_only = JobType("test.elsewhere", Note, registry=registry)
    job_id = await _enqueue(sessionmaker, declared_only)
    await Worker(sessionmaker, fast_config(), registry=registry).run(burst=True)
    assert (await load(sessionmaker, job_id)).state == JobState.QUEUED


async def test_progress_is_saved_at_most_once_per_interval(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.progress", Note, registry=registry)
    step = asyncio.Event()
    proceed = asyncio.Event()

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        await context.report_progress(1, 10, "starting")
        await context.report_progress(5, 10, "half" * 100)
        step.set()
        await proceed.wait()
        await context.report_progress(10, 10)

    async def progress() -> dict[str, object] | None:
        return (await load(sessionmaker, job_id)).progress

    async def half_saved() -> bool:
        saved = await progress()
        return saved is not None and saved["current"] == 5 and saved["message"] == "half" * 50

    job_id = await _enqueue(sessionmaker, note)
    config = fast_config(progress_interval=60.0)
    async with running(Worker(sessionmaker, config, registry=registry)):
        await asyncio.wait_for(step.wait(), 5)
        # The first report is written at once, the second waits for the heartbeat.
        assert await progress() == {"current": 1, "total": 10, "message": "starting"}
        await wait_until(half_saved, within=3)
        proceed.set()
        await wait_for_state(sessionmaker, job_id, JobState.SUCCEEDED)
    # The last report is saved with the result.
    assert await progress() == {"current": 10, "total": 10, "message": None}

    context = JobContext(
        uuid.uuid4(),
        "test.progress",
        1,
        1,
        sessions=sessionmaker,
        _report=_ignore,
        _settings=_no_settings,
    )
    with pytest.raises(ValueError, match="progress"):
        await context.report_progress(-1)
    with pytest.raises(ValueError, match="progress"):
        await context.report_progress(1, 0)


async def _ignore(progress: object) -> None:
    return None


def _no_settings() -> Settings:
    raise AssertionError("not used")


async def test_heartbeats_keep_a_long_job_leased(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.long", Note, registry=registry)

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        await asyncio.sleep(3.5)  # more than twice the 1.5 s lease

    job_id = await _enqueue(sessionmaker, note)
    other = Worker(sessionmaker, fast_config(), registry=registry, name="other")
    async with running(Worker(sessionmaker, fast_config(), registry=registry, name="owner")):
        await wait_for_state(sessionmaker, job_id, JobState.RUNNING)
        async with running(other):  # recovers expired leases every 50 ms
            stored = await wait_for_state(sessionmaker, job_id, JobState.SUCCEEDED)
    assert stored.attempts == 1
    assert await transitions(sessionmaker, job_id) == ["queued", "running", "succeeded"]


async def test_a_job_whose_lease_was_taken_over_is_abandoned(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.block", Note, registry=registry)
    started = asyncio.Event()
    outcome: list[str] = []

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            outcome.append("cancelled")
            raise

    job_id = await _enqueue(sessionmaker, note)
    worker = Worker(sessionmaker, fast_config(), registry=registry)
    async with running(worker):
        await asyncio.wait_for(started.wait(), 5)
        async with sessionmaker() as db:
            await db.execute(update(Job).where(Job.id == job_id).values(lease_owner="other"))
            await db.commit()
        await wait_until(lambda: outcome == ["cancelled"], within=3)
        await wait_until(lambda: worker.running_jobs == 0)
    stored = await load(sessionmaker, job_id)
    # The worker wrote nothing: the job belongs to "other" now.
    assert stored.state == JobState.RUNNING
    assert stored.lease_owner == "other"
    assert await transitions(sessionmaker, job_id) == ["queued", "running"]


async def test_shutdown_returns_unfinished_jobs_to_the_queue(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    slow = JobType("test.slow", Note, max_attempts=1, registry=registry)
    quick = JobType("test.quick", Note, registry=registry)
    started = asyncio.Event()

    @slow.handler
    async def run_slow(payload: Note, context: JobContext) -> None:
        await asyncio.sleep(60)

    @quick.handler
    async def run_quick(payload: Note, context: JobContext) -> None:
        started.set()
        await asyncio.sleep(0.2)  # finishes within the grace period

    slow_id = await _enqueue(sessionmaker, slow)
    quick_id = await _enqueue(sessionmaker, quick)
    config = fast_config(queues={"default": 2}, shutdown_grace=0.5)
    async with running(Worker(sessionmaker, config, registry=registry)):
        await asyncio.wait_for(started.wait(), 5)
        await wait_for_state(sessionmaker, slow_id, JobState.RUNNING)

    stored = await load(sessionmaker, slow_id)
    assert stored.state == JobState.QUEUED
    assert stored.attempts == 0  # the interrupted attempt does not count
    assert stored.lease_owner is None
    history = await events(sessionmaker, slow_id)
    assert history[-1].details == {"interrupted_by": "shutdown"}
    assert (await load(sessionmaker, quick_id)).state == JobState.SUCCEEDED


async def test_redis_wakes_an_idle_worker(
    sessionmaker: Sessions, registry: JobTypeRegistry, redis: Redis
) -> None:
    note = JobType("test.note", Note, registry=registry)

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        return None

    config = fast_config(poll_interval=30.0)
    async with running(Worker(sessionmaker, config, registry=registry, redis=redis)):

        async def subscribed() -> bool:
            counts = await redis.pubsub_numsub(WAKE_CHANNEL)
            return bool(counts and counts[0][1] >= 1)

        await wait_until(subscribed)
        await asyncio.sleep(0.1)  # the worker is waiting for its next poll in 30 s
        async with sessionmaker() as db:
            job = await enqueue(db, note, Note())
            await db.commit()
            await wake_workers(db, redis)
        await wait_for_state(sessionmaker, job.id, JobState.SUCCEEDED, within=3)


async def test_an_odd_wake_message_does_not_stop_wakeups(
    sessionmaker: Sessions, registry: JobTypeRegistry, redis: Redis
) -> None:
    """Security DC-1: anyone who may publish on the channel can send any bytes."""
    note = JobType("test.note", Note, registry=registry)

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        return None

    config = fast_config(poll_interval=30.0)
    async with running(Worker(sessionmaker, config, registry=registry, redis=redis)):

        async def subscribed() -> bool:
            counts = await redis.pubsub_numsub(WAKE_CHANNEL)
            return bool(counts and counts[0][1] >= 1)

        await wait_until(subscribed)
        for odd in (b"\xff\xfe\xfd", b"", "x" * 10_000):
            await redis.publish(WAKE_CHANNEL, odd)
        await asyncio.sleep(0.1)
        async with sessionmaker() as db:
            job = await enqueue(db, note, Note())
            await db.commit()
            await wake_workers(db, redis)
        await wait_for_state(sessionmaker, job.id, JobState.SUCCEEDED, within=3)


async def test_workers_poll_when_redis_is_unavailable(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        return None

    unreachable = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    try:
        worker = Worker(sessionmaker, fast_config(), registry=registry, redis=unreachable)
        async with running(worker):
            job_id = await _enqueue(sessionmaker, note)
            await wait_for_state(sessionmaker, job_id, JobState.SUCCEEDED, within=5)
    finally:
        await unreachable.aclose()


async def test_a_worker_rides_out_a_database_outage(
    registry: JobTypeRegistry, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(settings)  # log to the captured stderr of this test
    _ = JobType("test.note", Note, registry=registry)
    engine = create_async_engine(
        "postgresql+asyncpg://framehall:framehall@127.0.0.1:1/framehall",
        connect_args={"timeout": 0.5},
    )
    try:
        worker = Worker(create_sessionmaker(engine), fast_config(), registry=registry)
        async with running(worker):
            await asyncio.sleep(0.6)  # a dozen failed polls
    finally:
        await engine.dispose()
    output = capsys.readouterr()
    assert (output.out + output.err).count("worker_database_unavailable") == 1


def test_worker_configuration_is_validated() -> None:
    with pytest.raises(ValueError, match="at least one queue"):
        WorkerConfig(queues={})
    with pytest.raises(ValueError, match="invalid queue name"):
        WorkerConfig(queues={"Media": 1})
    with pytest.raises(ValueError, match="concurrency"):
        WorkerConfig(queues={"media": 0})
    with pytest.raises(ValueError, match="positive"):
        WorkerConfig(queues={"media": 1}, lease=timedelta(0))
    config = WorkerConfig(queues={"media": 1}, lease=timedelta(seconds=60), poll_interval=5)
    assert config.heartbeat_interval == 20
    assert config.recovery_interval == 5
