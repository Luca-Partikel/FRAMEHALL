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
from sqlalchemy.exc import DBAPIError, ProgrammingError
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
from framehall.jobs.registry import load_job_types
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


# Column privileges on top of EXPECTED (Security DR-2): the scan bookkeeping only.
EXPECTED_COLUMNS = {
    ("libraries", "scan_state", "UPDATE"),
    ("libraries", "scan_job_id", "UPDATE"),
    ("libraries", "scan_again", "UPDATE"),
    ("libraries", "updated_at", "UPDATE"),
}


async def test_the_role_changes_only_the_scan_columns_of_libraries(
    db_engine: AsyncEngine, downloader: AsyncEngine
) -> None:
    async with db_engine.connect() as connection:
        rows = await connection.execute(
            text(
                """
                SELECT c.relname, a.attname, p.privilege
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES'])
                    AS p(privilege)
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')
                  AND has_column_privilege(:role, c.oid, a.attnum, p.privilege)
                  AND NOT has_table_privilege(:role, c.oid, p.privilege)
                """
            ),
            {"role": DOWNLOADER_ROLE},
        )
        assert {tuple(row) for row in rows} == EXPECTED_COLUMNS
    for statement in (
        "UPDATE libraries SET name = 'x' WHERE false",
        "UPDATE libraries SET kind = 'music' WHERE false",
    ):
        async with downloader.connect() as connection:
            with pytest.raises(ProgrammingError, match="permission denied"):
                await connection.execute(text(statement))


async def _job(db: AsyncSession, queue: str, job_type: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    await db.execute(
        text(
            "INSERT INTO jobs (id, type, queue, state, priority, payload, max_attempts) "
            "VALUES (:id, :type, :queue, 'queued', 0, '{}', 1)"
        ),
        {"id": job_id, "type": job_type, "queue": queue},
    )
    await db.execute(
        text(
            "INSERT INTO job_events (id, job_id, to_state, attempt) "
            "VALUES (:id, :job_id, 'queued', 0)"
        ),
        {"id": uuid.uuid4(), "job_id": job_id},
    )
    return job_id


async def test_the_role_sees_and_changes_only_its_own_jobs(
    db_engine: AsyncEngine, downloader: AsyncEngine
) -> None:
    """Security DR-1: no reading other payloads, cancelling others' runs or
    feeding jobs to the workers that run as the tables' owner."""
    async with create_sessionmaker(db_engine)() as db:
        own = await _job(db, "sources", "sources.download")
        scan = await _job(db, "media", "library.scan")
        media = await _job(db, "media", "library.keyframes")
        transcode = await _job(db, "transcode", "media.stream")
        await db.commit()

    async with downloader.connect() as connection:
        visible = set(await connection.scalars(text("SELECT id FROM jobs")))
        assert visible == {own, scan}
        events = set(await connection.scalars(text("SELECT job_id FROM job_events")))
        assert events == {own, scan}
        for other in (scan, media, transcode):
            changed = await connection.execute(
                text("UPDATE jobs SET priority = 9 WHERE id = :id"), {"id": other}
            )
            assert changed.rowcount == 0
            deleted = await connection.execute(
                text("DELETE FROM jobs WHERE id = :id"), {"id": other}
            )
            assert deleted.rowcount == 0
        changed = await connection.execute(
            text("UPDATE jobs SET priority = 9 WHERE id = :id"), {"id": own}
        )
        assert changed.rowcount == 1
        await connection.commit()

    # A job of its own may not move to another queue.
    async with downloader.connect() as connection:
        with pytest.raises(ProgrammingError, match="row-level security"):
            await connection.execute(
                text("UPDATE jobs SET queue = 'media' WHERE id = :id"), {"id": own}
            )
    for queue, job_type in (
        ("media", "library.keyframes"),
        ("transcode", "media.stream"),
        ("transcode", "library.scan"),
        ("default", "sources.download"),
        # Security PJ-1: another queue's type on sources would hold its key.
        ("sources", "library.keyframes"),
        ("sources", "library.metadata"),
        ("sources", "media.stream.sweep"),
    ):
        async with downloader.connect() as connection:
            with pytest.raises(ProgrammingError, match="row-level security"):
                await connection.execute(
                    text(
                        "INSERT INTO jobs (id, type, queue, state, priority, payload, "
                        "max_attempts) VALUES (:id, :type, :queue, 'queued', 0, '{}', 1)"
                    ),
                    {"id": uuid.uuid4(), "type": job_type, "queue": queue},
                )
    async with downloader.connect() as connection:
        with pytest.raises(ProgrammingError, match="row-level security"):
            await connection.execute(
                text(
                    "INSERT INTO job_events (id, job_id, to_state, attempt) "
                    "VALUES (:id, :job_id, 'cancelled', 0)"
                ),
                {"id": uuid.uuid4(), "job_id": media},
            )
    # Security DR-6: only normal scans; a full one analyses every file again.
    for payload, error in (
        ('{"full": true}', "row-level security"),
        ('{"full": "yes please"}', "invalid input syntax for type boolean"),
    ):
        async with downloader.connect() as connection:
            with pytest.raises(DBAPIError, match=error):
                await connection.execute(
                    text(
                        "INSERT INTO jobs (id, type, queue, state, priority, payload, "
                        "max_attempts) VALUES (:id, 'library.scan', 'media', 'queued', 0, "
                        "CAST(:payload AS jsonb), 1)"
                    ),
                    {"id": uuid.uuid4(), "payload": payload},
                )

    # Nor may it turn a job of its own into another type.
    async with downloader.connect() as connection:
        with pytest.raises(ProgrammingError, match="row-level security"):
            await connection.execute(
                text("UPDATE jobs SET type = 'media.stream.sweep' WHERE id = :id"), {"id": own}
            )

    async with create_sessionmaker(db_engine)() as db:
        rows = await db.execute(text("SELECT id, priority FROM jobs"))
        states = {job_id: priority for job_id, priority in rows}
    assert states == {own: 9, scan: 0, media: 0, transcode: 0}


async def test_the_role_writes_exactly_the_job_types_of_its_queue(
    downloader: AsyncEngine,
) -> None:
    """Every registered type on ``sources`` is allowed and no other: a new
    type on that queue needs a migration that adds it to the policies."""
    for job_type in load_job_types():
        async with downloader.connect() as connection:
            insert = connection.execute(
                text(
                    "INSERT INTO jobs (id, type, queue, state, priority, payload, "
                    "max_attempts) VALUES (:id, :type, 'sources', 'queued', 0, '{}', 1)"
                ),
                {"id": uuid.uuid4(), "type": job_type.name},
            )
            if job_type.queue == "sources":
                await insert
            else:
                with pytest.raises(ProgrammingError, match="row-level security"):
                    await insert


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
    # The role writes only the job types of the sources queue (Security PJ-1).
    imports = JobType("sources.download", Imported, queue="sources", registry=registry)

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
