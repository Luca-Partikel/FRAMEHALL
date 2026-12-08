"""Test fixtures backed by real PostgreSQL and Redis.

Connection URLs come from ``FRAMEHALL_TEST_DATABASE_URL`` and
``FRAMEHALL_TEST_REDIS_URL``. The database URL must point at a role that may
create databases: each test session creates its own throwaway databases and
drops them afterwards.

- ``database_url``: one database per test session, migrated to the latest
  revision. The app fixtures and ``db_session`` use it.
- ``empty_database_url``: a new database without tables for each test that
  asks for it (migration tests).
- ``db_session``: an ``AsyncSession`` on the migrated database whose changes
  are rolled back after the test; ``commit()`` inside a test only releases a
  savepoint.
"""

from __future__ import annotations

import os
import secrets
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from framehall.app import create_app
from framehall.config import Settings
from framehall.db import migrations
from framehall.db.roles import DOWNLOADER_ROLE, enable_downloader_login, enable_role_login
from framehall.jobs.registry import load_job_types
from framehall.jobs.types import JOB_TYPES, JobContext
from framehall.jobs.worker import Worker
from tests import job_roles

DEFAULT_DATABASE_URL = "postgresql+asyncpg://framehall:framehall@127.0.0.1:5432/framehall"
DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/15"

SettingsFactory = Callable[..., Settings]


def _admin_database_url() -> str:
    return os.environ.get("FRAMEHALL_TEST_DATABASE_URL", DEFAULT_DATABASE_URL)


@pytest.fixture(autouse=True)
def _jobs_run_as_their_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Job contexts and workers of registered job types use their queue's role
    (tests/job_roles.py)."""
    load_job_types()
    context_init = JobContext.__init__
    worker_init = Worker.__init__

    def context(self: JobContext, *args: Any, **kwargs: Any) -> None:
        context_init(self, *args, **kwargs)
        self.sessions = job_roles.as_role(self.sessions, job_roles.role_for_job_type(self.job_type))

    def worker(self: Worker, sessionmaker: Any, config: Any, *args: Any, **kwargs: Any) -> None:
        if kwargs.get("registry", JOB_TYPES) is JOB_TYPES:
            sessionmaker = job_roles.as_role(sessionmaker, job_roles.role_for_queues(config.queues))
        worker_init(self, sessionmaker, config, *args, **kwargs)

    monkeypatch.setattr(JobContext, "__init__", context)
    monkeypatch.setattr(Worker, "__init__", worker)


@pytest.fixture(scope="session")
def redis_url() -> str:
    return os.environ.get("FRAMEHALL_TEST_REDIS_URL", DEFAULT_REDIS_URL)


@asynccontextmanager
async def _throwaway_database() -> AsyncIterator[str]:
    """Create an empty database, yield its URL and drop it afterwards."""
    admin_url = make_url(_admin_database_url())
    name = f"framehall_test_{uuid.uuid4().hex[:12]}"
    admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as connection:
        await connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield admin_url.set(database=name).render_as_string(hide_password=False)
    finally:
        async with admin.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        await admin.dispose()


@pytest.fixture(scope="session")
async def database_url() -> AsyncIterator[str]:
    """URL of a database migrated to the latest revision, shared by the test session."""
    async with _throwaway_database() as url:
        await migrations.upgrade(Settings.model_validate({"database_url": url}))
        yield url


@pytest.fixture
async def empty_database_url() -> AsyncIterator[str]:
    """URL of a new database without any tables."""
    async with _throwaway_database() as url:
        yield url


@pytest.fixture(scope="session")
async def db_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def downloader_url(database_url: str, db_engine: AsyncEngine) -> AsyncIterator[str]:
    """URL of the migrated database as the downloader's restricted role.

    The role belongs to the whole cluster: it gets a login with a fresh
    password for the test and is back to ``NOLOGIN`` afterwards.
    """
    password = secrets.token_hex(24)
    async with db_engine.connect() as connection:
        assert await enable_downloader_login(connection, password)
        await connection.commit()
    try:
        url = make_url(database_url).set(username=DOWNLOADER_ROLE, password=password)
        yield url.render_as_string(hide_password=False)
    finally:
        async with db_engine.connect() as connection:
            await connection.exec_driver_sql(f"ALTER ROLE {DOWNLOADER_ROLE} NOLOGIN PASSWORD NULL")
            await connection.commit()


RoleEngine = Callable[[str], Awaitable[AsyncEngine]]


@pytest.fixture
async def role_engine(database_url: str, db_engine: AsyncEngine) -> AsyncIterator[RoleEngine]:
    """Engines on the migrated database that log in as a restricted role.

    The role belongs to the whole cluster: it gets a login with a fresh
    password for the test and is back to ``NOLOGIN`` afterwards.
    """
    opened: dict[str, AsyncEngine] = {}

    async def engine_for(role: str) -> AsyncEngine:
        if role not in opened:
            password = secrets.token_hex(24)
            async with db_engine.connect() as connection:
                assert await enable_role_login(connection, role, password)
                await connection.commit()
            url = make_url(database_url).set(username=role, password=password)
            opened[role] = create_async_engine(url.render_as_string(hide_password=False))
        return opened[role]

    try:
        yield engine_for
    finally:
        for role, engine in opened.items():
            await engine.dispose()
            async with db_engine.connect() as connection:
                await connection.exec_driver_sql(f"ALTER ROLE {role} NOLOGIN PASSWORD NULL")
                await connection.commit()


@pytest.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session inside a transaction that is rolled back after the test."""
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()


@pytest.fixture
def make_settings(database_url: str, redis_url: str, tmp_path: Path) -> SettingsFactory:
    def factory(**overrides: object) -> Settings:
        values: dict[str, object] = {
            "environment": "test",
            "database_url": database_url,
            "redis_url": redis_url,
            "data_dir": tmp_path / "data",
            "config_dir": tmp_path / "config",
            "log_format": "console",
            "log_level": "WARNING",
        }
        values.update(overrides)
        return Settings.model_validate(values)

    return factory


@pytest.fixture
def settings(make_settings: SettingsFactory) -> Settings:
    return make_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


async def open_client(
    app: FastAPI, *, raise_app_exceptions: bool = True
) -> AsyncIterator[httpx.AsyncClient]:
    """Run the app lifespan and yield an HTTP client bound to the app."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://framehall.test") as client,
    ):
        yield client


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async for value in open_client(app):
        yield value
