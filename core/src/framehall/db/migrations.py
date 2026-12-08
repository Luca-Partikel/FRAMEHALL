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
from framehall.db import roles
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


def role_passwords(settings: Settings) -> dict[str, str]:
    """The restricted roles that have a password configured, with it."""
    configured = {
        roles.DOWNLOADER_ROLE: settings.downloader_db_password,
        roles.WORKER_ROLE: settings.worker_db_password,
        roles.TRANSCODER_ROLE: settings.transcoder_db_password,
        roles.METADATA_ROLE: settings.metadata_db_password,
        roles.SUBSCRIPTIONS_ROLE: settings.subscriptions_db_password,
    }
    return {
        role: password.get_secret_value()
        for role, password in configured.items()
        if password is not None
    }


async def apply_role_logins(settings: Settings) -> list[str]:
    """Give the restricted roles their logins, as configured; the roles that got one."""
    passwords = role_passwords(settings)
    if not passwords:
        return []
    enabled: list[str] = []
    engine = create_engine(settings)
    try:
        async with engine.connect() as connection:
            for role, password in passwords.items():
                if await roles.enable_role_login(connection, role, password):
                    enabled.append(role)
                else:
                    # The migrations create it; someone dropped it since.
                    log.warning("database_role_missing", role=role)
            await connection.commit()
    finally:
        await engine.dispose()
    return enabled


async def check_role_privileges(settings: Settings) -> dict[str, list[str]]:
    """Warn when a restricted role can do more than its grants (Security DR-3)."""
    found: dict[str, list[str]] = {}
    engine = create_engine(settings)
    try:
        async with engine.connect() as connection:
            for role in roles.restricted_roles():
                if problems := await roles.role_problems(connection, role):
                    found[role] = problems
    finally:
        await engine.dispose()
    for role, problems in found.items():
        log.warning(
            "database_role_too_powerful",
            role=role,
            problems=problems,
            hint=f"ALTER ROLE {role} NOSUPERUSER NOCREATEROLE NOCREATEDB "
            "NOBYPASSRLS NOREPLICATION, and REVOKE the other roles from it",
        )
    return found


async def downgrade(settings: Settings, revision: str = "base") -> None:
    await _migrate(settings, "downgrade", revision)
