"""The job worker: claims jobs, runs their handlers and keeps their leases (ADR-0005).

One worker process works on a set of queues, each with its own concurrency.
It claims ready jobs with ``SELECT ... FOR UPDATE SKIP LOCKED`` and takes a
lease on each; a heartbeat renews the leases every third of the lease time
and picks up cancel and pause requests. Any worker recovers jobs whose lease
expired (their worker crashed or lost the database): they are retried, or
fail once they used all attempts.

Redis only wakes idle workers (``framehall.jobs.service.WAKE_CHANNEL``);
without Redis, workers find new jobs by polling. All times come from the
database clock.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import os
import re
import secrets
import signal
import socket
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.api.errors import AppError
from framehall.config import Settings, get_settings
from framehall.events.hints import sessions_for_queue
from framehall.jobs.health import Health, write_health
from framehall.jobs.models import WAITING_STATES, Job, JobInterruption, JobState
from framehall.jobs.service import (
    WAKE_CHANNEL,
    announce,
    database_now,
    job_summary,
    purge_finished_jobs,
    purge_periodic_jobs,
    schedule_periodic,
    transition,
)
from framehall.jobs.types import (
    JOB_TYPES,
    JobContext,
    JobError,
    JobType,
    JobTypeRegistry,
    PermanentJobError,
    Progress,
    check_queue,
)
from framehall.sources.errors import SourceError

log = structlog.get_logger(__name__)

MAX_CONCURRENCY = 64
ERROR_MESSAGE_MAX = 500
INTERNAL_ERROR = "internal_error"
INTERNAL_ERROR_MESSAGE = (
    "The job failed because of an internal error. The server log has the details."
)
_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")
_RECOVERY_BATCH = 100
HEALTH_REPORT_INTERVAL = 1.0
_WORKER_NAME_MAX = 200
# Losing the database (or Redis) is an outage to ride out, not a bug.
_DATABASE_ERRORS = (DBAPIError, OSError)


@dataclass(frozen=True)
class WorkerConfig:
    """``queues`` maps each queue to the number of its jobs this worker runs at once."""

    queues: Mapping[str, int]
    lease: timedelta = timedelta(seconds=60)
    poll_interval: float = 5.0
    shutdown_grace: float = 30.0
    retention: timedelta | None = timedelta(days=30)
    purge_interval: float = 3600.0
    progress_interval: float = 1.0
    # Keep one job of each periodic job type on these queues (JobType ``every``).
    periodic_jobs: bool = True
    # Rewritten after every loop pass for `framehall worker --check` (framehall.jobs.health).
    health_file: Path | None = None

    def __post_init__(self) -> None:
        if not self.queues:
            msg = "a worker needs at least one queue"
            raise ValueError(msg)
        for queue, concurrency in self.queues.items():
            check_queue(queue)
            if not 1 <= concurrency <= MAX_CONCURRENCY:
                msg = f"concurrency of queue {queue!r} must be between 1 and {MAX_CONCURRENCY}"
                raise ValueError(msg)
        if self.lease <= timedelta(0) or self.poll_interval <= 0 or self.shutdown_grace < 0:
            msg = "lease and poll interval must be positive, the shutdown grace not negative"
            raise ValueError(msg)

    @property
    def heartbeat_interval(self) -> float:
        return self.lease.total_seconds() / 3

    @property
    def recovery_interval(self) -> float:
        return min(self.poll_interval, self.lease.total_seconds() / 2)


class Interrupt(enum.StrEnum):
    """Why a worker stopped a handler before it finished."""

    CANCEL = "cancel"
    PAUSE = "pause"
    SHUTDOWN = "shutdown"
    LOST = "lost"  # the lease is gone: another worker or an operator took over the job


@dataclass(eq=False)
class _Running:
    job_id: uuid.UUID
    queue: str
    job_type: JobType[Any]
    attempt: int
    task: asyncio.Task[None] | None = None
    interrupt: Interrupt | None = None
    finishing: bool = False
    progress: Progress | None = None
    progress_dirty: bool = False
    progress_written_at: float = 0.0  # the first report is written at once


def default_worker_name() -> str:
    name = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
    return name[-_WORKER_NAME_MAX:]


def error_details(kind: str, message: str, *, reason: str | None = None) -> dict[str, str]:
    details = {"type": kind, "message": message[:ERROR_MESSAGE_MAX]}
    if reason is not None and _REASON.fullmatch(reason):
        details["reason"] = reason
    return details


class Worker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        config: WorkerConfig,
        *,
        registry: JobTypeRegistry = JOB_TYPES,
        redis: Redis | None = None,
        name: str | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.config = config
        self._settings = settings
        self.name = (name or default_worker_name())[:_WORKER_NAME_MAX]
        self._sessionmaker = sessionmaker
        self._job_sessionmakers: dict[str, async_sessionmaker[AsyncSession]] = {}
        self._registry = registry
        self._redis = redis
        self._running: dict[uuid.UUID, _Running] = {}
        self._wake = asyncio.Event()
        self._log = log.bind(worker=self.name)
        self._health_reported = -HEALTH_REPORT_INTERVAL
        self._health_failing = False

    @property
    def running_jobs(self) -> int:
        return len(self._running)

    async def run(self, stop: asyncio.Event | None = None, *, burst: bool = False) -> None:
        """Work until ``stop`` is set (or, with ``burst``, until no job is ready)."""
        stop = stop or asyncio.Event()
        handled = {queue: self._registry.handled(queue) for queue in self.config.queues}
        self._log.info("worker_started", queues=dict(self.config.queues), job_types=handled)
        if not any(handled.values()):
            self._log.warning("worker_has_no_job_types")
        helpers = [asyncio.create_task(self._heartbeat_loop(), name="job-heartbeat")]
        if self._redis is not None:
            helpers.append(asyncio.create_task(self._listen(), name="job-wakeups"))
        stop_waiter = asyncio.create_task(stop.wait())
        stop_waiter.add_done_callback(lambda _: self._wake.set())
        next_recovery = 0.0
        next_purge = 0.0
        database_down = False
        try:
            while not stop.is_set():
                self._wake.clear()
                try:
                    now = time.monotonic()
                    if now >= next_recovery:
                        await self.recover_expired()
                        await self.schedule_periodic()
                        next_recovery = now + self.config.recovery_interval
                    if self.config.retention is not None and now >= next_purge:
                        await self._purge(self.config.retention)
                        next_purge = now + self.config.purge_interval
                    claimed = await self._fill()
                except _DATABASE_ERRORS as exc:
                    if not database_down:
                        self._log.warning("worker_database_unavailable", error=type(exc).__name__)
                        database_down = True
                    claimed = 0
                else:
                    if database_down:
                        self._log.info("worker_database_restored")
                        database_down = False
                if burst and claimed == 0 and not self._running:
                    break
                await self._report_health(database_available=not database_down)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), self.config.poll_interval)
        finally:
            await self._shutdown()
            stop_waiter.cancel()
            for helper in helpers:
                helper.cancel()
            await asyncio.gather(stop_waiter, *helpers, return_exceptions=True)
            self._log.info("worker_stopped")

    # Claiming and running

    async def _fill(self) -> int:
        claimed = 0
        for queue, concurrency in self.config.queues.items():
            free = concurrency - sum(1 for job in self._running.values() if job.queue == queue)
            types = self._registry.handled(queue)
            if free > 0 and types:
                claimed += await self._claim(queue, types, free)
        return claimed

    async def _claim(self, queue: str, types: list[str], limit: int) -> int:
        async with self._sessionmaker() as db:
            now = await database_now(db)
            jobs = list(
                await db.scalars(
                    select(Job)
                    .where(
                        Job.queue == queue,
                        Job.state.in_(WAITING_STATES),
                        Job.run_after <= now,
                        Job.type.in_(types),
                    )
                    .order_by(Job.priority.desc(), Job.run_after, Job.id)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            started: list[tuple[_Running, dict[str, Any], int]] = []
            for job in jobs:
                job_type = self._registry.get(job.type)
                if job_type is None:  # pragma: no cover - filtered by type above
                    continue
                job.attempts += 1
                transition(db, job, JobState.RUNNING, now=now, worker=self.name)
                job.lease_owner = self.name
                job.lease_expires_at = now + self.config.lease
                job.started_at = now
                running = _Running(job.id, queue, job_type, job.attempts)
                started.append((running, dict(job.payload), job.max_attempts))
            await db.commit()
        for running, payload, max_attempts in started:
            self._log.info(
                "job_started",
                job_id=str(running.job_id),
                job_type=running.job_type.name,
                attempt=running.attempt,
            )
            running.task = asyncio.create_task(
                self._execute(running, payload, max_attempts), name=f"job-{running.job_id}"
            )
            running.task.add_done_callback(lambda _: self._wake.set())
            self._running[running.job_id] = running
        return len(started)

    def _job_sessions(self, queue: str) -> async_sessionmaker[AsyncSession]:
        """Sessions for the jobs of ``queue``: what they announce goes out as
        hints on that queue's channel (framehall.events.hints)."""
        if queue not in self._job_sessionmakers:
            self._job_sessionmakers[queue] = sessions_for_queue(self._sessionmaker, queue)
        return self._job_sessionmakers[queue]

    async def _execute(self, running: _Running, payload: dict[str, Any], max_attempts: int) -> None:
        job_type = running.job_type
        context = JobContext(
            job_id=running.job_id,
            job_type=job_type.name,
            attempt=running.attempt,
            max_attempts=max_attempts,
            sessions=self._job_sessions(running.queue),
            _report=lambda progress: self._report_progress(running, progress),
            _settings=lambda: self._settings or get_settings(),
        )
        try:
            try:
                parsed = job_type.parse(payload)
            except ValidationError as exc:
                fields = sorted({".".join(map(str, error["loc"])) for error in exc.errors()})
                message = f"The payload does not match {job_type.payload.__name__}: {fields}"
                await self._fail(running, error_details("invalid_payload", message), retry=False)
                return
            try:
                handler = job_type.call(parsed, context)
                timeout = job_type.timeout
                result = await (
                    asyncio.wait_for(handler, timeout.total_seconds()) if timeout else handler
                )
            except asyncio.CancelledError:
                if running.interrupt is None:
                    raise
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
                running.finishing = True
                await self._interrupted(running)
                return
            except PermanentJobError as exc:
                running.finishing = True
                await self._fail(running, error_details(exc.code, exc.message), retry=False)
                return
            except TimeoutError:
                running.finishing = True
                message = f"The job ran longer than its timeout ({job_type.timeout})."
                await self._fail(running, error_details("timeout", message), retry=True)
                return
            except Exception as exc:  # every handler failure is recorded on the job
                running.finishing = True
                # The traceback stays in the server log; the job keeps a safe summary.
                self._log.warning(
                    "job_handler_failed",
                    job_id=str(running.job_id),
                    job_type=job_type.name,
                    error=type(exc).__name__,
                    exc_info=exc,
                )
                await self._fail(running, describe_failure(exc), retry=True)
                return
            running.finishing = True
            await self._succeed(running, result)
        except _DATABASE_ERRORS as exc:
            # The outcome is lost; the lease expires and another attempt runs.
            self._log.error(
                "job_outcome_not_saved", job_id=str(running.job_id), error=type(exc).__name__
            )
        finally:
            self._running.pop(running.job_id, None)

    async def _locked_own_job(self, db: AsyncSession, running: _Running) -> Job | None:
        job = await db.get(Job, running.job_id, with_for_update=True, populate_existing=True)
        if job is None or job.state != JobState.RUNNING or job.lease_owner != self.name:
            self._log.warning("job_lease_lost", job_id=str(running.job_id))
            return None
        if running.progress is not None and running.progress_dirty:
            job.progress = running.progress.as_json()
        return job

    async def _succeed(self, running: _Running, result: BaseModel | None) -> None:
        async with self._sessionmaker() as db:
            job = await self._locked_own_job(db, running)
            if job is None:
                return
            job.result = None if result is None else result.model_dump(mode="json")
            transition(db, job, JobState.SUCCEEDED, now=await database_now(db), worker=self.name)
            await db.commit()
        self._log.info("job_succeeded", job_id=str(running.job_id), job_type=running.job_type.name)

    async def _fail(self, running: _Running, error: dict[str, str], *, retry: bool) -> None:
        async with self._sessionmaker() as db:
            job = await self._locked_own_job(db, running)
            if job is None:
                return
            now = await database_now(db)
            job.error = error
            if retry and job.attempts < job.max_attempts:
                delay = running.job_type.backoff(job.attempts)
                details = {"error": error["type"], "retry_in_seconds": round(delay.total_seconds())}
                transition(
                    db, job, JobState.RETRY_SCHEDULED, now=now, worker=self.name, details=details
                )
                job.run_after = now + delay
                event = "job_retry_scheduled"
            else:
                details = {"error": error["type"]}
                transition(db, job, JobState.FAILED, now=now, worker=self.name, details=details)
                event = "job_failed"
            await db.commit()
        self._log.warning(
            event,
            job_id=str(running.job_id),
            job_type=running.job_type.name,
            attempt=running.attempt,
            error=error["type"],
        )

    async def _interrupted(self, running: _Running) -> None:
        if running.interrupt == Interrupt.LOST:
            self._log.warning("job_abandoned", job_id=str(running.job_id))
            return
        async with self._sessionmaker() as db:
            job = await self._locked_own_job(db, running)
            if job is None:
                return
            now = await database_now(db)
            # A cancel or pause request wins over a local shutdown.
            requested = job.interruption
            reason = requested or running.interrupt or Interrupt.SHUTDOWN
            details = {"interrupted_by": reason.value}
            if requested == JobInterruption.CANCEL:
                transition(db, job, JobState.CANCELLED, now=now, worker=self.name, details=details)
            elif requested == JobInterruption.PAUSE:
                transition(db, job, JobState.PAUSED, now=now, worker=self.name, details=details)
                job.attempts -= 1  # pausing does not use up an attempt
            else:
                transition(db, job, JobState.QUEUED, now=now, worker=self.name, details=details)
                job.attempts -= 1  # nor does a worker shutting down
                job.run_after = now
            state = job.state
            await db.commit()
        self._log.info(
            "job_interrupted",
            job_id=str(running.job_id),
            job_type=running.job_type.name,
            state=state.value,
        )

    def _interrupt(self, running: _Running, reason: Interrupt) -> None:
        if running.finishing or running.interrupt is not None or running.task is None:
            return
        running.interrupt = reason
        running.task.cancel()

    # Progress and leases

    async def _report_progress(self, running: _Running, progress: Progress) -> None:
        running.progress = progress
        running.progress_dirty = True
        if time.monotonic() - running.progress_written_at >= self.config.progress_interval:
            await self._write_progress(running)

    async def _write_progress(self, running: _Running) -> None:
        if running.progress is None:
            return
        running.progress_dirty = False
        running.progress_written_at = time.monotonic()
        progress = running.progress.as_json()
        try:
            async with self._sessionmaker() as db:
                updated = await db.execute(
                    update(Job)
                    .where(
                        Job.id == running.job_id,
                        Job.lease_owner == self.name,
                        Job.state == JobState.RUNNING,
                    )
                    .values(progress=progress)
                    .returning(Job.interruption)
                    .execution_options(synchronize_session=False)
                )
                for (interruption,) in updated.all():
                    announce(
                        db,
                        job_summary(
                            running.job_id,
                            running.job_type.name,
                            running.queue,
                            JobState.RUNNING,
                            progress,
                            interruption,
                        ),
                    )
                await db.commit()
        except _DATABASE_ERRORS as exc:
            running.progress_dirty = True
            self._log.warning("job_progress_not_saved", error=type(exc).__name__)

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(self.config.heartbeat_interval)
            try:
                await self.heartbeat()
            except _DATABASE_ERRORS as exc:
                self._log.warning("job_heartbeat_failed", error=type(exc).__name__)

    async def heartbeat(self) -> None:
        """Renew the leases of running jobs and act on cancel and pause requests."""
        active = [job for job in self._running.values() if not job.finishing and not job.interrupt]
        if not active:
            return
        async with self._sessionmaker() as db:
            now = await database_now(db)
            rows = await db.execute(
                update(Job)
                .where(
                    Job.id.in_([job.job_id for job in active]),
                    Job.lease_owner == self.name,
                    Job.state == JobState.RUNNING,
                )
                .values(lease_expires_at=now + self.config.lease)
                .returning(Job.id, Job.interruption)
                .execution_options(synchronize_session=False)
            )
            renewed: dict[uuid.UUID, JobInterruption | None] = {row[0]: row[1] for row in rows}
            await db.commit()
        for job in active:
            if job.progress_dirty and job.job_id in renewed:
                await self._write_progress(job)
        for job in active:
            if job.job_id not in renewed:
                self._interrupt(job, Interrupt.LOST)
            elif (requested := renewed[job.job_id]) is not None:
                self._interrupt(job, Interrupt(requested.value))

    async def recover_expired(self) -> int:
        """Retry or fail running jobs whose lease expired; returns how many were recovered."""
        async with self._sessionmaker() as db:
            now = await database_now(db)
            jobs = list(
                await db.scalars(
                    select(Job)
                    .where(Job.state == JobState.RUNNING, Job.lease_expires_at < now)
                    .order_by(Job.lease_expires_at)
                    .limit(_RECOVERY_BATCH)
                    .with_for_update(skip_locked=True)
                )
            )
            for job in jobs:
                details = {"reason": "lease_expired", "previous_worker": job.lease_owner}
                message = "The worker running this job stopped responding."
                if job.interruption == JobInterruption.CANCEL:
                    transition(
                        db, job, JobState.CANCELLED, now=now, worker=self.name, details=details
                    )
                elif job.interruption == JobInterruption.PAUSE:
                    transition(db, job, JobState.PAUSED, now=now, worker=self.name, details=details)
                    job.attempts -= 1
                elif job.attempts >= job.max_attempts:
                    job.error = error_details("lease_expired", message)
                    transition(db, job, JobState.FAILED, now=now, worker=self.name, details=details)
                else:
                    job.error = error_details("lease_expired", message)
                    transition(
                        db,
                        job,
                        JobState.RETRY_SCHEDULED,
                        now=now,
                        worker=self.name,
                        details=details,
                    )
                    job.run_after = now
                self._log.warning(
                    "job_lease_expired",
                    job_id=str(job.id),
                    job_type=job.type,
                    previous_worker=details["previous_worker"],
                    state=job.state.value,
                )
            await db.commit()
        return len(jobs)

    # Wake-ups, housekeeping and shutdown

    async def _listen(self) -> None:
        if self._redis is None:  # pragma: no cover - only started with Redis
            return
        unavailable = False
        while True:
            pubsub = self._redis.pubsub()
            try:
                await pubsub.subscribe(WAKE_CHANNEL)
                if unavailable:
                    self._log.info("job_wakeups_restored")
                    unavailable = False
                async for message in pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    # Anyone allowed to publish on the channel (the downloader)
                    # could send any bytes: an odd message is no queue name.
                    data = message.get("data")
                    queue = data.decode(errors="replace") if isinstance(data, bytes) else str(data)
                    if queue in self.config.queues:
                        self._wake.set()
            except (RedisError, OSError) as exc:
                if not unavailable:
                    self._log.warning("job_wakeups_unavailable", error=type(exc).__name__)
                    unavailable = True
                await asyncio.sleep(self.config.poll_interval)
            except Exception as exc:
                # The listener must outlive any message. Polling still finds
                # jobs meanwhile; listen again after a pause.
                self._log.warning("job_wakeups_failed", error=type(exc).__name__)
                await asyncio.sleep(self.config.poll_interval)
            finally:
                with contextlib.suppress(RedisError, OSError):
                    await pubsub.aclose()

    async def _report_health(self, *, database_available: bool) -> None:
        path = self.config.health_file
        now = time.monotonic()
        if path is None or now - self._health_reported < HEALTH_REPORT_INTERVAL:
            return
        self._health_reported = now
        health = Health(
            at=time.time(),
            pid=os.getpid(),
            database_available=database_available,
            running_jobs=len(self._running),
        )
        try:
            await asyncio.to_thread(write_health, path, health)
        except OSError as exc:
            if not self._health_failing:
                self._log.warning("worker_health_not_written", error=exc.strerror)
            self._health_failing = True
        else:
            self._health_failing = False

    async def schedule_periodic(self) -> int:
        """Schedule the missing jobs of periodic types on this worker's queues."""
        job_types = self._registry.periodic(self.config.queues)
        if not self.config.periodic_jobs or not job_types:
            return 0
        async with self._sessionmaker() as db:
            scheduled = await schedule_periodic(db, job_types)
            await db.commit()
        if scheduled:
            self._log.debug("periodic_jobs_scheduled", jobs=scheduled)
        return scheduled

    async def _purge(self, retention: timedelta) -> None:
        async with self._sessionmaker() as db:
            deleted = await purge_finished_jobs(db, older_than=retention)
            deleted += await purge_periodic_jobs(db, self._registry.periodic(self.config.queues))
            await db.commit()
        if deleted:
            self._log.info("jobs_purged", deleted=deleted)

    async def _shutdown(self) -> None:
        tasks = [job.task for job in self._running.values() if job.task is not None]
        if not tasks:
            return
        self._log.info("worker_draining", jobs=len(tasks), grace=self.config.shutdown_grace)
        _, pending = await asyncio.wait(tasks, timeout=self.config.shutdown_grace)
        for job in list(self._running.values()):
            if job.task in pending:
                self._interrupt(job, Interrupt.SHUTDOWN)
        await asyncio.gather(*tasks, return_exceptions=True)


def describe_failure(exc: Exception) -> dict[str, str]:
    """What the job records about a handler exception: never the text of an unknown one.

    Only exceptions that declare a public code and message keep them. Any other
    text can carry SQL parameters, tokens, URLs or server paths.
    """
    if isinstance(exc, SourceError):
        # A stable reason code, such as item_unavailable's sign_in_required;
        # free text in ``reason`` does not match the pattern and is left out.
        reason = getattr(exc, "reason", None)
        return error_details(
            exc.code, exc.message, reason=str(reason) if isinstance(reason, str) else None
        )
    if isinstance(exc, JobError):
        return error_details(exc.code, exc.message)
    if isinstance(exc, AppError):
        return error_details(exc.code, exc.detail or exc.title)
    return error_details(INTERNAL_ERROR, INTERNAL_ERROR_MESSAGE)


async def run_worker(
    sessionmaker: async_sessionmaker[AsyncSession],
    config: WorkerConfig,
    *,
    registry: JobTypeRegistry,
    redis: Redis | None,
    burst: bool = False,
    settings: Settings | None = None,
) -> None:
    """Run a worker until SIGTERM or SIGINT (or, with ``burst``, until no job is ready)."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    try:
        worker = Worker(sessionmaker, config, registry=registry, redis=redis, settings=settings)
        await worker.run(stop, burst=burst)
    finally:
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(signum)
