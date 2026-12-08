"""Test fixtures backed by real PostgreSQL and Redis.

Connection URLs come from ``FRAMEHALL_TEST_DATABASE_URL`` and
``FRAMEHALL_TEST_REDIS_URL``. The database URL must point at a role that may
create databases: each test session creates its own throwaway database and
drops it afterwards.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from framehall.app import create_app
from framehall.config import Settings

DEFAULT_DATABASE_URL = "postgresql+asyncpg://framehall:framehall@127.0.0.1:5432/framehall"
DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/15"

SettingsFactory = Callable[..., Settings]


def _admin_database_url() -> str:
    return os.environ.get("FRAMEHALL_TEST_DATABASE_URL", DEFAULT_DATABASE_URL)


@pytest.fixture(scope="session")
def redis_url() -> str:
    return os.environ.get("FRAMEHALL_TEST_REDIS_URL", DEFAULT_REDIS_URL)


@pytest.fixture(scope="session")
async def database_url() -> AsyncIterator[str]:
    """URL of a freshly created database that exists for this test session."""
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
