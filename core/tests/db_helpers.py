"""Builders and assertions for tests against the migrated test database."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.auth.models import AuthSession, ClientPlatform
from framehall.profiles.models import Profile
from framehall.users.models import User, UserRole

# Shape of an Argon2id PHC string; not the hash of any password.
FAKE_ARGON2ID_HASH = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$aGFzaGhhc2hoYXNo"


def token_hash() -> bytes:
    return hashlib.sha256(secrets.token_bytes(32)).digest()


async def make_user(
    session: AsyncSession, username: str = "viewer", role: UserRole = UserRole.USER
) -> User:
    user = User(username=username, role=role, password_hash=FAKE_ARGON2ID_HASH)
    session.add(user)
    await session.flush()
    return user


async def make_profile(session: AsyncSession, user: User, display_name: str = "Main") -> Profile:
    profile = Profile(user_id=user.id, display_name=display_name)
    session.add(profile)
    await session.flush()
    return profile


async def make_auth_session(
    session: AsyncSession, user: User, profile: Profile | None = None
) -> AuthSession:
    now = datetime.now(UTC)
    auth_session = AuthSession(
        user_id=user.id,
        profile_id=profile.id if profile else None,
        access_token_hash=token_hash(),
        access_expires_at=now + timedelta(minutes=15),
        refresh_token_hash=token_hash(),
        refresh_expires_at=now + timedelta(days=30),
        expires_at=now + timedelta(days=365),
        device_name="Living room TV",
        platform=ClientPlatform.TVOS,
    )
    session.add(auth_session)
    await session.flush()
    return auth_session


async def assert_sql_violates(
    session: AsyncSession, constraint: str, statement: str, params: dict[str, Any]
) -> None:
    """Run raw SQL (bypassing ORM validation) and expect ``constraint`` to reject it."""
    with pytest.raises(IntegrityError) as excinfo:
        async with session.begin_nested():
            await session.execute(text(statement), params)
    assert f'"{constraint}"' in str(excinfo.value)


async def assert_flush_violates(session: AsyncSession, constraint: str, *objects: object) -> None:
    """Add ``objects`` and expect the flush to be rejected by ``constraint``."""
    # The savepoint block must sit inside pytest.raises so it rolls back on the error.
    with pytest.raises(IntegrityError) as excinfo:  # noqa: PT012
        async with session.begin_nested():
            session.add_all(objects)
            await session.flush()
    assert f'"{constraint}"' in str(excinfo.value)
