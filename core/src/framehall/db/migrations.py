"""Alembic integration used by the CLI, the readiness check and tests.

The migration scripts live in ``core/migrations`` in the source tree and are
packaged as ``framehall/migrations`` in wheels, so both layouts are looked up.
"""

from __future__ import annotations

from pathlib import Path

import structlog
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

from framehall.config import Settings
from framehall.db.roles import DOWNLOADER_ROLE, downloader_role_problems, enable_downloader_login
from framehall.db.session import create_engine

log = structlog.get_logger(__name__)

# Arbitrary constant identifying the FRAMEHALL migration lock in pg_locks.
MIGRATION_LOCK_KEY = 0x46524D48  # "FRMH"


def migrations_path() -> Path:
    package_dir = Path(__file__).resolve().parent.parent
    for candidate in (package_dir / "migrations", package_dir.parent.parent / "migrations"):
        if (candidate / "env.py").is_file():
            return candidate
    msg = "FRAMEHALL migration scripts not found"
    raise FileNotFoundError(msg)


def alembic_config(database_url: str | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(migrations_path()))
    if database_url is not None:
        # ConfigParser interpolation treats "%" specially.
        config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def script_heads() -> list[str]:
    return list(ScriptDirectory.from_config(alembic_config()).get_heads())


async def database_revisions(connection: AsyncConnection) -> list[str]:
    """Revisions recorded in ``alembic_version``; empty when the table is absent."""
    exists = await connection.scalar(text("SELECT to_regclass('alembic_version') IS NOT NULL"))
    if not exists:
        return []
    result = await connection.execute(text("SELECT version_num FROM alembic_version"))
    return [row[0] for row in result]


def _run(connection: Connection, action: str, revision: str) -> None:
    config = alembic_config()
    config.attributes["connection"] = connection
    if action == "upgrade":
        command.upgrade(config, revision)
    else:
        command.downgrade(config, revision)


async def _migrate(settings: Settings, action: str, revision: str) -> None:
    engine = create_engine(settings)
    try:
        async with engine.connect() as connection:
            # Session-level advisory lock: concurrent starts wait instead of racing.
            await connection.execute(
                text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY}
            )
            await connection.commit()
            try:
                await connection.run_sync(_run, action, revision)
                await connection.commit()
            finally:
                await connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY}
                )
                await connection.commit()
    finally:
        await engine.dispose()


async def upgrade(settings: Settings, revision: str = "head") -> None:
    await _migrate(settings, "upgrade", revision)


async def apply_role_logins(settings: Settings) -> bool:
    """Give the restricted roles their logins, as configured; True if one was set."""
    password = settings.downloader_db_password
    if password is None:
        return False
    engine = create_engine(settings)
    try:
        async with engine.connect() as connection:
            enabled = await enable_downloader_login(connection, password.get_secret_value())
            await connection.commit()
    finally:
        await engine.dispose()
    if not enabled:
        # The migrations create it; someone dropped it since.
        log.warning("database_role_missing", role=DOWNLOADER_ROLE)
    return enabled


async def check_role_privileges(settings: Settings) -> list[str]:
    """Warn when a restricted role can do more than its grants (Security DR-3)."""
    engine = create_engine(settings)
    try:
        async with engine.connect() as connection:
            problems = await downloader_role_problems(connection)
    finally:
        await engine.dispose()
    if problems:
        log.warning(
            "database_role_too_powerful",
            role=DOWNLOADER_ROLE,
            problems=problems,
            hint=f"ALTER ROLE {DOWNLOADER_ROLE} NOSUPERUSER NOCREATEROLE NOCREATEDB "
            "NOBYPASSRLS NOREPLICATION, and REVOKE the other roles from it",
        )
    return problems


async def downgrade(settings: Settings, revision: str = "base") -> None:
    await _migrate(settings, "downgrade", revision)
