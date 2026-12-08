"""The downloader's restricted database role (Security DL-1): its password
verifier, its login, and grants that migrations give and take back."""

from __future__ import annotations

import asyncio
import base64
import secrets
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from framehall.config import Settings
from framehall.db import migrations, roles
from framehall.db.roles import (
    DOWNLOADER_ROLE,
    enable_downloader_login,
    grant_to_downloader,
    revoke_from_downloader,
    scram_verifier,
)
from tests.conftest import SettingsFactory
from tests.test_migrations import _cli

BEFORE_ROLE = "b3f1c2a9d0e4"
BEFORE_ROW_SECURITY = "138ee0200c0d"


async def _is_superuser(connection: AsyncConnection) -> bool:
    return bool(
        await connection.scalar(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"))
    )


async def _can_login(connection: AsyncConnection) -> bool:
    return bool(
        await connection.scalar(
            text("SELECT rolcanlogin FROM pg_roles WHERE rolname = :role"),
            {"role": DOWNLOADER_ROLE},
        )
    )


@pytest.fixture
async def no_login_afterwards(db_engine: AsyncEngine) -> AsyncIterator[None]:
    """Tests that give the cluster-wide role a login take it back afterwards."""
    yield
    async with db_engine.connect() as connection:
        await connection.exec_driver_sql(f"ALTER ROLE {DOWNLOADER_ROLE} NOLOGIN PASSWORD NULL")
        await connection.commit()


async def test_the_verifier_is_the_one_postgresql_stores(db_engine: AsyncEngine) -> None:
    """Same password and salt: the verifier sent instead of the password is
    exactly what PostgreSQL computes itself, so the password works."""
    role = f"framehall_test_{secrets.token_hex(6)}"
    password = "Tr0ub4dor&3-" + secrets.token_hex(8)
    async with db_engine.connect() as connection:
        if not await _is_superuser(connection):
            pytest.skip("reading pg_authid needs a superuser")
        await connection.exec_driver_sql("SET password_encryption = 'scram-sha-256'")
        await connection.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN PASSWORD '{password}'")
        try:
            stored = await connection.scalar(
                text("SELECT rolpassword FROM pg_authid WHERE rolname = :role"), {"role": role}
            )
        finally:
            await connection.exec_driver_sql(f"DROP ROLE {role}")
            await connection.commit()
    assert isinstance(stored, str)
    method, rest = stored.split("$", 1)
    iterations, salt = rest.split("$", 1)[0].split(":")
    assert method == "SCRAM-SHA-256"
    computed = scram_verifier(password, salt=base64.b64decode(salt), iterations=int(iterations))
    assert computed == stored
    # A fresh salt each time.
    assert scram_verifier(password) != scram_verifier(password)
    assert scram_verifier(password).startswith("SCRAM-SHA-256$4096:")


@pytest.mark.parametrize("password", ["", "with space", "tab\there", "Grüße"])
def test_the_verifier_needs_printable_ascii(password: str) -> None:
    with pytest.raises(ValueError, match="printable ASCII"):
        scram_verifier(password)


def test_a_quote_is_harmless_in_the_verifier() -> None:
    """Only base64, "$" and ":" reach the ALTER ROLE literal, whatever the password."""
    verifier = scram_verifier("it's';DROP\\ROLE\"x\";--")
    assert set(verifier) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=$:-"
    )


@pytest.mark.parametrize(
    ("table", "privileges"),
    [
        ("users; DROP TABLE jobs", ("SELECT",)),
        ("Jobs", ("SELECT",)),
        ("public.jobs", ("SELECT",)),
        ("jobs", ()),
        ("jobs", ("TRUNCATE",)),
        ("jobs", ("ALL",)),
        ("jobs", ("SELECT, DELETE",)),
    ],
)
def test_grants_name_one_plain_table_and_listed_privileges(
    table: str, privileges: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError, match=r"table name|privileges"):
        grant_to_downloader(table, *privileges)


def test_revokes_name_one_plain_table() -> None:
    with pytest.raises(ValueError, match="table name"):
        revoke_from_downloader("jobs CASCADE")


async def test_without_a_login_the_role_cannot_connect(database_url: str) -> None:
    url = make_url(database_url).set(username=DOWNLOADER_ROLE, password="unused")
    engine = create_async_engine(url)
    try:
        with pytest.raises(DBAPIError, match=r"not permitted to log in|password authentication"):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()


async def test_the_role_logs_in_with_its_password_only(
    downloader_url: str, db_engine: AsyncEngine
) -> None:
    engine = create_async_engine(downloader_url)
    try:
        async with engine.connect() as connection:
            assert await connection.scalar(text("SELECT current_user")) == DOWNLOADER_ROLE
            method = await connection.scalar(text("SELECT system_user"))
    finally:
        await engine.dispose()
    if method is None:
        pytest.skip("this server trusts the test connection without a password")
    assert str(method).startswith("scram-sha-256:")
    wrong = create_async_engine(make_url(downloader_url).set(password="not-the-password"))
    try:
        with pytest.raises(DBAPIError, match="password authentication failed"):
            async with wrong.connect():
                pass
    finally:
        await wrong.dispose()


@pytest.mark.usefixtures("no_login_afterwards")
async def test_apply_role_logins_follows_the_settings(
    make_settings: SettingsFactory, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await migrations.apply_role_logins(make_settings()) == []
    async with db_engine.connect() as connection:
        assert not await _can_login(connection)

    configured = make_settings(downloader_db_password=secrets.token_hex(16))
    assert await migrations.apply_role_logins(configured) == [DOWNLOADER_ROLE]
    async with db_engine.connect() as connection:
        assert await _can_login(connection)

    # A database whose migrations never created the role: nothing to log in as.
    monkeypatch.setattr(roles, "DOWNLOADER_ROLE", "framehall_no_such_role")
    async with db_engine.connect() as connection:
        assert await enable_downloader_login(connection, "irrelevant-password") is False


async def _table_privileges(connection: AsyncConnection) -> set[tuple[str, str]]:
    rows = await connection.execute(
        text(
            """
            SELECT c.relname, p.privilege
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
                                    'REFERENCES', 'TRIGGER']) AS p(privilege)
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')
              AND has_table_privilege(:role, c.oid, p.privilege)
            """
        ),
        {"role": DOWNLOADER_ROLE},
    )
    return {(table, privilege) for table, privilege in rows}


async def _granted_connect(connection: AsyncConnection) -> bool:
    """An explicit CONNECT grant on this database (PUBLIC's default aside)."""
    acl = await connection.scalar(
        text("SELECT datacl::text FROM pg_database WHERE datname = current_database()")
    )
    return f"{DOWNLOADER_ROLE}=" in (acl or "")


async def test_the_downgrade_takes_the_grants_back(empty_database_url: str) -> None:
    settings = Settings.model_validate({"database_url": empty_database_url})
    engine = create_async_engine(empty_database_url)
    try:
        await migrations.upgrade(settings)
        async with engine.connect() as connection:
            assert ("jobs", "UPDATE") in await _table_privileges(connection)
            assert ("libraries", "UPDATE") not in await _table_privileges(connection)
            assert await _granted_connect(connection)
            assert await _row_security(connection) == {"jobs", "job_events"}

        await migrations.downgrade(settings, BEFORE_ROW_SECURITY)
        async with engine.connect() as connection:
            assert ("libraries", "UPDATE") in await _table_privileges(connection)
            assert await _row_security(connection) == set()
            assert not await connection.scalar(text("SELECT count(*) FROM pg_policies"))

        await migrations.downgrade(settings, BEFORE_ROLE)
        async with engine.connect() as connection:
            assert await _table_privileges(connection) == set()
            assert not await _granted_connect(connection)
            # Roles belong to the cluster: other databases may still use it.
            assert await connection.scalar(
                text("SELECT count(*) FROM pg_roles WHERE rolname = :role"),
                {"role": DOWNLOADER_ROLE},
            )

        await migrations.upgrade(settings)
        async with engine.connect() as connection:
            assert ("jobs", "UPDATE") in await _table_privileges(connection)
    finally:
        await engine.dispose()


async def test_a_role_with_more_than_its_grants_is_reported(
    make_settings: SettingsFactory, db_engine: AsyncEngine
) -> None:
    """Security DR-3: an administrator who made the role may have given it more."""
    settings = make_settings()
    assert await migrations.check_role_privileges(settings) == {}
    group = "framehall_test_group"
    async with db_engine.connect() as connection:
        if not await _is_superuser(connection):
            pytest.skip("giving the role BYPASSRLS needs a superuser")
        await connection.exec_driver_sql(f"DROP ROLE IF EXISTS {group}")
        await connection.exec_driver_sql(f"CREATE ROLE {group} NOLOGIN")
        await connection.exec_driver_sql(f"GRANT {group} TO {DOWNLOADER_ROLE}")
        await connection.exec_driver_sql(f"ALTER ROLE {DOWNLOADER_ROLE} CREATEDB BYPASSRLS")
        await connection.commit()
    try:
        assert await migrations.check_role_privileges(settings) == {
            DOWNLOADER_ROLE: ["CREATEDB", "BYPASSRLS", f"member of {group}"]
        }
    finally:
        async with db_engine.connect() as connection:
            await connection.exec_driver_sql(f"ALTER ROLE {DOWNLOADER_ROLE} NOCREATEDB NOBYPASSRLS")
            await connection.exec_driver_sql(f"DROP ROLE {group}")
            await connection.commit()
    assert await migrations.check_role_privileges(settings) == {}


async def _row_security(connection: AsyncConnection) -> set[str]:
    rows = await connection.scalars(
        text(
            "SELECT relname FROM pg_class WHERE relname IN ('jobs', 'job_events') "
            "AND relrowsecurity"
        )
    )
    return set(rows)


async def test_a_user_who_may_not_create_roles_needs_the_role_made_first(
    database_url: str, db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without CREATEROLE the migration stops with a hint; once an administrator
    has created the role, the same user migrates and grants to it."""
    suffix = secrets.token_hex(6)
    owner, database, role = f"fh_owner_{suffix}", f"fh_roles_{suffix}", f"fh_dl_{suffix}"
    password = secrets.token_hex(24)
    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as connection:
        if not await _is_superuser(connection):
            pytest.skip("creating roles and databases for the test needs a superuser")
        await connection.exec_driver_sql(f"CREATE ROLE {owner} LOGIN PASSWORD '{password}'")
        await connection.exec_driver_sql(f'CREATE DATABASE "{database}" OWNER {owner}')
    monkeypatch.setattr(roles, "DOWNLOADER_ROLE", role)
    url = make_url(database_url).set(username=owner, password=password, database=database)
    settings = Settings.model_validate({"database_url": url.render_as_string(hide_password=False)})
    try:
        with pytest.raises(DBAPIError, match=f"{role} does not exist and this user may not create"):
            await migrations.upgrade(settings)

        async with admin.connect() as connection:
            await connection.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN")
        await migrations.upgrade(settings)
        inside = create_async_engine(make_url(database_url).set(database=database))
        try:
            async with inside.connect() as connection:
                privileges = await connection.execute(
                    text(
                        "SELECT has_table_privilege(:role, 'jobs', 'UPDATE'), "
                        "has_table_privilege(:role, 'users', 'SELECT')"
                    ),
                    {"role": role},
                )
                assert privileges.one() == (True, False)
        finally:
            await inside.dispose()
    finally:
        async with admin.connect() as connection:
            await connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
            await connection.exec_driver_sql(f"DROP ROLE IF EXISTS {role}")
            await connection.exec_driver_sql(f"DROP ROLE IF EXISTS {owner}")
        await admin.dispose()


@pytest.mark.usefixtures("no_login_afterwards")
async def test_cli_migrate_sets_the_login_from_the_password_file(
    empty_database_url: str, db_engine: AsyncEngine, tmp_path: Path
) -> None:
    password_file = tmp_path / "downloader_db_password"
    password = secrets.token_hex(20)
    password_file.write_text(password + "\n", encoding="utf-8")
    result = await asyncio.to_thread(
        _cli,
        ["migrate"],
        {
            "FRAMEHALL_DATABASE_URL": empty_database_url,
            "FRAMEHALL_DOWNLOADER_DB_PASSWORD_FILE": str(password_file),
            "FRAMEHALL_LOG_FORMAT": "json",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "database_role_login_set" in result.stderr
    assert password not in result.stderr + result.stdout
    async with db_engine.connect() as connection:
        assert await _can_login(connection)
    url = make_url(empty_database_url).set(username=DOWNLOADER_ROLE, password=password)
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            assert await connection.scalar(text("SELECT current_user")) == DOWNLOADER_ROLE
    finally:
        await engine.dispose()
