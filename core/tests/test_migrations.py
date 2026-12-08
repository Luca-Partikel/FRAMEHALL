from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from framehall.db import migrations
from framehall.db.base import MAX_IDENTIFIER_LENGTH
from framehall.db.ids import uuid7_timestamp_ms
from framehall.db.registry import load_models
from tests.conftest import SettingsFactory

EXPECTED_TABLES = {
    "server_instance",
    "users",
    "profiles",
    "auth_sessions",
    "auth_rotated_refresh_tokens",
    "audit_events",
    "jobs",
    "job_events",
    "libraries",
    "library_roots",
    "media_items",
    "media_versions",
    "watch_progress",
    "media_version_keyframes",
    "playback_sessions",
    "watchlist_entries",
    "source_providers",
    "source_downloads",
    "source_import_roots",
    "source_tasks",
    "source_subscriptions",
    "source_subscription_items",
    "item_artwork",
    "people",
    "item_people",
    "item_ratings",
    "offline_downloads",
    "server_settings",
}


async def _tables(connection: AsyncConnection) -> set[str]:
    result = await connection.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    )
    return set(result.scalars())


def test_single_migration_head() -> None:
    heads = migrations.script_heads()
    assert len(heads) == 1, f"expected one Alembic head, rebase and re-point down_revision: {heads}"


def test_migrations_directory_is_found() -> None:
    path = migrations.migrations_path()
    assert (path / "env.py").is_file()
    assert (path / "versions").is_dir()


def test_registry_loads_every_model() -> None:
    assert set(load_models().tables) == EXPECTED_TABLES


async def test_upgrade_downgrade_and_upgrade_again(
    make_settings: SettingsFactory, empty_database_url: str
) -> None:
    settings = make_settings(database_url=empty_database_url)
    engine = create_async_engine(empty_database_url)
    try:
        await migrations.upgrade(settings)
        async with engine.connect() as connection:
            assert await migrations.database_revisions(connection) == migrations.script_heads()
            assert await _tables(connection) == EXPECTED_TABLES | {"alembic_version"}
            held = await connection.scalar(
                text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
            )
            assert held == 0  # the migration lock was released

        await migrations.downgrade(settings, "base")
        async with engine.connect() as connection:
            assert await migrations.database_revisions(connection) == []
            assert await _tables(connection) == {"alembic_version"}

        # A downgraded database can be upgraded again.
        await migrations.upgrade(settings)
        async with engine.connect() as connection:
            assert await migrations.database_revisions(connection) == migrations.script_heads()
            assert await _tables(connection) == EXPECTED_TABLES | {"alembic_version"}
    finally:
        await engine.dispose()


def _schema_diff(connection: Connection) -> list[Any]:
    context = MigrationContext.configure(
        connection, opts={"compare_type": True, "compare_server_default": True}
    )
    return list(compare_metadata(context, load_models()))


async def test_migrations_match_the_models(db_engine: AsyncEngine) -> None:
    """Autogenerate finds nothing to do: the models and the migrated schema agree."""
    async with db_engine.connect() as connection:
        diff = await connection.run_sync(_schema_diff)
    assert diff == []


async def test_constraint_and_index_names_match_the_models(db_engine: AsyncEngine) -> None:
    """Alembic does not compare check constraints, so compare every name instead."""
    metadata = load_models()
    expected: set[tuple[str, str]] = set()
    for table in metadata.tables.values():
        expected |= {(table.name, str(constraint.name)) for constraint in table.constraints}
        expected |= {(table.name, str(index.name)) for index in table.indexes}

    async with db_engine.connect() as connection:
        constraints = await connection.execute(
            text(
                "SELECT c.conrelid::regclass::text, c.conname FROM pg_constraint c "
                "JOIN pg_namespace n ON n.oid = c.connamespace "
                "WHERE n.nspname = 'public' AND c.contype <> 'n'"
            )
        )
        # Indexes that back primary key and unique constraints are listed as constraints.
        indexes = await connection.execute(
            text(
                "SELECT i.tablename, i.indexname FROM pg_indexes i "
                "WHERE i.schemaname = 'public' AND NOT EXISTS "
                "(SELECT 1 FROM pg_constraint c WHERE c.conname = i.indexname)"
            )
        )
        actual = {(table, name) for table, name in [*constraints, *indexes]}
    actual = {(table, name) for table, name in actual if table != "alembic_version"}
    assert actual == expected


@pytest.mark.parametrize(
    "name",
    sorted(
        [
            str(constraint.name)
            for table in load_models().tables.values()
            for constraint in table.constraints
        ]
        + [str(index.name) for table in load_models().tables.values() for index in table.indexes]
    ),
)
def test_names_follow_the_convention(name: str) -> None:
    assert len(name) <= MAX_IDENTIFIER_LENGTH
    assert re.fullmatch(r"(pk|fk|uq|ck|ix)_[a-z0-9_]+", name), name


async def test_first_migration_creates_the_server_identity(db_engine: AsyncEngine) -> None:
    async with db_engine.connect() as connection:
        rows = (await connection.execute(text("SELECT id FROM server_instance"))).all()
    assert len(rows) == 1
    server_id = rows[0][0]
    assert server_id.version == 7
    assert uuid7_timestamp_ms(server_id) > 0


def _cli(args: list[str], env_overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FRAMEHALL_")}
    env.update(env_overrides)
    return subprocess.run(  # noqa: S603 - fixed interpreter and module
        [sys.executable, "-m", "framehall", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=Path(__file__).resolve().parent.parent,
    )


async def test_cli_migrate(empty_database_url: str) -> None:
    result = await asyncio.to_thread(
        _cli,
        ["migrate"],
        {"FRAMEHALL_DATABASE_URL": empty_database_url, "FRAMEHALL_LOG_FORMAT": "console"},
    )
    assert result.returncode == 0, result.stderr
    engine = create_async_engine(empty_database_url)
    try:
        async with engine.connect() as connection:
            assert await migrations.database_revisions(connection) == migrations.script_heads()
    finally:
        await engine.dispose()


def test_cli_check_config_masks_secrets() -> None:
    result = _cli(
        ["check-config"],
        {
            "FRAMEHALL_DATABASE_URL": "postgresql+asyncpg://fh:topsecret@db:5432/fh",
            "FRAMEHALL_REDIS_URL": "redis://:alsosecret@cache:6379/0",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "topsecret" not in result.stdout
    assert "alsosecret" not in result.stdout
    assert '"database_url": "postgresql+asyncpg://fh:***@db:5432/fh"' in result.stdout


def test_cli_reports_missing_configuration() -> None:
    result = _cli(["check-config"], {})
    assert result.returncode == 2
    assert "database_url" in result.stderr


async def test_existing_sessions_get_an_absolute_lifetime(
    make_settings: SettingsFactory, empty_database_url: str
) -> None:
    """5c1e0a7d2f43 backfills ``expires_at`` and caps the token expiries to it."""
    settings = make_settings(database_url=empty_database_url)
    engine = create_async_engine(empty_database_url)
    try:
        await migrations.upgrade(settings, "1bef4a907893")
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO users (id, username, role, password_hash) "
                    "VALUES (gen_random_uuid(), 'anna', 'user', '$argon2id$x')"
                )
            )
            insert = text(
                "INSERT INTO auth_sessions (id, user_id, access_token_hash, access_expires_at, "
                "refresh_token_hash, refresh_expires_at, device_name, platform, created_at) "
                "SELECT gen_random_uuid(), id, :access, now() + interval '15 minutes', "
                ":refresh, now() + interval '30 days', 'Device', :platform, :created "
                "FROM users"
            )
            for platform, days in (("web", 100), ("ios", 10)):
                await connection.execute(
                    insert,
                    {
                        "access": os.urandom(32),
                        "refresh": os.urandom(32),
                        "platform": platform,
                        "created": datetime.now(UTC) - timedelta(days=days),
                    },
                )
        await migrations.upgrade(settings)
        async with engine.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        "SELECT platform, expires_at - created_at, "
                        "refresh_expires_at <= expires_at, password_verified_at "
                        "FROM auth_sessions ORDER BY platform"
                    )
                )
            ).all()
            required = await connection.scalar(text("SELECT password_change_required FROM users"))
        assert [(row[0], row[1].days, row[2], row[3]) for row in rows] == [
            ("ios", 365, True, None),
            ("web", 90, True, None),
        ]
        assert required is False
        # The downgrade removes the columns again.
        await migrations.downgrade(settings, "1bef4a907893")
    finally:
        await engine.dispose()


async def test_profiles_of_child_accounts_become_child_profiles(
    make_settings: SettingsFactory, empty_database_url: str
) -> None:
    """249a384ddf87 adds the PIN lock and makes profiles of CHILD accounts child profiles."""
    settings = make_settings(database_url=empty_database_url)
    engine = create_async_engine(empty_database_url)
    try:
        await migrations.upgrade(settings, "cdc9598b6147")
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO users (id, username, role, password_hash) VALUES "
                    "(gen_random_uuid(), 'kid', 'child', '$argon2id$x'), "
                    "(gen_random_uuid(), 'anna', 'user', '$argon2id$x')"
                )
            )
            await connection.execute(
                text(
                    "INSERT INTO profiles (id, user_id, display_name, max_age_rating) "
                    "SELECT gen_random_uuid(), users.id, v.name, v.rating FROM users, "
                    "(VALUES ('A', NULL::smallint), ('B', 12::smallint)) AS v (name, rating)"
                )
            )
        await migrations.upgrade(settings)
        query = text(
            "SELECT u.username, p.display_name, p.is_child, p.max_age_rating, p.pin_locked_at "
            "FROM profiles p JOIN users u ON u.id = p.user_id ORDER BY 1, 2"
        )
        async with engine.connect() as connection:
            rows = [tuple(row) for row in await connection.execute(query)]
        assert rows == [
            ("anna", "A", False, None, None),
            ("anna", "B", False, 12, None),
            ("kid", "A", True, 0, None),
            ("kid", "B", True, 12, None),
        ]
        await migrations.downgrade(settings, "cdc9598b6147")
        async with engine.connect() as connection:
            column = await connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'profiles' AND column_name = 'pin_locked_at'"
                )
            )
        assert column == 0
    finally:
        await engine.dispose()
