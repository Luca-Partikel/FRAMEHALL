"""Recovering jobs whose worker crashed: lease expiry (WP-B5, ADR-0005)."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.jobs import JobContext, JobState, JobType, enqueue
from framehall.jobs.types import JobTypeRegistry
from framehall.jobs.worker import Worker
from tests.jobs.conftest import (
    Note,
    events,
    fast_config,
    load,
    running,
    wait_for_state,
    wait_until,
)

Sessions = async_sessionmaker[AsyncSession]
CORE = Path(__file__).resolve().parents[2]


async def _stranded(
    sessionmaker: Sessions,
    job_type: JobType[Note],
    *,
    attempts: int = 1,
    lease_left: timedelta = timedelta(seconds=-1),
    interruption: str | None = None,
) -> uuid.UUID:
    """A job left running by a worker named "crashed"."""
    async with sessionmaker() as db:
        job = await enqueue(db, job_type, Note())
        await db.execute(
            text(
                "UPDATE jobs SET state = 'running', attempts = :attempts, lease_owner = 'crashed', "
                "lease_expires_at = now() + :left, started_at = now(), "
                "interruption = :interruption WHERE id = :id"
            ),
            {"attempts": attempts, "left": lease_left, "interruption": interruption, "id": job.id},
        )
        await db.commit()
        return job.id


def _succeeding(
    registry: JobTypeRegistry, name: str = "test.block", **options: object
) -> JobType[Note]:
    job_type = JobType(name, Note, registry=registry, **options)  # type: ignore[arg-type]

    @job_type.handler
    async def handle(payload: Note, context: JobContext) -> None:
        return None

    return job_type


async def test_an_expired_lease_is_retried_by_another_worker(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    block = _succeeding(registry, max_attempts=3)
    job_id = await _stranded(sessionmaker, block)
    await Worker(sessionmaker, fast_config(), registry=registry, name="rescuer").run(burst=True)

    stored = await load(sessionmaker, job_id)
    assert stored.state == JobState.SUCCEEDED
    assert stored.attempts == 2
    assert stored.error is not None
    assert stored.error["type"] == "lease_expired"
    history = await events(sessionmaker, job_id)
    recovered = history[1]
    assert (recovered.from_state, recovered.to_state) == (
        JobState.RUNNING,
        JobState.RETRY_SCHEDULED,
    )
    assert recovered.details == {"reason": "lease_expired", "previous_worker": "crashed"}
    assert recovered.worker == "rescuer"


async def test_an_expired_lease_on_the_last_attempt_fails_the_job(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    block = _succeeding(registry, max_attempts=2)
    job_id = await _stranded(sessionmaker, block, attempts=2)
    recovered = await Worker(sessionmaker, fast_config(), registry=registry).recover_expired()
    assert recovered == 1
    stored = await load(sessionmaker, job_id)
    assert stored.state == JobState.FAILED
    assert stored.error is not None
    assert stored.error["type"] == "lease_expired"
    assert stored.lease_owner is None


@pytest.mark.parametrize(
    ("interruption", "state", "attempts"),
    [("cancel", JobState.CANCELLED, 1), ("pause", JobState.PAUSED, 0)],
)
async def test_an_expired_lease_honours_a_pending_request(
    sessionmaker: Sessions,
    registry: JobTypeRegistry,
    interruption: str,
    state: JobState,
    attempts: int,
) -> None:
    block = _succeeding(registry, pausable=True)
    job_id = await _stranded(sessionmaker, block, interruption=interruption)
    await Worker(sessionmaker, fast_config(), registry=registry).recover_expired()
    stored = await load(sessionmaker, job_id)
    assert stored.state == state
    assert stored.attempts == attempts
    assert stored.interruption is None


async def test_live_leases_are_left_alone(
    sessionmaker: Sessions, registry: JobTypeRegistry
) -> None:
    block = _succeeding(registry)
    job_id = await _stranded(sessionmaker, block, lease_left=timedelta(hours=1))
    assert await Worker(sessionmaker, fast_config(), registry=registry).recover_expired() == 0
    stored = await load(sessionmaker, job_id)
    assert stored.state == JobState.RUNNING
    assert stored.lease_owner == "crashed"


async def test_a_killed_worker_process_is_recovered(
    sessionmaker: Sessions, registry: JobTypeRegistry, database_url: str, tmp_path: Path
) -> None:
    """Kill -9 a worker while it runs a job; another worker finishes it after the lease."""
    block = _succeeding(registry)
    async with sessionmaker() as db:
        job = await enqueue(db, block, Note())
        await db.commit()

    marker = tmp_path / "running"
    env = {key: value for key, value in os.environ.items() if not key.startswith("FRAMEHALL_")}
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tests.jobs.crash_worker",
        database_url,
        str(marker),
        cwd=CORE,
        env=env,
    )
    try:
        await wait_until(marker.exists, within=20)
        assert marker.read_text(encoding="utf-8") == str(job.id)
        held = await load(sessionmaker, job.id)
        assert held.state == JobState.RUNNING
        assert held.lease_owner == "doomed"
        process.send_signal(signal.SIGKILL)
        assert await asyncio.wait_for(process.wait(), 10) == -signal.SIGKILL
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

    # Nothing changed when the process died; the lease (2 s) runs out.
    assert (await load(sessionmaker, job.id)).state == JobState.RUNNING
    async with running(Worker(sessionmaker, fast_config(), registry=registry, name="rescuer")):
        stored = await wait_for_state(sessionmaker, job.id, JobState.SUCCEEDED, within=10)
    assert stored.attempts == 2
    history = await events(sessionmaker, job.id)
    assert [(event.to_state.value, event.worker) for event in history] == [
        ("queued", None),
        ("running", "doomed"),
        ("retry_scheduled", "rescuer"),
        ("running", "rescuer"),
        ("succeeded", "rescuer"),
    ]
    assert history[2].details["previous_worker"] == "doomed"
