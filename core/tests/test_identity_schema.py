"""Users, profiles and auth sessions: defaults and database-enforced invariants.

Constraint tests use raw SQL where the ORM would reject the value itself, so
the migrated schema, not Python, is what is being tested.
"""

from __future__ import annotations

import ipaddress
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import StatementError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from framehall.auth.models import AuthSession, ClientPlatform, SessionRevocationReason
from framehall.db.ids import uuid7
from framehall.db.session import create_sessionmaker
from framehall.profiles.models import Profile
from framehall.users.models import User, UserRole
from tests.db_helpers import (
    FAKE_ARGON2ID_HASH,
    assert_flush_violates,
    assert_sql_violates,
    make_auth_session,
    make_profile,
    make_user,
    token_hash,
)

INSERT_USER = (
    "INSERT INTO users (id, username, role, password_hash) "
    "VALUES (:id, :username, :role, :password_hash)"
)
INSERT_PROFILE = (
    "INSERT INTO profiles (id, user_id, display_name, is_child, max_age_rating, language, pin_hash)"
    " VALUES (:id, :user_id, :display_name, :is_child, :max_age_rating, :language, :pin_hash)"
)
INSERT_SESSION = (
    "INSERT INTO auth_sessions (id, user_id, access_token_hash, access_expires_at, "
    "refresh_token_hash, refresh_expires_at, expires_at, device_name, platform, revoked_at, "
    "revoked_reason) "
    "VALUES (:id, :user_id, :access_token_hash, now(), :refresh_token_hash, now(), "
    "now() + interval '1 day', :device_name, :platform, :revoked_at, :revoked_reason)"
)


def _user_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": uuid7(),
        "username": "viewer",
        "role": "user",
        "password_hash": FAKE_ARGON2ID_HASH,
    }
    row.update(overrides)
    return row


def _profile_row(user: User, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": uuid7(),
        "user_id": user.id,
        "display_name": "Main",
        "is_child": False,
        "max_age_rating": None,
        "language": None,
        "pin_hash": None,
    }
    row.update(overrides)
    return row


def _session_row(user: User, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": uuid7(),
        "user_id": user.id,
        "access_token_hash": token_hash(),
        "refresh_token_hash": token_hash(),
        "device_name": "Phone",
        "platform": "ios",
        "revoked_at": None,
        "revoked_reason": None,
    }
    row.update(overrides)
    return row


# --- users ---------------------------------------------------------------------------------


async def test_user_gets_uuid7_id_and_utc_timestamps(db_session: AsyncSession) -> None:
    before = datetime.now(UTC)
    user = await make_user(db_session)
    assert user.id.version == 7
    # Filled in by PostgreSQL and returned in the INSERT, no extra query needed.
    assert user.created_at.utcoffset() == timedelta(0)
    assert user.updated_at == user.created_at
    assert before - timedelta(minutes=1) < user.created_at < before + timedelta(minutes=1)
    assert not user.is_disabled
    assert user.last_login_at is None


async def test_role_is_read_back_as_enum(db_session: AsyncSession) -> None:
    user = await make_user(db_session, role=UserRole.SUPERADMIN)
    role = await db_session.scalar(select(User.role).where(User.id == user.id))
    assert role is UserRole.SUPERADMIN


async def test_orm_rejects_unknown_role(db_session: AsyncSession) -> None:
    user = User(username="mallory", role="owner", password_hash=FAKE_ARGON2ID_HASH)
    with pytest.raises(StatementError, match="owner"):  # noqa: PT012 - savepoint must roll back
        async with db_session.begin_nested():
            db_session.add(user)
            await db_session.flush()


async def test_updated_at_changes_on_update(db_engine: AsyncEngine) -> None:
    """Runs in committed transactions: ``now()`` is fixed inside one transaction."""
    sessionmaker = create_sessionmaker(db_engine)
    async with sessionmaker() as session:
        user = User(
            username=f"upd-{uuid.uuid4().hex[:8]}",
            role=UserRole.USER,
            password_hash=FAKE_ARGON2ID_HASH,
        )
        session.add(user)
        await session.commit()
        created_at, updated_at = user.created_at, user.updated_at
        try:
            user.last_login_at = datetime.now(UTC)
            await session.commit()
            # Returned by the UPDATE itself; a lazy load here would fail under asyncio.
            assert user.updated_at > updated_at
            assert user.created_at == created_at
        finally:
            await session.execute(delete(User).where(User.id == user.id))
            await session.commit()


async def test_usernames_are_unique(db_session: AsyncSession) -> None:
    await make_user(db_session, username="anna")
    await assert_flush_violates(
        db_session,
        "uq_users_username",
        User(username="anna", role=UserRole.ADMIN, password_hash=FAKE_ARGON2ID_HASH),
    )


@pytest.mark.parametrize("username", ["luca", "anna.m", "kid_1", "abc", "x-y-z", "a" * 32])
async def test_valid_usernames(db_session: AsyncSession, username: str) -> None:
    await db_session.execute(text(INSERT_USER), _user_row(username=username))


@pytest.mark.parametrize(
    "username", ["Luca", "ab", "-abc", ".hidden", "with space", "jürgen", "admin@home", ""]
)
async def test_invalid_usernames_are_rejected(db_session: AsyncSession, username: str) -> None:
    await assert_sql_violates(
        db_session, "ck_users_username_format", INSERT_USER, _user_row(username=username)
    )


async def test_unknown_role_is_rejected(db_session: AsyncSession) -> None:
    await assert_sql_violates(db_session, "ck_users_role", INSERT_USER, _user_row(role="owner"))


@pytest.mark.parametrize("password_hash", ["hunter2", "$argon2i$v=19$m=65536,t=3,p=4$abc$def", ""])
async def test_password_must_be_an_argon2id_hash(
    db_session: AsyncSession, password_hash: str
) -> None:
    await assert_sql_violates(
        db_session,
        "ck_users_password_hash_argon2id",
        INSERT_USER,
        _user_row(password_hash=password_hash),
    )


# --- profiles ------------------------------------------------------------------------------


async def test_profile_defaults(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    profile = await make_profile(db_session, user)
    assert profile.id.version == 7
    assert profile.is_child is False
    assert profile.max_age_rating is None
    assert profile.pin_hash is None


async def test_profiles_are_deleted_with_their_user(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await make_profile(db_session, user, "One")
    await make_profile(db_session, user, "Two")
    await db_session.execute(delete(User).where(User.id == user.id))
    count = await db_session.scalar(
        select(func.count()).select_from(Profile).where(Profile.user_id == user.id)
    )
    assert count == 0


async def test_display_names_are_unique_per_user(db_session: AsyncSession) -> None:
    anna = await make_user(db_session, username="anna")
    ben = await make_user(db_session, username="ben")
    await make_profile(db_session, anna, "Kids")
    await make_profile(db_session, ben, "Kids")  # another account may use the same name
    await assert_flush_violates(
        db_session,
        "uq_profiles_user_id_display_name",
        Profile(user_id=anna.id, display_name="Kids"),
    )


async def test_profile_needs_an_existing_user(db_session: AsyncSession) -> None:
    await assert_flush_violates(
        db_session, "fk_profiles_user_id_users", Profile(user_id=uuid7(), display_name="Ghost")
    )


async def test_child_profile_needs_an_age_rating(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await assert_flush_violates(
        db_session,
        "ck_profiles_child_age_rating",
        Profile(user_id=user.id, display_name="Kid", is_child=True),
    )
    kid = Profile(user_id=user.id, display_name="Kid", is_child=True, max_age_rating=6)
    db_session.add(kid)
    await db_session.flush()


@pytest.mark.parametrize("rating", [-1, 22])
async def test_age_rating_range(db_session: AsyncSession, rating: int) -> None:
    user = await make_user(db_session)
    await assert_sql_violates(
        db_session,
        "ck_profiles_max_age_rating_range",
        INSERT_PROFILE,
        _profile_row(user, max_age_rating=rating),
    )


@pytest.mark.parametrize("language", ["english", "e", "de_DE", "de-", "1234"])
async def test_invalid_language_tags_are_rejected(db_session: AsyncSession, language: str) -> None:
    user = await make_user(db_session)
    await assert_sql_violates(
        db_session,
        "ck_profiles_language_format",
        INSERT_PROFILE,
        _profile_row(user, language=language),
    )


@pytest.mark.parametrize("language", ["de", "en-US", "zh-Hant-TW", "gsw"])
async def test_valid_language_tags(db_session: AsyncSession, language: str) -> None:
    user = await make_user(db_session)
    profile = Profile(user_id=user.id, display_name="Main", language=language)
    db_session.add(profile)
    await db_session.flush()


async def test_empty_display_name_is_rejected(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await assert_sql_violates(
        db_session,
        "ck_profiles_display_name_length",
        INSERT_PROFILE,
        _profile_row(user, display_name=""),
    )


async def test_pin_must_be_an_argon2id_hash(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await assert_sql_violates(
        db_session,
        "ck_profiles_pin_hash_argon2id",
        INSERT_PROFILE,
        _profile_row(user, pin_hash="1234"),
    )


# --- auth sessions -------------------------------------------------------------------------


async def test_auth_session_round_trip(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    profile = await make_profile(db_session, user)
    auth_session = await make_auth_session(db_session, user, profile)
    auth_session.ip_address = ipaddress.ip_address("2001:db8::1")
    await db_session.flush()

    row = (
        await db_session.execute(
            select(AuthSession.platform, AuthSession.ip_address, AuthSession.last_seen_at).where(
                AuthSession.id == auth_session.id
            )
        )
    ).one()
    assert row.platform is ClientPlatform.TVOS
    assert row.ip_address == ipaddress.IPv6Address("2001:db8::1")
    assert row.last_seen_at.utcoffset() == timedelta(0)
    assert not auth_session.is_revoked


async def test_token_hashes_must_be_sha256_digests(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await assert_sql_violates(
        db_session,
        "ck_auth_sessions_access_token_hash_length",
        INSERT_SESSION,
        _session_row(user, access_token_hash=b"raw-token"),
    )
    await assert_sql_violates(
        db_session,
        "ck_auth_sessions_refresh_token_hash_length",
        INSERT_SESSION,
        _session_row(user, refresh_token_hash=bytes(33)),
    )


async def test_token_hashes_are_unique(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    first = await make_auth_session(db_session, user)
    await assert_sql_violates(
        db_session,
        "uq_auth_sessions_access_token_hash",
        INSERT_SESSION,
        _session_row(user, access_token_hash=first.access_token_hash),
    )
    await assert_sql_violates(
        db_session,
        "uq_auth_sessions_refresh_token_hash",
        INSERT_SESSION,
        _session_row(user, refresh_token_hash=first.refresh_token_hash),
    )


async def test_unknown_platform_is_rejected(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await assert_sql_violates(
        db_session, "ck_auth_sessions_platform", INSERT_SESSION, _session_row(user, platform="vr")
    )


async def test_revocation_needs_time_and_reason(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await assert_sql_violates(
        db_session,
        "ck_auth_sessions_revoked_reason_present",
        INSERT_SESSION,
        _session_row(user, revoked_at=datetime.now(UTC)),
    )
    await assert_sql_violates(
        db_session,
        "ck_auth_sessions_revoked_reason_present",
        INSERT_SESSION,
        _session_row(user, revoked_reason="logout"),
    )
    await assert_sql_violates(
        db_session,
        "ck_auth_sessions_revoked_reason",
        INSERT_SESSION,
        _session_row(user, revoked_at=datetime.now(UTC), revoked_reason="bored"),
    )

    auth_session = await make_auth_session(db_session, user)
    auth_session.revoked_at = datetime.now(UTC)
    auth_session.revoked_reason = SessionRevocationReason.LOGOUT
    await db_session.flush()
    assert auth_session.is_revoked


async def test_deleting_the_profile_clears_the_active_profile(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    profile = await make_profile(db_session, user)
    auth_session = await make_auth_session(db_session, user, profile)
    await db_session.execute(delete(Profile).where(Profile.id == profile.id))
    profile_id = await db_session.scalar(
        select(AuthSession.profile_id).where(AuthSession.id == auth_session.id)
    )
    assert profile_id is None


async def test_sessions_are_deleted_with_their_user(db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await make_auth_session(db_session, user)
    await make_auth_session(db_session, user)
    await db_session.execute(delete(User).where(User.id == user.id))
    count = await db_session.scalar(
        select(func.count()).select_from(AuthSession).where(AuthSession.user_id == user.id)
    )
    assert count == 0
