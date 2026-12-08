"""Periodic job types: workers keep one job of each waiting (JobType ``every``)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from framehall.jobs import JobContext, JobState, JobType, pause_job, resume_job
from framehall.jobs.models import ACTIVE_STATES, Job
from framehall.jobs.service import (
    PERIODIC_KEY,
    database_now,
    purge_periodic_jobs,
    schedule_periodic,
)
from framehall.jobs.types import JobTypeRegistry
from framehall.jobs.worker import Worker
from tests.jobs.conftest import Echo, Note, fast_config, running, wait_until

EVERY = timedelta(minutes=1)


def _tick(registry: JobTypeRegistry) -> JobType[Note]:
    tick = JobType("test.tick", Note, every=EVERY, registry=registry)

    @tick.handler
    async def handle(payload: Note, context: JobContext) -> None:
        return None

    return tick


async def _jobs(sessionmaker: async_sessionmaker[AsyncSession]) -> list[Job]:
    async with sessionmaker() as db:
        return list(await db.scalars(select(Job).order_by(Job.created_at, Job.id)))


async def _schedule(
    sessionmaker: async_sessionmaker[AsyncSession], job_types: list[JobType[Note]]
) -> int:
    async with sessionmaker() as db:
        scheduled = await schedule_periodic(db, job_types)
        await db.commit()
        return scheduled


async def _end(
    sessionmaker: async_sessionmaker[AsyncSession], job: Job, state: JobState, ago: timedelta
) -> None:
    """Mark ``job`` as ended ``ago`` before now (as a worker would have)."""
    async with sessionmaker() as db:
        now = await database_now(db)
        await db.execute(
            update(Job).where(Job.id == job.id).values(state=state, finished_at=now - ago)
        )
        await db.commit()


def test_a_periodic_type_needs_a_cycle_and_a_payload_of_defaults(
    registry: JobTypeRegistry,
) -> None:
    with pytest.raises(ValueError, match="every must be at least"):
        JobType("test.zero", Note, every=timedelta(0), registry=registry)
    with pytest.raises(ValueError, match="defaults"):
        JobType("test.needs", Echo, every=EVERY, registry=registry)
    tick = JobType("test.ok", Note, every=EVERY, registry=registry)
    assert tick.every == EVERY
    assert registry.periodic(["default"]) == []  # no handler yet

    @tick.handler
    async def handle(payload: Note, context: JobContext) -> None:
        return None

    assert registry.periodic(["default"]) == [tick]
    assert registry.periodic(["media"]) == []


async def test_one_job_waits_and_the_next_is_due_a_cycle_after_the_last_ended(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    tick = _tick(registry)
    # Never ran: due at once, and only one however often workers look.
    assert await _schedule(sessionmaker, [tick]) == 1
    assert await _schedule(sessionmaker, [tick]) == 0
    [first] = await _jobs(sessionmaker)
    assert (first.type, first.idempotency_key, first.state) == (
        "test.tick",
        PERIODIC_KEY,
        JobState.QUEUED,
    )
    assert first.payload == {"text": "hello"}
    assert first.run_after <= first.created_at + timedelta(seconds=1)

    # Ended 20 s ago: the next one is due 40 s from now.
    await _end(sessionmaker, first, JobState.SUCCEEDED, timedelta(seconds=20))
    assert await _schedule(sessionmaker, [tick]) == 1
    second = (await _jobs(sessionmaker))[-1]
    async with sessionmaker() as db:
        now = await database_now(db)
    assert timedelta(seconds=38) < second.run_after - now <= timedelta(seconds=40)


async def test_failures_and_cancellations_do_not_stop_the_cycle(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    tick = _tick(registry)
    for state in (JobState.FAILED, JobState.CANCELLED):
        await _schedule(sessionmaker, [tick])
        await _end(sessionmaker, (await _jobs(sessionmaker))[-1], state, timedelta(minutes=5))
    # Ended long ago (an outage, say): due at once.
    assert await _schedule(sessionmaker, [tick]) == 1
    newest = (await _jobs(sessionmaker))[-1]
    assert newest.state == JobState.QUEUED
    async with sessionmaker() as db:
        assert newest.run_after <= await database_now(db)


async def test_a_paused_job_pauses_the_cycle(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    tick = _tick(registry)
    await _schedule(sessionmaker, [tick])
    [job] = await _jobs(sessionmaker)
    async with sessionmaker() as db:
        await pause_job(db, job.id, registry=registry)
        await db.commit()
    assert await _schedule(sessionmaker, [tick]) == 0
    async with sessionmaker() as db:
        await resume_job(db, job.id)
        await db.commit()
    assert await _schedule(sessionmaker, [tick]) == 0
    assert len(await _jobs(sessionmaker)) == 1


async def test_workers_looking_at_once_schedule_one_job(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    tick = _tick(registry)
    await asyncio.gather(*(_schedule(sessionmaker, [tick]) for _ in range(8)))
    async with sessionmaker() as db:
        active = await db.scalar(
            select(func.count()).select_from(Job).where(Job.state.in_(ACTIVE_STATES))
        )
    assert active == 1


async def test_a_worker_runs_a_periodic_type_again_and_again(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    tick = JobType("test.tick", Note, every=timedelta(seconds=1), max_attempts=1, registry=registry)
    runs: list[float] = []

    @tick.handler
    async def handle(payload: Note, context: JobContext) -> None:
        runs.append(asyncio.get_running_loop().time())
        if len(runs) == 1:
            msg = "the first attempt fails"
            raise RuntimeError(msg)

    worker = Worker(sessionmaker, fast_config(), registry=registry)
    async with running(worker):
        await wait_until(lambda: len(runs) >= 3, within=10)
    # A job that failed for good does not stop the cycle; each run is a new job
    # one cycle after the previous one ended.
    states = [job.state for job in await _jobs(sessionmaker)]
    assert states[:3] == [JobState.FAILED, JobState.SUCCEEDED, JobState.SUCCEEDED]
    assert all(state in ACTIVE_STATES for state in states[3:])
    assert len(states) <= 4
    assert runs[1] - runs[0] >= 0.9
    assert runs[2] - runs[1] >= 0.9


async def test_a_worker_can_leave_periodic_types_alone(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    _tick(registry)
    worker = Worker(sessionmaker, fast_config(periodic_jobs=False), registry=registry)
    await worker.run(burst=True)
    assert await _jobs(sessionmaker) == []
    # Other queues' periodic types are not this worker's business either.
    other = Worker(sessionmaker, fast_config(queues={"media": 1}), registry=registry)
    await other.run(burst=True)
    assert await _jobs(sessionmaker) == []


async def test_old_successes_of_periodic_types_are_purged(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    tick = _tick(registry)
    ages = {
        JobState.SUCCEEDED: [timedelta(hours=1), timedelta(days=2)],
        JobState.FAILED: [timedelta(days=2)],
    }
    for state, ended_ago in ages.items():
        for ago in ended_ago:
            await _schedule(sessionmaker, [tick])
            await _end(sessionmaker, (await _jobs(sessionmaker))[-1], state, ago)
    async with sessionmaker() as db:
        assert await purge_periodic_jobs(db, [tick]) == 1
        await db.commit()
    left = sorted(
        (job.state.value, job.finished_at is not None) for job in await _jobs(sessionmaker)
    )
    assert left == [("failed", True), ("succeeded", True)]


async def test_jobs_elsewhere_or_ending_in_the_future_do_not_move_the_cycle(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """Security PJ-1: rows of the type on another queue (which the downloader's
    role could write on ``sources``) and ends in the future are ignored."""
    tick = _tick(registry)
    for ago, queue in ((timedelta(days=-3650), "default"), (timedelta(seconds=10), "sources")):
        await _schedule(sessionmaker, [tick])
        job = (await _jobs(sessionmaker))[-1]
        await _end(sessionmaker, job, JobState.SUCCEEDED, ago)
        async with sessionmaker() as db:
            await db.execute(update(Job).where(Job.id == job.id).values(queue=queue))
            await db.commit()
    assert await _schedule(sessionmaker, [tick]) == 1
    newest = (await _jobs(sessionmaker))[-1]
    async with sessionmaker() as db:
        assert newest.run_after <= await database_now(db)

    # Retention leaves the other queue's rows to their own owners.
    await _end(sessionmaker, newest, JobState.SUCCEEDED, timedelta(days=2))
    async with sessionmaker() as db:
        await db.execute(
            update(Job)
            .where(Job.queue == "sources")
            .values(finished_at=func.clock_timestamp() - timedelta(days=2))
        )
        assert await purge_periodic_jobs(db, [tick]) == 1
        await db.commit()
    assert [job.queue for job in await _jobs(sessionmaker)] == ["default", "sources"]


async def test_an_unfinished_job_on_another_queue_is_reported(
    registry: JobTypeRegistry, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """Its idempotency key blocks the next job, so the stall is logged."""
    tick = _tick(registry)
    await _schedule(sessionmaker, [tick])
    async with sessionmaker() as db:
        await db.execute(update(Job).values(queue="sources"))
        await db.commit()
    with capture_logs() as logs:
        assert await _schedule(sessionmaker, [tick]) == 0
    assert {
        "event": "periodic_job_on_another_queue",
        "job_type": "test.tick",
        "queue": "sources",
        "log_level": "error",
    } in logs
