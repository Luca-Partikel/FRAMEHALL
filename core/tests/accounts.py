"""Fixtures and helpers for API tests that work with accounts.

These tests commit through the API, so every test starts and ends with empty
account tables, default server settings and an empty rate-limit database
(Redis database 15 belongs to the test suite). A test package opts in by
re-exporting ``clean_state`` (an autouse fixture) and ``create_user`` from
its ``conftest.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.auth.passwords import hash_secret
from framehall.db.ids import uuid7
from framehall.db.session import create_sessionmaker
from framehall.profiles.models import Profile
from framehall.users.models import User, UserRole

PASSWORD = "correct horse battery staple"

ACCOUNT_TABLES = "users, profiles, auth_sessions, auth_rotated_refresh_tokens, audit_events"


async def _reset(db_engine: AsyncEngine, redis_url: str) -> None:
    async with db_engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {ACCOUNT_TABLES} CASCADE"))
        # Server settings back to their defaults (an administrator may change them).
        await connection.execute(
            text("UPDATE server_settings SET version = 1, document = '{}', updated_by = NULL")
        )
    redis = Redis.from_url(redis_url)
    try:
        await redis.flushdb()
    finally:
        await redis.aclose()


@pytest.fixture(autouse=True)
async def clean_state(db_engine: AsyncEngine, redis_url: str) -> AsyncIterator[None]:
    await _reset(db_engine, redis_url)
    yield
    await _reset(db_engine, redis_url)


UserFactory = Callable[..., Awaitable[User]]


@pytest.fixture
def create_user(db_engine: AsyncEngine) -> UserFactory:
    """Insert an account with a profile directly into the database."""

    async def factory(
        username: str = "anna",
        password: str = PASSWORD,
        role: UserRole = UserRole.USER,
        *,
        password_hash: str | None = None,
        disabled: bool = False,
    ) -> User:
        sessionmaker = create_sessionmaker(db_engine)
        async with sessionmaker() as session:
            user = User(
                id=uuid7(),
                username=username,
                role=role,
                password_hash=password_hash or hash_secret(password),
            )
            if disabled:
                user.disabled_at = datetime.now(UTC)
            session.add(user)
            child = role == UserRole.CHILD  # CHILD accounts have only child profiles
            session.add(
                Profile(
                    user_id=user.id,
                    display_name=username.title(),
                    is_child=child,
                    max_age_rating=0 if child else None,
                )
            )
            await session.commit()
            await session.refresh(user)
            return user

    return factory


def login_body(username: str = "anna", password: str = PASSWORD, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "username": username,
        "password": password,
        "device_name": "Test phone",
        "platform": "ios",
        "client_version": "1.0",
    }
    body.update(extra)
    return body


async def login(client: httpx.AsyncClient, username: str = "anna", **extra: Any) -> dict[str, Any]:
    response = await client.post("/api/v1/auth/login", json=login_body(username, **extra))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def execute(db_engine: AsyncEngine, statement: str, **params: Any) -> None:
    async with db_engine.begin() as connection:
        await connection.execute(text(statement), params)


async def fetch_value(db_engine: AsyncEngine, statement: str, **params: Any) -> Any:
    async with db_engine.connect() as connection:
        return await connection.scalar(text(statement), params)
