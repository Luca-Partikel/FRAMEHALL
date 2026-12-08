from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from framehall.config import Settings
from framehall.db import migrations
from framehall.db.base import Base


def test_single_migration_head() -> None:
    heads = migrations.script_heads()
    assert len(heads) <= 1, f"multiple Alembic heads, rebase and re-point down_revision: {heads}"


def test_migrations_directory_is_found() -> None:
    path = migrations.migrations_path()
    assert (path / "env.py").is_file()
    assert (path / "versions").is_dir()


async def test_upgrade_and_downgrade(settings: Settings) -> None:
    await migrations.upgrade(settings)
    engine = create_async_engine(settings.database_url.get_secret_value())
    try:
        async with engine.connect() as connection:
            assert sorted(await migrations.database_revisions(connection)) == sorted(
                migrations.script_heads()
            )
            tables = set(
                (
                    await connection.execute(
                        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                    )
                ).scalars()
            )
            assert set(Base.metadata.tables) <= tables
            held = await connection.scalar(
                text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
            )
            assert held == 0  # the migration lock was released
        await migrations.downgrade(settings, "base")
        async with engine.connect() as connection:
            assert await migrations.database_revisions(connection) == []
    finally:
        await engine.dispose()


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


def test_cli_migrate(settings: Settings) -> None:
    result = _cli(
        ["migrate"],
        {
            "FRAMEHALL_DATABASE_URL": settings.database_url.get_secret_value(),
            "FRAMEHALL_LOG_FORMAT": "console",
        },
    )
    assert result.returncode == 0, result.stderr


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
