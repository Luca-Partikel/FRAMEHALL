"""The downloader's database role (Security DL-1) covers what jobs on the
``sources`` queue do, and nothing else."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from framehall.config import Settings
from framehall.db.roles import DOWNLOADER_ROLE
from framehall.db.session import create_sessionmaker
from framehall.jobs.models import Job, JobEvent, JobState
from framehall.jobs.service import enqueue, purge_finished_jobs
from framehall.jobs.types import JobContext, JobType, JobTypeRegistry
from framehall.jobs.worker import Worker, WorkerConfig
from framehall.library.jobs import SCAN
from framehall.library.models import Library, LibraryKind, LibraryRoot, ScanState
from framehall.library.service import import_library, request_scan

Sessions = async_sessionmaker[AsyncSession]

# Every privilege the role has in the database. Migrations that grant more
# (framehall.db.roles.grant_to_downloader) add their tables here.
EXPECTED = {
    ("jobs", "SELECT"),
    ("jobs", "INSERT"),
    ("jobs", "UPDATE"),
    ("jobs", "DELETE"),
    ("job_events", "SELECT"),
    ("job_events", "INSERT"),
    ("libraries", "SELECT"),
    ("libraries", "UPDATE"),
    ("library_roots", "SELECT"),
    ("source_providers", "SELECT"),
    ("source_downloads", "SELECT"),
    ("source_downloads", "UPDATE"),
    ("source_import_roots", "SELECT"),
}


class Imported(BaseModel):
    folder: str


@pytest.fixture
async def downloader(downloader_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(downloader_url)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_the_role_has_exactly_its_grants(db_engine: AsyncEngine) -> None:
    async with db_engine.connect() as connection:
        rows = await connection.execute(
            text(
                """
                SELECT c.relname, p.privilege
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
                                        'REFERENCES', 'TRIGGER']) AS p(privilege)
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
                  AND has_table_privilege(:role, c.oid, p.privilege)
                """
            ),
            {"role": DOWNLOADER_ROLE},
        )
        assert {(table, privilege) for table, privilege in rows} == EXPECTED


@pytest.mark.parametrize(
    "table",
    [
        "users",
        "auth_sessions",
        "profiles",
        "audit_events",
        "server_instance",
        "media_items",
        "watch_progress",
        "playback_sessions",
    ],
)
async def test_the_role_cannot_read_accounts_or_the_catalogue(
    downloader: AsyncEngine, table: str
) -> None:
    async with downloader.connect() as connection:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await connection.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))  # noqa: S608 - fixed names


async def test_the_role_cannot_add_libraries_or_roots(downloader: AsyncEngine) -> None:
    async with downloader.connect() as connection:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await connection.execute(text("UPDATE library_roots SET path = '/etc' WHERE false"))
    async with downloader.connect() as connection:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await connection.execute(
                text("INSERT INTO libraries (id, name, kind) VALUES (:id, 'x', 'movies')"),
                {"id": uuid.uuid4()},
            )


async def test_a_worker_on_the_role_imports_and_asks_for_a_scan(
    downloader: AsyncEngine, db_engine: AsyncEngine, settings: Settings, media_dir: Path
) -> None:
    """The path of an import job: claim it, find the library of the import root,
    queue its scan, finish; then retention deletes the finished job."""
    root = media_dir / "Downloads"
    root.mkdir()
    admin: Sessions = create_sessionmaker(db_engine)
    async with admin() as db:
        library = Library(name="Downloads", kind=LibraryKind.VIDEOS)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str(root)))
        await db.commit()
        library_id = library.id

    registry = JobTypeRegistry()
    imports = JobType("test.import", Imported, queue="sources", registry=registry)

    @imports.handler
    async def handle(payload: Imported, context: JobContext) -> None:
        async with context.sessions() as db:
            target = await import_library(db, settings, Path(payload.folder))
            await request_scan(db, target)
            await db.commit()

    sessions: Sessions = create_sessionmaker(downloader)
    async with sessions() as db:
        job = await enqueue(db, imports, Imported(folder=str(root)))
        await db.commit()
    config = WorkerConfig(
        queues={"sources": 1},
        lease=timedelta(seconds=5),
        poll_interval=0.05,
        shutdown_grace=5.0,
        retention=None,
        progress_interval=1.0,
    )
    await Worker(sessions, config, registry=registry, name="downloader").run(burst=True)

    async with admin() as db:
        finished = await db.get_one(Job, job.id)
        assert finished.state == JobState.SUCCEEDED, finished.error
        scan = await db.scalar(select(Job).where(Job.type == SCAN.name))
        assert scan is not None
        assert scan.state == JobState.QUEUED
        stored = await db.get_one(Library, library_id)
        assert stored.scan_state == ScanState.QUEUED
        assert stored.scan_job_id == scan.id

    async with sessions() as db:
        assert await purge_finished_jobs(db, older_than=timedelta(0)) == 1
        await db.commit()
    async with admin() as db:
        assert await db.get(Job, job.id) is None
        assert await db.scalar(select(JobEvent).where(JobEvent.job_id == job.id)) is None
