"""Scheduling and controlling jobs through ``framehall.jobs`` (WP-B5)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.jobs import (
    JobNotFoundError,
    JobState,
    JobStateConflictError,
    JobType,
    cancel_job,
    enqueue,
    pause_job,
    resume_job,
    wake_workers,
)
from framehall.jobs.models import Job, JobEvent
from framehall.jobs.service import WAKE_CHANNEL, purge_finished_jobs
from framehall.jobs.types import JobTypeRegistry
from tests.jobs.conftest import Echo, Note, load, transitions


class Scan(BaseModel):
    library_id: uuid.UUID
    full: bool = False


async def _finish(
    sessionmaker: async_sessionmaker[AsyncSession], job_id: uuid.UUID, state: JobState
) -> None:
    async with sessionmaker() as db:
        await db.execute(
            update(Job).where(Job.id == job_id).values(state=state, finished_at=func.now())
        )
        await db.commit()


async def test_enqueue_stores_a_typed_job(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    scan = JobType(
        "library.scan", Scan, queue="media", priority=5, max_attempts=4, registry=registry
    )
    library_id = uuid.uuid4()
    async with sessionmaker() as db:
        job = await enqueue(db, scan, Scan(library_id=library_id))
        await db.commit()

    stored = await load(sessionmaker, job.id)
    assert stored.type == "library.scan"
    assert stored.queue == "media"
    assert stored.priority == 5
    assert stored.max_attempts == 4
    assert stored.attempts == 0
    assert stored.state == JobState.QUEUED
    assert stored.payload == {"library_id": str(library_id), "full": False}
    assert stored.lease_owner is None
    assert stored.finished_at is None
    assert scan.parse(stored.payload) == Scan(library_id=library_id)
    assert await transitions(sessionmaker, job.id) == ["queued"]


async def test_enqueue_checks_the_payload_type(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    async with sessionmaker() as db:
        with pytest.raises(TypeError, match="expects a Note payload"):
            await enqueue(db, note, Echo(text="x"))  # type: ignore[misc]
        with pytest.raises(ValueError, match="priority"):
            await enqueue(db, note, Note(), priority=101)
        with pytest.raises(ValueError, match="idempotency keys"):
            await enqueue(db, note, Note(), idempotency_key="")


async def test_priority_and_delay_can_be_set_per_job(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    async with sessionmaker() as db:
        before = await db.scalar(select(func.clock_timestamp()))
        job = await enqueue(db, note, Note(), priority=-3, delay=timedelta(minutes=5))
        await db.commit()
    assert before is not None
    stored = await load(sessionmaker, job.id)
    assert stored.priority == -3
    assert before + timedelta(minutes=5) <= stored.run_after <= before + timedelta(minutes=6)


async def test_an_idempotency_key_returns_the_unfinished_job(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    echo = JobType("test.echo", Echo, registry=registry)
    async with sessionmaker() as db:
        first = await enqueue(db, note, Note(text="a"), idempotency_key="library-1")
        again = await enqueue(db, note, Note(text="b"), idempotency_key="library-1")
        other_type = await enqueue(db, echo, Echo(text="c"), idempotency_key="library-1")
        await db.commit()
    assert again.id == first.id
    assert again.payload == {"text": "a"}
    assert other_type.id != first.id

    # Once the job finished, the key schedules a new one.
    await _finish(sessionmaker, first.id, JobState.SUCCEEDED)
    async with sessionmaker() as db:
        later = await enqueue(db, note, Note(text="d"), idempotency_key="library-1")
        await db.commit()
    assert later.id != first.id


async def test_concurrent_enqueues_with_one_key_create_one_job(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)

    async def schedule() -> uuid.UUID:
        async with sessionmaker() as db:
            job = await enqueue(db, note, Note(), idempotency_key="same")
            await db.commit()
            return job.id

    ids = await asyncio.gather(*(schedule() for _ in range(8)))
    assert len(set(ids)) == 1
    async with sessionmaker() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 1


def test_job_types_are_validated(registry: JobTypeRegistry) -> None:
    for name in ("scan", "Library.scan", "library..scan", "library.scan!"):
        with pytest.raises(ValueError, match="invalid job type name"):
            JobType(name, Note, registry=registry)
    with pytest.raises(ValueError, match="invalid queue name"):
        JobType("test.queue", Note, queue="Media", registry=registry)
    with pytest.raises(ValueError, match="max_attempts"):
        JobType("test.attempts", Note, max_attempts=0, registry=registry)
    with pytest.raises(ValueError, match="priority"):
        JobType("test.priority", Note, priority=-101, registry=registry)
    with pytest.raises(ValueError, match="retry delays"):
        JobType(
            "test.delays",
            Note,
            retry_delay=timedelta(hours=2),
            max_retry_delay=timedelta(hours=1),
            registry=registry,
        )
    note = JobType("test.note", Note, registry=registry)
    with pytest.raises(ValueError, match="declared twice"):
        JobType("test.note", Note, registry=registry)

    @note.handler
    async def handle(payload: Note, context: object) -> None:
        return None

    with pytest.raises(ValueError, match="already has a handler"):
        note.handler(handle)
    assert registry.handled("default") == ["test.note"]
    assert registry.handled("media") == []


def test_backoff_doubles_with_jitter_up_to_the_ceiling(registry: JobTypeRegistry) -> None:
    note = JobType(
        "test.note",
        Note,
        retry_delay=timedelta(seconds=10),
        max_retry_delay=timedelta(seconds=60),
        registry=registry,
    )
    for attempt, full in [(1, 10), (2, 20), (3, 40), (4, 60), (9, 60)]:
        delays = [note.backoff(attempt).total_seconds() for _ in range(200)]
        assert all(full / 2 <= delay <= full for delay in delays), (attempt, delays)
        assert max(delays) - min(delays) > full / 10  # jitter spreads retries


async def test_cancelling_a_waiting_job(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    async with sessionmaker() as db:
        job = await enqueue(db, note, Note())
        await db.commit()
    async with sessionmaker() as db:
        cancelled = await cancel_job(db, job.id)
        await db.commit()
    assert cancelled.state == JobState.CANCELLED
    assert cancelled.finished_at is not None
    assert await transitions(sessionmaker, job.id) == ["queued", "cancelled"]

    async with sessionmaker() as db:
        with pytest.raises(JobStateConflictError) as conflict:
            await cancel_job(db, job.id)
        assert conflict.value.status == 409
        with pytest.raises(JobNotFoundError):
            await cancel_job(db, uuid.uuid4())


async def test_pausing_and_resuming_a_waiting_job(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    async with sessionmaker() as db:
        job = await enqueue(db, note, Note(), delay=timedelta(hours=1))
        await db.commit()
    async with sessionmaker() as db:
        paused = await pause_job(db, job.id, registry=registry)
        again = await pause_job(db, job.id, registry=registry)  # pausing twice is harmless
        await db.commit()
    assert paused.state == again.state == JobState.PAUSED
    async with sessionmaker() as db:
        resumed = await resume_job(db, job.id)
        await db.commit()
    assert resumed.state == JobState.QUEUED
    # A resumed job runs now, not at its original time.
    assert resumed.run_after < datetime.now(UTC) + timedelta(minutes=1)
    assert await transitions(sessionmaker, job.id) == ["queued", "paused", "queued"]

    async with sessionmaker() as db:
        with pytest.raises(JobStateConflictError, match="not paused"):
            await resume_job(db, job.id)
    await _finish(sessionmaker, job.id, JobState.SUCCEEDED)
    async with sessionmaker() as db:
        with pytest.raises(JobStateConflictError, match="already succeeded"):
            await pause_job(db, job.id, registry=registry)


async def _messages(pubsub: PubSub, *, seconds: float) -> list[bytes]:
    """Every message published within ``seconds`` (subscribe confirmations skipped)."""
    received: list[bytes] = []
    deadline = asyncio.get_running_loop().time() + seconds
    while (left := deadline - asyncio.get_running_loop().time()) > 0:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=left)
        if message is not None:
            received.append(message["data"])
    return received


async def test_wake_workers_publishes_the_queues_after_commit(
    sessionmaker: async_sessionmaker[AsyncSession],
    registry: JobTypeRegistry,
    redis: Redis,
) -> None:
    note = JobType("test.note", Note, registry=registry)
    scan = JobType("library.scan", Scan, queue="media", registry=registry)
    pubsub = redis.pubsub()
    await pubsub.subscribe(WAKE_CHANNEL)
    try:
        async with sessionmaker() as db:
            await enqueue(db, note, Note())
            await enqueue(db, scan, Scan(library_id=uuid.uuid4()))
            await enqueue(db, note, Note())
            await db.commit()
            await wake_workers(db, redis)
            await wake_workers(db, redis)  # nothing left to announce
        received = await _messages(pubsub, seconds=1.0)
        assert sorted(received) == [b"default", b"media"]
    finally:
        await pubsub.aclose()


async def test_wake_workers_survives_a_missing_redis(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    unreachable = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.5)
    try:
        async with sessionmaker() as db:
            job = await enqueue(db, note, Note())
            await db.commit()
            await wake_workers(db, unreachable)  # logged, not raised
    finally:
        await unreachable.aclose()
    assert (await load(sessionmaker, job.id)).state == JobState.QUEUED


async def test_finished_jobs_are_purged_with_their_events(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    async with sessionmaker() as db:
        old, recent, waiting = [await enqueue(db, note, Note()) for _ in range(3)]
        await db.commit()
    async with sessionmaker() as db:
        await db.execute(
            update(Job)
            .where(Job.id == old.id)
            .values(state=JobState.SUCCEEDED, finished_at=func.now() - timedelta(days=31))
        )
        await db.execute(
            update(Job)
            .where(Job.id == recent.id)
            .values(state=JobState.FAILED, finished_at=func.now() - timedelta(days=29))
        )
        await db.commit()
    async with sessionmaker() as db:
        assert await purge_finished_jobs(db, older_than=timedelta(days=30)) == 1
        await db.commit()
        remaining = set(await db.scalars(select(Job.id)))
        events = set(await db.scalars(select(JobEvent.job_id)))
    assert remaining == {recent.id, waiting.id}
    assert events == remaining


@pytest.mark.parametrize(
    ("assignments", "constraint"),
    [
        ("state = 'running'", "ck_jobs_lease_while_running"),
        ("lease_owner = 'w', lease_expires_at = now()", "ck_jobs_lease_while_running"),
        ("state = 'succeeded'", "ck_jobs_finished_when_final"),
        ("finished_at = now()", "ck_jobs_finished_when_final"),
        ("interruption = 'cancel'", "ck_jobs_interruption_while_running"),
        ("attempts = max_attempts + 1", "ck_jobs_attempts_range"),
        ("queue = 'Media'", "ck_jobs_queue_format"),
        ("payload = '[]'::jsonb", "ck_jobs_payload_is_object"),
        ("state = 'done'", "ck_jobs_state"),
    ],
)
async def test_the_database_guards_job_invariants(
    sessionmaker: async_sessionmaker[AsyncSession],
    registry: JobTypeRegistry,
    assignments: str,
    constraint: str,
) -> None:
    note = JobType("test.note", Note, registry=registry)
    async with sessionmaker() as db:
        job = await enqueue(db, note, Note())
        await db.commit()
    async with sessionmaker() as db:
        with pytest.raises(IntegrityError, match=constraint):
            await db.execute(
                text(f"UPDATE jobs SET {assignments} WHERE id = :id"),  # noqa: S608 - fixed test values
                {"id": job.id},
            )


async def test_the_database_allows_one_unfinished_job_per_key(
    sessionmaker: async_sessionmaker[AsyncSession], registry: JobTypeRegistry
) -> None:
    note = JobType("test.note", Note, registry=registry)
    async with sessionmaker() as db:
        await enqueue(db, note, Note(), idempotency_key="k")
        await db.commit()
    async with sessionmaker() as db:
        with pytest.raises(IntegrityError, match="uq_jobs_type_idempotency_key"):
            await db.execute(
                text(
                    "INSERT INTO jobs (id, type, queue, state, max_attempts, idempotency_key) "
                    "VALUES (:id, 'test.note', 'default', 'paused', 3, 'k')"
                ),
                {"id": uuid.uuid4()},
            )
