"""``jobs.changed``: administrators hear about new jobs, state changes and progress."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.auth.permissions import Permission
from framehall.db.session import create_sessionmaker
from framehall.events.bus import PUBLISHER, Event
from framehall.events.types import JOBS_CHANGED
from framehall.jobs import (
    JobContext,
    JobState,
    JobType,
    cancel_job,
    enqueue,
    pause_job,
    resume_job,
)
from framehall.jobs.service import (
    ANNOUNCE_BATCH,
    JOBS_PERMISSION,
    database_now,
    job_summary,
    transition,
)
from framehall.jobs.types import JobTypeRegistry
from framehall.jobs.worker import Worker
from tests.jobs.conftest import Note, fast_config, running, wait_for_state, wait_until

Sessions = async_sessionmaker[AsyncSession]


class RecordingPublisher:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def submit(self, events: Any) -> None:
        self.events.extend(events)

    def announced(self) -> list[list[dict[str, Any]]]:
        return [list(event.data["jobs"]) for event in self.events if event.type == JOBS_CHANGED]

    def states(self, job_id: uuid.UUID) -> list[tuple[str, Any, bool]]:
        return [
            (job["state"], job["progress"], job["cancel_requested"])
            for jobs in self.announced()
            for job in jobs
            if job["id"] == str(job_id)
        ]


@pytest.fixture
def publisher() -> RecordingPublisher:
    return RecordingPublisher()


@pytest.fixture
def announcing(db_engine: AsyncEngine, publisher: RecordingPublisher) -> Sessions:
    return create_sessionmaker(db_engine, info={PUBLISHER: publisher})


def test_the_audience_is_the_jobs_permission() -> None:
    assert Permission.JOBS_MANAGE.value == JOBS_PERMISSION


async def test_a_new_job_is_announced_after_commit_only(
    announcing: Sessions, publisher: RecordingPublisher, registry: JobTypeRegistry
) -> None:
    note = JobType("test.announce", Note, registry=registry)
    async with announcing() as db:
        job = await enqueue(db, note, Note(text="private words"))
        assert publisher.events == []
        await db.commit()
    [event] = publisher.events
    assert event.type == JOBS_CHANGED
    assert (event.audience.signed_in, event.audience.permission) == (True, "jobs.manage")
    assert event.data == {
        "jobs": [
            {
                "id": str(job.id),
                "type": "test.announce",
                "queue": "default",
                "state": "queued",
                "progress": None,
                "cancel_requested": False,
                "pause_requested": False,
            }
        ]
    }
    assert "private words" not in event.to_wire()

    async with announcing() as db:
        await enqueue(db, note, Note())
        await db.flush()
    # A session closed without commit announces nothing, and a rollback forgets
    # what it would have announced.
    assert len(publisher.events) == 1
    async with announcing() as db:
        await enqueue(db, note, Note())
        await db.rollback()
        kept = await enqueue(db, note, Note())
        await db.commit()
    assert [job["id"] for job in publisher.announced()[-1]] == [str(kept.id)]


async def test_jobs_of_one_transaction_are_announced_in_batches_once_each(
    announcing: Sessions, publisher: RecordingPublisher, registry: JobTypeRegistry
) -> None:
    note = JobType("test.many", Note, registry=registry)
    count = 2 * ANNOUNCE_BATCH + 50
    async with announcing() as db:
        jobs = [await enqueue(db, note, Note()) for _ in range(count)]
        await pause_job(db, jobs[0].id)
        await db.commit()
    batches = publisher.announced()
    assert [len(batch) for batch in batches] == [ANNOUNCE_BATCH, ANNOUNCE_BATCH, 50]
    announced = [job for batch in batches for job in batch]
    assert sorted(job["id"] for job in announced) == sorted(str(job.id) for job in jobs)
    # The job that changed twice is announced once, as it was at the commit.
    assert announced[0]["id"] == str(jobs[0].id)
    assert announced[0]["state"] == "paused"


async def test_running_progress_and_cancelling_are_announced(
    announcing: Sessions, publisher: RecordingPublisher, registry: JobTypeRegistry
) -> None:
    note = JobType("test.progress_events", Note, registry=registry)
    reported = asyncio.Event()

    @note.handler
    async def handle(payload: Note, context: JobContext) -> None:
        await context.report_progress(3, 8, "/srv/media/private/file.mkv")
        reported.set()
        await asyncio.sleep(30)

    async with announcing() as db:
        job_id = (await enqueue(db, note, Note())).id
        await db.commit()
    worker = Worker(announcing, fast_config(), registry=registry)
    async with running(worker):
        await asyncio.wait_for(reported.wait(), 5)
        await wait_until(lambda: len(publisher.states(job_id)) >= 3, within=5)
        async with announcing() as db:
            await cancel_job(db, job_id)
            await db.commit()
        await wait_for_state(announcing, job_id, JobState.CANCELLED)
        await wait_until(lambda: publisher.states(job_id)[-1][0] == "cancelled", within=5)

    progress = {"current": 3, "total": 8}
    assert publisher.states(job_id) == [
        ("queued", None, False),
        ("running", None, False),
        ("running", progress, False),
        ("running", progress, True),
        ("cancelled", progress, False),
    ]
    assert all("/srv/media" not in event.to_wire() for event in publisher.events)


async def test_pause_requests_on_running_jobs_are_announced(
    announcing: Sessions, publisher: RecordingPublisher, registry: JobTypeRegistry
) -> None:
    note = JobType("test.pausable", Note, registry=registry, pausable=True)
    async with announcing() as db:
        job = await enqueue(db, note, Note())
        now = await database_now(db)
        transition(db, job, JobState.RUNNING, now=now, worker="w1")
        job.lease_owner, job.lease_expires_at = "w1", now + timedelta(minutes=1)
        await db.commit()
    async with announcing() as db:
        await pause_job(db, job.id, registry=registry)
        await db.commit()
    async with announcing() as db:
        await resume_job(db, job.id)
        await db.commit()
    pauses = [
        entry["pause_requested"]
        for jobs in publisher.announced()
        for entry in jobs
        if entry["id"] == str(job.id)
    ]
    assert pauses == [False, True, False]


@pytest.mark.parametrize(
    ("progress", "shown"),
    [
        ({"current": 2, "total": 4, "message": "/srv/media/a.mkv"}, {"current": 2, "total": 4}),
        ({"current": 1.5, "total": None}, {"current": 1.5, "total": None}),
        ({"current": "abc"}, None),
        ({"current": 1, "total": "x"}, None),
        ({"current": False}, None),
        (None, None),
    ],
)
def test_only_numbers_are_announced_as_progress(progress: Any, shown: Any) -> None:
    """The downloader's role can write the progress of its jobs (Security JA-1)."""
    summary = job_summary(
        uuid.uuid4(), "sources.download", "sources", JobState.RUNNING, progress, None
    )
    assert summary["progress"] == shown
