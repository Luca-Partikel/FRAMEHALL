"""Restricted database roles for processes that need less than Core (Security DL-1).

The downloader runs only the ``sources`` queue and talks to the internet, so
it connects as ``framehall_downloader``: a role with grants on the tables its
jobs use and nothing else (no ``users``, sessions or audit). Migrations create
the role (``NOLOGIN``) and grant per table; ``framehall migrate`` gives it a
login when a password is configured (``FRAMEHALL_DOWNLOADER_DB_PASSWORD_FILE``).

Roles belong to the whole PostgreSQL cluster, grants to one database: creating
the role is idempotent and downgrades only revoke grants, never drop the role.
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
SCRAM_ITERATIONS: Final = 4096
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_PRIVILEGES: Final = frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"})


def _ensure_role() -> str:
    """Create the role unless it exists. Creating it needs ``CREATEROLE``; an
    administrator may create it beforehand instead (docs/DATABASE.md)."""
    role = DOWNLOADER_ROLE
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


def _if_role_exists(*statements: str) -> str:
    """Run SQL ``statements`` (string expressions) only where the role exists:
    a downgrade never fails because an administrator dropped it."""
    body = "\n".join(f"        EXECUTE {statement};" for statement in statements)
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{DOWNLOADER_ROLE}') THEN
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


def grant_to_downloader(table: str, *privileges: str) -> None:
    """In a migration: let ``framehall_downloader`` use ``table`` (creating the role
    if needed). Name exactly the privileges its jobs need."""
    listed = _checked(table, privileges)
    role = DOWNLOADER_ROLE
    op.execute(_ensure_role())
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


def grant_columns_to_downloader(table: str, privilege: str, *columns: str) -> None:
    """In a migration, after ``grant_to_downloader``: ``privilege`` (``UPDATE``,
    ``INSERT``) on these columns of ``table`` only."""
    _checked(table, (privilege,))
    if not columns or not all(_IDENTIFIER.fullmatch(column) for column in columns):
        msg = f"not plain column names: {columns!r}"
        raise ValueError(msg)
    listed = ", ".join(columns)
    op.execute(f"GRANT {privilege} ({listed}) ON TABLE {table} TO {DOWNLOADER_ROLE}")


def revoke_from_downloader(table: str) -> None:
    """In a downgrade: take every privilege on ``table`` back (the role stays)."""
    _checked(table, ("SELECT",))
    op.execute(_if_role_exists(f"'REVOKE ALL ON TABLE {table} FROM {DOWNLOADER_ROLE}'"))


def revoke_database_from_downloader() -> None:
    """In a downgrade: no more connecting to or looking into this database."""
    role = DOWNLOADER_ROLE
    op.execute(
        _if_role_exists(
            f"'REVOKE USAGE ON SCHEMA public FROM {role}'",
            f"format('REVOKE CONNECT ON DATABASE %I FROM {role}', current_database())",
        )
    )


async def downloader_role_exists(connection: AsyncConnection) -> bool:
    return bool(
        await connection.scalar(
            text("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = :role)"),
            {"role": DOWNLOADER_ROLE},
        )
    )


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


async def downloader_role_problems(connection: AsyncConnection) -> list[str]:
    """What makes ``framehall_downloader`` more than its grants (Security DR-3):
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
            {"role": DOWNLOADER_ROLE},
        )
    ).first()
    if row is None:
        return []
    attributes, memberships = row
    return [*attributes, *memberships]


async def enable_downloader_login(connection: AsyncConnection, password: str) -> bool:
    """Give ``framehall_downloader`` a login with ``password``; False if the role
    does not exist (migrations have not created it)."""
    if not await downloader_role_exists(connection):
        return False
    verifier = scram_verifier(password)  # base64, "$" and ":" only: safe in a literal
    # A utility statement takes no bind parameters; sent as is, past SQLAlchemy's
    # own ":name" parameter parsing.
    await connection.exec_driver_sql(f"ALTER ROLE {DOWNLOADER_ROLE} LOGIN PASSWORD '{verifier}'")
    return True
