"""Fixtures and helpers for the Source Manager API tests.

The app runs with a media folder, an import root with its library and a
downloads folder per test. The downloader is played by the tests: they run
a lookup's handler against the fake internet of ``download_env``, or write
the job's result directly, as a compromised downloader could.
"""

from __future__ import annotations

import stat
import uuid
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.app import create_app
from framehall.auth.passwords import hash_secret
from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.jobs.models import Job, JobState
from framehall.library.models import Library, LibraryKind, LibraryRoot
from framehall.sources import jobs as jobs_module
from framehall.sources.registry import ProviderRegistry
from framehall.sources.settings import SourcesSettings, get_sources_settings
from framehall.sources.tables import SourceTask
from framehall.sources.tasktypes import LookupPayload
from framehall.users.models import UserRole
from tests.accounts import PASSWORD, UserFactory, bearer, login
from tests.conftest import SettingsFactory
from tests.sources.conftest import FakeResolver
from tests.sources.download_env import FILM_URL, fake_server, make_registry

Sessions = async_sessionmaker[AsyncSession]
SOURCES = "/api/v1/sources"
CALLERS = {
    "child": ("kid", UserRole.CHILD),
    "user": ("anna", UserRole.USER),
    "admin": ("adam", UserRole.ADMIN),
    "superadmin": ("root", UserRole.SUPERADMIN),
}


@cache
def password_hash() -> str:
    return hash_secret(PASSWORD)


@pytest.fixture
def media_dir(tmp_path: Path) -> Path:
    media = tmp_path / "media"
    media.mkdir()
    return media.resolve()


@pytest.fixture
def settings(make_settings: SettingsFactory, media_dir: Path) -> Settings:
    return make_settings(media_roots=[media_dir])


@pytest.fixture
def sources_config(tmp_path: Path, media_dir: Path) -> SourcesSettings:
    downloads = tmp_path / "data" / "downloads"
    import_root = media_dir / "Downloads"
    for folder in (downloads, import_root):
        folder.mkdir(parents=True)
        folder.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)
    return SourcesSettings(downloads_dir=downloads, import_roots=[import_root])


@pytest.fixture
def app(settings: Settings, sources_config: SourcesSettings) -> FastAPI:
    application = create_app(settings)
    application.dependency_overrides[get_sources_settings] = lambda: sources_config
    return application


@pytest.fixture
def sessions(db_engine: AsyncEngine, source_tables: None) -> Sessions:
    return create_sessionmaker(db_engine)


@pytest.fixture
async def import_library(sessions: Sessions, sources_config: SourcesSettings) -> uuid.UUID:
    """The library whose root is the import root."""
    async with sessions() as db:
        library = Library(id=uuid.uuid4(), name="Downloads", kind=LibraryKind.VIDEOS)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str(sources_config.import_roots[0])))
        await db.commit()
        return library.id


@dataclass
class Callers:
    headers: dict[str, dict[str, str]]
    ids: dict[str, uuid.UUID]


async def sign_in(
    client: httpx.AsyncClient, create_user: UserFactory, roles: tuple[str, ...]
) -> Callers:
    headers: dict[str, dict[str, str]] = {}
    ids: dict[str, uuid.UUID] = {}
    for role in roles:
        username, user_role = CALLERS[role]
        user = await create_user(username, role=user_role, password_hash=password_hash())
        ids[role] = user.id
        headers[role] = bearer((await login(client, username))["access_token"])
    return Callers(headers, ids)


@pytest.fixture
async def callers(client: httpx.AsyncClient, create_user: UserFactory) -> Callers:
    return await sign_in(client, create_user, ("user", "admin", "superadmin"))


@pytest.fixture
def downloader(sessions: Sessions, resolver: FakeResolver) -> Downloader:
    return Downloader(sessions, resolver)


class Downloader:
    """Plays the downloader: runs lookups on the fake internet, or writes job
    rows directly."""

    def __init__(self, sessions: Sessions, resolver: FakeResolver) -> None:
        self.sessions = sessions
        self.resolver = resolver

    async def registry(self) -> ProviderRegistry:
        return await make_registry(self.sessions, self.resolver, fake_server())

    async def job_id(self, task_id: uuid.UUID | str) -> uuid.UUID:
        async with self.sessions() as db:
            task = await db.get(SourceTask, uuid.UUID(str(task_id)))
            assert task is not None
            assert task.job_id is not None
            return task.job_id

    async def run(self, task_id: uuid.UUID | str) -> None:
        """Run the lookup's handler and store its result as the worker would."""
        job_id = await self.job_id(task_id)
        async with self.sessions() as db:
            job = await db.get(Job, job_id)
            assert job is not None
            payload = LookupPayload.model_validate(job.payload)
        result = await jobs_module.lookup(payload, await self.registry())
        await self.finish(task_id, result.model_dump(mode="json"))

    async def finish(
        self,
        task_id: uuid.UUID | str,
        result: Any = None,
        *,
        state: JobState = JobState.SUCCEEDED,
        error: dict[str, Any] | None = None,
    ) -> None:
        job_id = await self.job_id(task_id)
        async with self.sessions() as db:
            await db.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(
                    state=state,
                    result=result,
                    error=error,
                    attempts=1,
                    lease_owner=None,
                    lease_expires_at=None,
                    finished_at=func.now(),
                )
            )
            await db.commit()

    async def write_raw_result(self, task_id: uuid.UUID | str, raw_json: str) -> None:
        job_id = await self.job_id(task_id)
        async with self.sessions() as db:
            await db.execute(
                text(
                    "UPDATE jobs SET state = 'succeeded', result = CAST(:raw AS jsonb),"
                    " attempts = 1, finished_at = now() WHERE id = :id"
                ),
                {"raw": raw_json, "id": job_id},
            )
            await db.commit()


async def enable(sessions: Sessions, resolver: FakeResolver, *provider_ids: str) -> None:
    registry = await make_registry(sessions, resolver, fake_server())
    for provider_id in provider_ids:
        await registry.enable(provider_id)


async def url_lookup(
    client: httpx.AsyncClient, headers: dict[str, str], url: str = FILM_URL
) -> dict[str, Any]:
    response = await client.post(
        f"{SOURCES}/lookups", json={"kind": "url", "url": url}, headers=headers
    )
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


async def finished_lookup(
    client: httpx.AsyncClient, headers: dict[str, str], downloader: Downloader
) -> dict[str, Any]:
    """A URL lookup of FILM_URL that the downloader has finished."""
    task = await url_lookup(client, headers)
    await downloader.run(task["id"])
    response = await client.get(f"{SOURCES}/tasks/{task['id']}", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert body["state"] == "succeeded", body
    return body


async def count(sessions: Sessions, statement: Any) -> int:
    async with sessions() as db:
        return int(await db.scalar(select(func.count()).select_from(statement)) or 0)
