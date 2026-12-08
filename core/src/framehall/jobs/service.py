"""Scheduling and controlling jobs: the interface other modules use.

These functions change the database through the caller's session and never
commit, so a job is created or changed in the same transaction as the work
that asks for it. After committing, call ``wake_workers`` to let idle workers
start at once; without it they find the job at their next poll.

Every new job, state change and cancel or pause request is announced to
administrators (``jobs.changed``) when the session commits, at most
``ANNOUNCE_BATCH`` jobs per event and each job once, as it was last. Sessions
without an event publisher (the downloader may not publish) announce nothing.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import structlog
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, func, select, text, tuple_
from sqlalchemy import event as sa_event
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from framehall.api.errors import AppError
from framehall.db.ids import uuid7
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import JOBS_CHANGED
from framehall.jobs.models import (
    ACTIVE_KEY_WHERE,
    ACTIVE_STATES,
    WAITING_STATES,
    Job,
    JobEvent,
    JobInterruption,
    JobState,
)
from framehall.jobs.types import JOB_TYPES, JobType, JobTypeRegistry, check_priority

log = structlog.get_logger(__name__)

# Redis pub/sub channel on which workers wait; the message is the queue name.
WAKE_CHANNEL = "framehall:jobs:wake"
_PENDING_WAKE = "framehall.jobs.pending_wake"
_IDEMPOTENCY_KEY_MAX = 200
_INSERT_ATTEMPTS = 3
# The idempotency key of the jobs that workers keep for periodic job types.
PERIODIC_KEY = "periodic"
# Succeeded periodic jobs are kept this long, or two cycles when that is longer.
PERIODIC_RETENTION = timedelta(days=1)
_PENDING_ANNOUNCE = "framehall.jobs.pending_announce"
# Jobs per ``jobs.changed`` event; a scan that queues thousands of jobs in one
# transaction sends one event per batch.
ANNOUNCE_BATCH = 100
# ``framehall.auth.permissions.Permission.JOBS_MANAGE``; the job framework does
# not import the authorisation modules.
JOBS_PERMISSION = "jobs.manage"

# Allowed transitions; ``None`` is a new job.
TRANSITIONS: dict[JobState | None, frozenset[JobState]] = {
    None: frozenset({JobState.QUEUED}),
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.PAUSED, JobState.CANCELLED}),
    JobState.RETRY_SCHEDULED: frozenset({JobState.RUNNING, JobState.PAUSED, JobState.CANCELLED}),
    JobState.PAUSED: frozenset({JobState.QUEUED, JobState.CANCELLED}),
    JobState.RUNNING: frozenset(
        {
            JobState.SUCCEEDED,
            JobState.FAILED,
            JobState.CANCELLED,
            JobState.PAUSED,
            JobState.RETRY_SCHEDULED,
            JobState.QUEUED,
        }
    ),
}


class JobNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "job_not_found", "No such job.")


class JobStateConflictError(AppError):
    def __init__(self, detail: str) -> None:
        super().__init__(409, "job_state_conflict", detail)


def _amount(value: object) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def safe_progress(progress: object) -> dict[str, float | None] | None:
    """``{current, total}`` when both are numbers (``total`` may be null), else ``None``.

    The downloader's database role can write the progress of its own jobs
    (Security JA-1): nothing but numbers leaves the server.
    """
    if not isinstance(progress, dict):
        return None
    current, total = progress.get("current"), progress.get("total")
    if not _amount(current) or not (total is None or _amount(total)):
        return None
    return {"current": current, "total": total}


def job_summary(
    job_id: uuid.UUID,
    job_type: str,
    queue: str,
    state: JobState,
    progress: dict[str, Any] | None,
    interruption: JobInterruption | None,
) -> dict[str, Any]:
    """What ``jobs.changed`` says about a job: codes and numbers, never payload text."""
    return {
        "id": str(job_id),
        "type": job_type,
        "queue": queue,
        "state": state.value,
        "progress": safe_progress(progress),
        "cancel_requested": interruption == JobInterruption.CANCEL,
        "pause_requested": interruption == JobInterruption.PAUSE,
    }


def announce(db: AsyncSession | Session, summary: dict[str, Any]) -> None:
    """Announce a job (``job_summary``) to administrators when ``db`` commits."""
    db.info.setdefault(_PENDING_ANNOUNCE, {})[summary["id"]] = summary


def announce_job(db: AsyncSession | Session, job: Job) -> None:
    announce(
        db, job_summary(job.id, job.type, job.queue, job.state, job.progress, job.interruption)
    )


@sa_event.listens_for(Session, "before_commit")
def _queue_announcements(session: Session) -> None:
    pending: dict[str, dict[str, Any]] = session.info.pop(_PENDING_ANNOUNCE, {})
    jobs = list(pending.values())
    for start in range(0, len(jobs), ANNOUNCE_BATCH):
        publish_after_commit(
            session,
            Event(
                JOBS_CHANGED,
                {"jobs": jobs[start : start + ANNOUNCE_BATCH]},
                Audience.with_permission(JOBS_PERMISSION),
            ),
        )


@sa_event.listens_for(Session, "after_rollback")
def _discard_announcements(session: Session) -> None:
    session.info.pop(_PENDING_ANNOUNCE, None)


async def database_now(db: AsyncSession) -> datetime:
    """The database clock: leases and schedules never depend on a process clock."""
    now: datetime | None = await db.scalar(select(func.clock_timestamp()))
    if now is None:  # pragma: no cover - clock_timestamp() is never NULL
        msg = "the database returned no time"
        raise RuntimeError(msg)
    return now


def transition(
    db: AsyncSession,
    job: Job,
    to_state: JobState,
    *,
    now: datetime,
    worker: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Move ``job`` to ``to_state`` and record the transition. The row must be locked."""
    if to_state not in TRANSITIONS.get(job.state, frozenset()):
        msg = f"job {job.id} cannot go from {job.state} to {to_state}"
        raise RuntimeError(msg)
    db.add(
        JobEvent(
            id=uuid7(),
            job_id=job.id,
            from_state=job.state,
            to_state=to_state,
            attempt=job.attempts,
            worker=worker,
            details=details or {},
        )
    )
    job.state = to_state
    if to_state != JobState.RUNNING:
        job.lease_owner = None
        job.lease_expires_at = None
        job.interruption = None
    if to_state.is_final:
        job.finished_at = now
    announce_job(db, job)


async def enqueue[P: BaseModel](
    db: AsyncSession,
    job_type: JobType[P],
    payload: P,
    *,
    priority: int | None = None,
    delay: timedelta | None = None,
    idempotency_key: str | None = None,
    created_by: uuid.UUID | None = None,
) -> Job:
    """Schedule a job, or return the unfinished job with the same idempotency key.

    Create jobs only in service functions that have checked the caller's
    permission and validated what the payload names (paths, URLs): workers
    trust payloads only as far as their own re-validation goes.
    """
    if not isinstance(payload, job_type.payload):
        msg = f"{job_type.name} expects a {job_type.payload.__name__} payload"
        raise TypeError(msg)
    if idempotency_key is not None and not 1 <= len(idempotency_key) <= _IDEMPOTENCY_KEY_MAX:
        msg = f"idempotency keys have 1 to {_IDEMPOTENCY_KEY_MAX} characters"
        raise ValueError(msg)
    values: dict[str, Any] = {
        "type": job_type.name,
        "queue": job_type.queue,
        "state": JobState.QUEUED.value,
        "priority": check_priority(job_type.priority if priority is None else priority),
        "payload": payload.model_dump(mode="json"),
        "max_attempts": job_type.max_attempts,
        "idempotency_key": idempotency_key,
        "created_by_user_id": created_by,
    }
    if delay is not None:
        values["run_after"] = func.clock_timestamp() + delay

    for _ in range(_INSERT_ATTEMPTS):
        job_id = uuid7()
        statement = insert(Job).values(id=job_id, **values)
        if idempotency_key is not None:
            statement = statement.on_conflict_do_nothing(
                index_elements=["type", "idempotency_key"], index_where=text(ACTIVE_KEY_WHERE)
            )
        inserted = await db.scalar(statement.returning(Job.id))
        if inserted is not None:
            job = await db.get_one(Job, inserted)
            db.add(
                JobEvent(
                    id=uuid7(), job_id=job.id, from_state=None, to_state=JobState.QUEUED, attempt=0
                )
            )
            await db.flush()
            db.info.setdefault(_PENDING_WAKE, set()).add(job.queue)
            announce_job(db, job)
            return job
        existing = await db.scalar(
            select(Job).where(
                Job.type == job_type.name,
                Job.idempotency_key == idempotency_key,
                Job.state.in_(ACTIVE_STATES),
            )
        )
        if existing is not None:
            return existing
        # The other job finished between the insert and the lookup: insert again.
    msg = "could not schedule the job: its idempotency key kept changing state"
    raise RuntimeError(msg)


async def schedule_periodic(db: AsyncSession, job_types: Sequence[JobType[Any]]) -> int:
    """Give every periodic type in ``job_types`` that has no unfinished job one,
    due ``every`` after its last job ended (at once when it never ran); returns
    how many were scheduled. Workers call this on every recovery pass; several
    workers may call it at once (the idempotency key keeps one job per type).

    Only ends on the type's own queue count, and an end in the future is
    ignored (Security PJ-1: the downloader's role may write rows on the
    ``sources`` queue; its database policy limits them to its own types).
    An unfinished job of the type on another queue still holds the key, so
    it stops the cycle until it ends: that is logged as an error.
    """
    periodic = {job_type.name: job_type for job_type in job_types if job_type.every is not None}
    if not periodic:
        return 0
    unfinished = await db.execute(
        select(Job.type, Job.queue).where(
            Job.type.in_(periodic),
            Job.idempotency_key == PERIODIC_KEY,
            Job.state.in_(ACTIVE_STATES),
        )
    )
    active: set[str] = set()
    for name, queue in unfinished.all():
        active.add(name)
        if queue != periodic[name].queue:
            log.error("periodic_job_on_another_queue", job_type=name, queue=queue)
    missing = [job_type for name, job_type in periodic.items() if name not in active]
    if not missing:
        return 0
    now = await database_now(db)
    ended = await db.execute(
        select(Job.type, func.max(Job.finished_at))
        .where(tuple_(Job.type, Job.queue).in_([(t.name, t.queue) for t in missing]))
        .where(Job.idempotency_key == PERIODIC_KEY, Job.finished_at <= now)
        .group_by(Job.type)
    )
    last: dict[str, datetime | None] = {name: finished for name, finished in ended.all()}
    for job_type in missing:
        every = job_type.every
        if every is None:  # pragma: no cover - filtered above
            continue
        finished = last.get(job_type.name)
        delay = max(finished + every - now, timedelta(0)) if finished else timedelta(0)
        await enqueue(
            db,
            job_type,
            job_type.payload(),
            idempotency_key=PERIODIC_KEY,
            delay=delay or None,
        )
    return len(missing)


async def purge_periodic_jobs(db: AsyncSession, job_types: Sequence[JobType[Any]]) -> int:
    """Delete succeeded jobs of periodic types older than ``PERIODIC_RETENTION``
    (or two cycles); failed and cancelled ones stay for the usual retention."""
    deleted = 0
    for job_type in job_types:
        if job_type.every is None:
            continue
        keep = max(PERIODIC_RETENTION, job_type.every * 2)
        result = await db.execute(
            delete(Job).where(
                Job.type == job_type.name,
                Job.queue == job_type.queue,
                Job.idempotency_key == PERIODIC_KEY,
                Job.state == JobState.SUCCEEDED,
                Job.finished_at < func.clock_timestamp() - keep,
            )
        )
        deleted += int(result.rowcount or 0)  # type: ignore[attr-defined]
    return deleted


async def wake_workers(db: AsyncSession, redis: Redis) -> None:
    """After a commit, wake workers for the queues that got jobs in this session."""
    queues: set[str] = db.info.pop(_PENDING_WAKE, set())
    for queue in sorted(queues):
        try:
            await redis.publish(WAKE_CHANNEL, queue)
        except (RedisError, OSError) as exc:
            # Workers poll as well; a lost wake-up only delays the job.
            log.warning("job_wakeup_failed", queue=queue, error=type(exc).__name__)
            return


async def get_job(db: AsyncSession, job_id: uuid.UUID, *, for_update: bool = False) -> Job:
    job = await db.get(
        Job, job_id, with_for_update=for_update or None, populate_existing=for_update
    )
    if job is None:
        raise JobNotFoundError
    return job


async def cancel_job(db: AsyncSession, job_id: uuid.UUID) -> Job:
    """Cancel a job. A running job is cancelled by its worker at its next heartbeat."""
    job = await get_job(db, job_id, for_update=True)
    if job.state.is_final:
        raise JobStateConflictError(f"The job has already {job.state.value}.")
    if job.state == JobState.RUNNING:
        job.interruption = JobInterruption.CANCEL
        announce_job(db, job)
    else:
        transition(db, job, JobState.CANCELLED, now=await database_now(db))
    await db.flush()
    return job


async def pause_job(
    db: AsyncSession, job_id: uuid.UUID, *, registry: JobTypeRegistry = JOB_TYPES
) -> Job:
    """Pause a waiting job, or ask the worker to pause a running job of a pausable type."""
    job = await get_job(db, job_id, for_update=True)
    if job.state in WAITING_STATES:
        transition(db, job, JobState.PAUSED, now=await database_now(db))
    elif job.state == JobState.RUNNING:
        job_type = registry.get(job.type)
        if job_type is None or not job_type.pausable:
            raise JobStateConflictError("This job cannot be paused while it runs.")
        job.interruption = JobInterruption.PAUSE
        announce_job(db, job)
    elif job.state != JobState.PAUSED:
        raise JobStateConflictError(f"The job has already {job.state.value}.")
    await db.flush()
    return job


async def resume_job(db: AsyncSession, job_id: uuid.UUID) -> Job:
    """Queue a paused job again; a pause still pending on a running job is withdrawn."""
    job = await get_job(db, job_id, for_update=True)
    if job.state == JobState.PAUSED:
        now = await database_now(db)
        transition(db, job, JobState.QUEUED, now=now)
        job.run_after = now
        db.info.setdefault(_PENDING_WAKE, set()).add(job.queue)
    elif job.state == JobState.RUNNING and job.interruption == JobInterruption.PAUSE:
        job.interruption = None
        announce_job(db, job)
    else:
        raise JobStateConflictError("The job is not paused.")
    await db.flush()
    return job


async def purge_finished_jobs(db: AsyncSession, *, older_than: timedelta) -> int:
    """Delete jobs (and their events) that finished more than ``older_than`` ago."""
    result = await db.execute(
        delete(Job).where(Job.finished_at < func.clock_timestamp() - older_than)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
