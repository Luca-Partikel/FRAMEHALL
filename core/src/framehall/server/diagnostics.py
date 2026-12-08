"""What administrators see about the running server (WP-B7).

``/api/v1/system/diagnostics`` collects what helps when something does not
work: the database schema against the installed migrations, Valkey, whether
profile pictures can be read safely (Landlock and the system call filter,
Security AV-1/AV-8), the job queues and free space in the data folders that
Core can see. Every check has a time limit; a failed check says only that it
failed (the log has the reason), never a connection string or a secret.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

import structlog
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall import __version__, sandbox
from framehall.config import DATA_FOLDERS, Settings
from framehall.db.migrations import database_revisions, script_heads
from framehall.jobs.models import FINAL_STATES, Job, JobState
from framehall.server.models import ServerInstance

log = structlog.get_logger(__name__)

CHECK_TIMEOUT_SECONDS: Final = 2.0
# Failed jobs are counted for this long.
FAILED_WINDOW: Final = timedelta(days=1)

Status = Literal["ok", "error"]


class DatabaseCheck(BaseModel):
    status: Status
    server_version: str | None = Field(description="PostgreSQL's version, when reachable.")
    revisions: list[str] = Field(description="Migration revisions of the database.")
    expected_revisions: list[str] = Field(description="Revisions this Core version needs.")


class ServiceCheck(BaseModel):
    status: Status


class PictureCheck(BaseModel):
    status: Literal["ok", "unavailable"] = Field(
        description="`unavailable`: profile picture uploads answer 503 on this machine."
    )
    landlock_abi: int = Field(description="0 when the kernel has no Landlock.")
    machine: str


class QueueCount(BaseModel):
    queue: str
    queued: int = Field(description="Waiting, including retries that are due later.")
    running: int
    paused: int
    failed_last_day: int


class StorageSpace(BaseModel):
    folder: str = Field(description="A folder of the data directory, by name.")
    free_bytes: int
    total_bytes: int


class Diagnostics(BaseModel):
    version: str
    server_id: uuid.UUID | None
    checked_at: datetime
    database: DatabaseCheck
    valkey: ServiceCheck
    profile_pictures: PictureCheck
    jobs: list[QueueCount] = Field(description="Queues with unfinished or recently failed jobs.")
    storage: list[StorageSpace]


async def _timed[T](name: str, check: Callable[[], Awaitable[T]]) -> T | None:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            return await check()
    except Exception as error:
        log.warning("diagnostics_check_failed", check=name, reason=type(error).__name__)
        return None


async def _database(engine: AsyncEngine) -> tuple[str, list[str], uuid.UUID | None]:
    async with engine.connect() as connection:
        version = str(await connection.scalar(text("SHOW server_version")))
        revisions = sorted(await database_revisions(connection))
        server_id = await connection.scalar(select(ServerInstance.id))
    return version, revisions, server_id


async def _queues(engine: AsyncEngine) -> list[QueueCount]:
    since = datetime.now(UTC) - FAILED_WINDOW
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                select(Job.queue, Job.state, func.count())
                .where(
                    Job.state.not_in(list(FINAL_STATES))
                    | ((Job.state == JobState.FAILED) & (Job.finished_at >= since))
                )
                .group_by(Job.queue, Job.state)
            )
        ).all()
    counts: dict[str, dict[JobState, int]] = {}
    for queue, state, count in rows:
        counts.setdefault(queue, {})[JobState(state)] = int(count)
    return [
        QueueCount(
            queue=queue,
            queued=states.get(JobState.QUEUED, 0) + states.get(JobState.RETRY_SCHEDULED, 0),
            running=states.get(JobState.RUNNING, 0),
            paused=states.get(JobState.PAUSED, 0),
            failed_last_day=states.get(JobState.FAILED, 0),
        )
        for queue, states in sorted(counts.items())
    ]


async def _ping(redis: Redis) -> bool:
    await redis.ping()
    return True


def _storage(settings: Settings) -> list[StorageSpace]:
    spaces = []
    for folder in DATA_FOLDERS:
        try:
            info = os.statvfs(settings.data_dir / folder)
        except OSError:
            continue  # not mounted in this container
        spaces.append(
            StorageSpace(
                folder=folder,
                free_bytes=info.f_bavail * info.f_frsize,
                total_bytes=info.f_blocks * info.f_frsize,
            )
        )
    return spaces


async def collect(settings: Settings, engine: AsyncEngine, redis: Redis) -> Diagnostics:
    database, queues, valkey = await asyncio.gather(
        _timed("database", lambda: _database(engine)),
        _timed("jobs", lambda: _queues(engine)),
        _timed("valkey", lambda: _ping(redis)),
    )
    expected = sorted(script_heads())
    version, revisions, server_id = database or (None, [], None)
    abi = sandbox.landlock_abi()
    return Diagnostics(
        version=__version__,
        server_id=server_id,
        checked_at=datetime.now(UTC),
        database=DatabaseCheck(
            status="ok" if database is not None and revisions == expected else "error",
            server_version=version,
            revisions=revisions,
            expected_revisions=expected,
        ),
        valkey=ServiceCheck(status="ok" if valkey else "error"),
        profile_pictures=PictureCheck(
            status="ok" if sandbox.available() else "unavailable",
            landlock_abi=abi,
            machine=os.uname().machine,
        ),
        jobs=queues or [],
        storage=await asyncio.to_thread(_storage, settings),
    )
