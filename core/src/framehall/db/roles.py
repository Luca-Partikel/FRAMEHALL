"""Restricted database roles for processes that need less than Core.

Every process that runs jobs connects as its own role with grants on the
tables its jobs use and nothing else (no accounts, sessions or audit unless a
job really writes them; docs/DATABASE.md, "Database roles"):

- ``framehall_downloader``: the ``sources`` queue (Security DL-1);
- ``framehall_worker``: the ``media`` queue, library scans and keyframes;
- ``framehall_transcoder``: the ``transcode`` and ``copies`` queues (FFmpeg);
- ``framehall_metadata``: the ``metadata`` queue (provider answers);
- ``framehall_subscriptions``: the ``default`` queue (the Source Manager's
  subscription cycle).

Migrations create the roles (``NOLOGIN``) and grant per table; ``framehall
migrate`` gives a role a login when its password is configured (for example
``FRAMEHALL_DOWNLOADER_DB_PASSWORD_FILE``).

Roles belong to the whole PostgreSQL cluster, grants to one database: creating
a role is idempotent and downgrades only revoke grants, never drop the role.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from typing import Final

from alembic import op
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

DOWNLOADER_ROLE: Final = "framehall_downloader"
WORKER_ROLE: Final = "framehall_worker"
TRANSCODER_ROLE: Final = "framehall_transcoder"
METADATA_ROLE: Final = "framehall_metadata"
SUBSCRIPTIONS_ROLE: Final = "framehall_subscriptions"
SCRAM_ITERATIONS: Final = 4096
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_PRIVILEGES: Final = frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"})


def restricted_roles() -> tuple[str, ...]:
    """Every restricted role, read at call time (tests rename them)."""
    return (DOWNLOADER_ROLE, WORKER_ROLE, TRANSCODER_ROLE, METADATA_ROLE, SUBSCRIPTIONS_ROLE)


def _role(role: str) -> str:
    if not _IDENTIFIER.fullmatch(role):
        msg = f"not a plain role name: {role!r}"
        raise ValueError(msg)
    return role


def _ensure_role(role: str) -> str:
    """Create the role unless it exists. Creating it needs ``CREATEROLE``; an
    administrator may create it beforehand instead (docs/DATABASE.md)."""
    return f"""
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
        CREATE ROLE {role} NOLOGIN;
    END IF;
EXCEPTION
    WHEN duplicate_object THEN
        NULL;  -- created by a migration of another database at the same moment
    WHEN insufficient_privilege THEN
        RAISE EXCEPTION 'the database role {role} does not exist and this user may not create it'
            USING HINT = 'Migrate as a user with CREATEROLE, or have an administrator run '
                         'CREATE ROLE {role} NOLOGIN first.';
END
$$"""


def _if_role_exists(role: str, *statements: str) -> str:
    """Run SQL ``statements`` (string expressions) only where the role exists:
    a downgrade never fails because an administrator dropped it."""
    body = "\n".join(f"        EXECUTE {statement};" for statement in statements)
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
{body}
    END IF;
END
$$"""


def _checked(table: str, privileges: tuple[str, ...]) -> str:
    if not _IDENTIFIER.fullmatch(table):
        msg = f"not a plain table name: {table!r}"
        raise ValueError(msg)
    if not privileges or not set(privileges) <= _PRIVILEGES:
        msg = f"privileges must be some of {sorted(_PRIVILEGES)}"
        raise ValueError(msg)
    return ", ".join(sorted(set(privileges)))


def grant_to(role: str, table: str, *privileges: str) -> None:
    """In a migration: let ``role`` use ``table`` (creating the role if needed).
    Name exactly the privileges its jobs need."""
    listed = _checked(table, privileges)
    role = _role(role)
    op.execute(_ensure_role(role))
    op.execute(
        f"""
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO {role}', current_database());
END
$$"""
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
    op.execute(f"GRANT {listed} ON TABLE {table} TO {role}")


def grant_columns_to(role: str, table: str, privilege: str, *columns: str) -> None:
    """In a migration: ``privilege`` (``SELECT``, ``UPDATE``, ``INSERT``) on these
    columns of ``table`` only (creating the role if needed)."""
    _checked(table, (privilege,))
    if not columns or not all(_IDENTIFIER.fullmatch(column) for column in columns):
        msg = f"not plain column names: {columns!r}"
        raise ValueError(msg)
    role = _role(role)
    op.execute(_ensure_role(role))
    listed = ", ".join(columns)
    op.execute(f"GRANT {privilege} ({listed}) ON TABLE {table} TO {role}")


def revoke_columns_from(role: str, table: str, privilege: str, *columns: str) -> None:
    """In a downgrade: take ``privilege`` on these columns of ``table`` back."""
    _checked(table, (privilege,))
    if not columns or not all(_IDENTIFIER.fullmatch(column) for column in columns):
        msg = f"not plain column names: {columns!r}"
        raise ValueError(msg)
    role = _role(role)
    listed = ", ".join(columns)
    op.execute(
        _if_role_exists(role, f"'REVOKE {privilege} ({listed}) ON TABLE {table} FROM {role}'")
    )


def revoke_from(role: str, table: str) -> None:
    """In a downgrade: take every privilege on ``table`` back (the role stays)."""
    _checked(table, ("SELECT",))
    role = _role(role)
    op.execute(_if_role_exists(role, f"'REVOKE ALL ON TABLE {table} FROM {role}'"))


def revoke_database_from(role: str) -> None:
    """In a downgrade: no more connecting to or looking into this database."""
    role = _role(role)
    op.execute(
        _if_role_exists(
            role,
            f"'REVOKE USAGE ON SCHEMA public FROM {role}'",
            f"format('REVOKE CONNECT ON DATABASE %I FROM {role}', current_database())",
        )
    )


# The downloader's helpers, as the migrations that created its role call them.


def grant_to_downloader(table: str, *privileges: str) -> None:
    grant_to(DOWNLOADER_ROLE, table, *privileges)


def grant_columns_to_downloader(table: str, privilege: str, *columns: str) -> None:
    grant_columns_to(DOWNLOADER_ROLE, table, privilege, *columns)


def revoke_from_downloader(table: str) -> None:
    revoke_from(DOWNLOADER_ROLE, table)


def revoke_database_from_downloader() -> None:
    revoke_database_from(DOWNLOADER_ROLE)


async def role_exists(connection: AsyncConnection, role: str) -> bool:
    return bool(
        await connection.scalar(
            text("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = :role)"), {"role": role}
        )
    )


async def downloader_role_exists(connection: AsyncConnection) -> bool:
    return await role_exists(connection, DOWNLOADER_ROLE)


def scram_verifier(
    password: str, *, salt: bytes | None = None, iterations: int = SCRAM_ITERATIONS
) -> str:
    """The SCRAM-SHA-256 verifier PostgreSQL stores for ``password``.

    Sending the verifier instead of the password keeps the password out of
    the server's statement log. Only printable ASCII is accepted, which needs
    no SASLprep normalisation.
    """
    if not password or not all(" " < char <= "~" for char in password):
        msg = "the password must be printable ASCII without spaces"
        raise ValueError(msg)
    salt = salt if salt is not None else secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("ascii"), salt, iterations)
    client_key = hmac.digest(salted, b"Client Key", "sha256")
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.digest(salted, b"Server Key", "sha256")

    def b64(value: bytes) -> str:
        return base64.b64encode(value).decode("ascii")

    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


async def role_problems(connection: AsyncConnection, role: str) -> list[str]:
    """What makes a restricted role more than its grants (Security DR-3):
    attributes like ``SUPERUSER`` or ``BYPASSRLS``, and other roles it belongs to.
    An administrator who creates the role beforehand might add them."""
    row = (
        await connection.execute(
            text(
                """
                SELECT array_remove(ARRAY[
                    CASE WHEN rolsuper THEN 'SUPERUSER' END,
                    CASE WHEN rolcreaterole THEN 'CREATEROLE' END,
                    CASE WHEN rolcreatedb THEN 'CREATEDB' END,
                    CASE WHEN rolbypassrls THEN 'BYPASSRLS' END,
                    CASE WHEN rolreplication THEN 'REPLICATION' END
                ], NULL),
                ARRAY(
                    SELECT 'member of ' || quote_ident(granted.rolname)
                    FROM pg_auth_members m JOIN pg_roles granted ON granted.oid = m.roleid
                    WHERE m.member = r.oid ORDER BY granted.rolname
                )
                FROM pg_roles r WHERE r.rolname = :role
                """
            ),
            {"role": role},
        )
    ).first()
    if row is None:
        return []
    attributes, memberships = row
    return [*attributes, *memberships]


async def downloader_role_problems(connection: AsyncConnection) -> list[str]:
    return await role_problems(connection, DOWNLOADER_ROLE)


async def enable_role_login(connection: AsyncConnection, role: str, password: str) -> bool:
    """Give ``role`` a login with ``password``; False if the role does not exist
    (migrations have not created it)."""
    role = _role(role)
    if not await role_exists(connection, role):
        return False
    verifier = scram_verifier(password)  # base64, "$" and ":" only: safe in a literal
    # A utility statement takes no bind parameters; sent as is, past SQLAlchemy's
    # own ":name" parameter parsing.
    await connection.exec_driver_sql(f"ALTER ROLE {role} LOGIN PASSWORD '{verifier}'")
    return True


async def enable_downloader_login(connection: AsyncConnection, password: str) -> bool:
    """Give ``framehall_downloader`` a login with ``password``; False if the role
    does not exist (migrations have not created it)."""
    return await enable_role_login(connection, DOWNLOADER_ROLE, password)
