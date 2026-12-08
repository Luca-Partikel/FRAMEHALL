"""A throwaway PostgreSQL role and database for one end-to-end run.

The role gets a random password. Core connects with that role, so the tests
can check that the password never appears in anything Core prints.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql

_DRIVER_SCHEMES = ("postgresql+asyncpg", "postgresql+psycopg", "postgres")
# framehall.db.roles: the roles Core's migrations grant to.
RESTRICTED_ROLES = (
    "framehall_downloader",
    "framehall_worker",
    "framehall_transcoder",
    "framehall_metadata",
    "framehall_subscriptions",
)


@dataclass(frozen=True)
class Database:
    name: str
    role: str
    password: str
    host: str
    port: int

    @property
    def core_url(self) -> str:
        """Connection URL in the form Core expects (asyncpg driver)."""
        return (
            f"postgresql+asyncpg://{self.role}:{self.password}@{self.host}:{self.port}/{self.name}"
        )


def libpq_url(url: str) -> str:
    """Turn a SQLAlchemy-style URL into one libpq understands."""
    parts = urlsplit(url)
    if parts.scheme in _DRIVER_SCHEMES:
        parts = parts._replace(scheme="postgresql")
    if parts.scheme != "postgresql":
        msg = f"not a PostgreSQL URL: scheme {parts.scheme!r}"
        raise ValueError(msg)
    return urlunsplit(parts)


@contextmanager
def throwaway_database(admin_url: str) -> Iterator[Database]:
    """Create a role and a database owned by it; drop both afterwards.

    The role in ``admin_url`` needs CREATEDB and CREATEROLE (the superuser of
    the development and CI containers has both).
    """
    url = libpq_url(admin_url)
    parts = urlsplit(url)
    suffix = secrets.token_hex(6)
    database = Database(
        name=f"framehall_e2e_{suffix}",
        role=f"framehall_e2e_{suffix}",
        # Hex only, so the password needs no URL quoting.
        password=secrets.token_hex(24),
        host=parts.hostname or "127.0.0.1",
        port=parts.port or 5432,
    )
    role = sql.Identifier(database.role)
    name = sql.Identifier(database.name)
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(database.password))
        )
        try:
            # Membership lets a non-superuser admin create a database owned by the role.
            admin.execute(sql.SQL("GRANT {} TO CURRENT_USER").format(role))
            admin.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(name, role))
            # Core's migrations grant to the workers' restricted roles; the
            # throwaway role may not create roles, so the admin creates them, as
            # docs/DATABASE.md describes. Roles belong to the cluster: they stay.
            for restricted in RESTRICTED_ROLES:
                admin.execute(
                    sql.SQL(
                        "DO $$ BEGIN CREATE ROLE {} NOLOGIN; "
                        "EXCEPTION WHEN duplicate_object THEN NULL; END $$"
                    ).format(sql.Identifier(restricted))
                )
        except BaseException:
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(role))
            raise
    try:
        yield database
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(role))
