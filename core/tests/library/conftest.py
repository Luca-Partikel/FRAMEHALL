"""Library tests: empty tables for every test and a media folder per test."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.config import Settings
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, login
from tests.accounts import clean_state as clean_state
from tests.accounts import create_user as create_user
from tests.conftest import SettingsFactory
from tests.media.conftest import media_cache as media_cache
from tests.media.conftest import media_tools as media_tools


@pytest.fixture(autouse=True)
async def no_people(db_engine: AsyncEngine) -> None:
    """People are shared across libraries, so no test's library removes them."""
    async with db_engine.begin() as connection:
        await connection.execute(text("TRUNCATE people CASCADE"))


@pytest.fixture
def media_dir(tmp_path: Path) -> Path:
    """The server's media folder (``FRAMEHALL_MEDIA_ROOTS``), resolved."""
    media = tmp_path / "media"
    media.mkdir()
    return media.resolve()


@pytest.fixture
def settings(make_settings: SettingsFactory, media_dir: Path) -> Settings:
    return make_settings(media_roots=[media_dir])


@pytest.fixture
async def admin(client: httpx.AsyncClient, create_user: UserFactory) -> dict[str, str]:
    """Authorization header of an ADMIN account."""
    await create_user("adam", role=UserRole.ADMIN)
    return bearer((await login(client, "adam"))["access_token"])


@pytest.fixture
async def viewer(client: httpx.AsyncClient, create_user: UserFactory) -> dict[str, str]:
    """Authorization header of a USER account."""
    await create_user("anna", role=UserRole.USER)
    return bearer((await login(client, "anna"))["access_token"])
