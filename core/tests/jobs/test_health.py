"""The worker's health file and ``framehall worker --check``."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.jobs.health import (
    Health,
    check_health,
    default_max_age,
    health_file_path,
    write_health,
)
from framehall.jobs.types import JobTypeRegistry
from framehall.jobs.worker import Worker
from tests.jobs.conftest import fast_config, running
from tests.test_migrations import _cli

Sessions = async_sessionmaker[AsyncSession]
DB_URL = "postgresql+asyncpg://framehall:unused@127.0.0.1:1/framehall"


def _health(at: float, *, database: bool = True) -> Health:
    return Health(at=at, pid=os.getpid(), database_available=database, running_jobs=2)


def test_a_fresh_report_is_healthy(tmp_path: Path) -> None:
    path = tmp_path / "worker.health"
    now = time.time()
    write_health(path, _health(now))
    assert check_health(path, 60, now=now + 30) == (True, "the worker is running 2 job(s)")
    assert path.stat().st_mode & 0o777 == 0o600
    assert [entry.name for entry in tmp_path.iterdir()] == ["worker.health"]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "no health file"),
        (b"", "not one a worker wrote"),
        (b"[1, 2]", "not one a worker wrote"),
        (b'{"at": "soon"}', "not one a worker wrote"),
        (b" " * 5000, "not one a worker wrote"),
    ],
)
def test_missing_or_foreign_files_are_unhealthy(
    tmp_path: Path, content: bytes | None, reason: str
) -> None:
    path = tmp_path / "worker.health"
    if content is not None:
        path.write_bytes(content)
    healthy, message = check_health(path, 60)
    assert not healthy
    assert reason in message


def test_old_reports_and_a_lost_database_are_unhealthy(tmp_path: Path) -> None:
    path = tmp_path / "worker.health"
    now = time.time()
    write_health(path, _health(now - 120))
    assert check_health(path, 60, now=now) == (
        False,
        "the worker has not reported for 120 s (limit 60 s)",
    )
    write_health(path, _health(now, database=False))
    assert check_health(path, 60, now=now) == (False, "the worker cannot reach the database")
    assert default_max_age(5) == 60
    assert default_max_age(30) == 120


def test_links_are_neither_followed_nor_written_through(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_text(json.dumps({"at": time.time(), "pid": 1, "database_available": True,
                                  "running_jobs": 0}))  # fmt: skip
    path = tmp_path / "worker.health"
    path.symlink_to(target)
    healthy, message = check_health(path, 60)
    assert not healthy
    assert "cannot open" in message
    # Writing replaces the link itself; the file it pointed at stays as it was.
    before = target.read_text()
    write_health(path, _health(time.time()))
    assert not path.is_symlink()
    assert target.read_text() == before


async def test_a_running_worker_keeps_its_report_fresh(
    sessionmaker: Sessions, registry: JobTypeRegistry, tmp_path: Path
) -> None:
    path = tmp_path / "worker.health"
    worker = Worker(sessionmaker, fast_config(health_file=path), registry=registry)
    async with running(worker):
        for _ in range(100):
            if path.exists():
                break
            await asyncio.sleep(0.05)
        first = json.loads(path.read_text())["at"]
        await asyncio.sleep(1.3)
        assert check_health(path, 60)[0]
        assert json.loads(path.read_text())["at"] > first


async def test_cli_check_reads_only_the_file(tmp_path: Path) -> None:
    path = tmp_path / "worker.health"
    # The database URL points nowhere: the check never connects.
    env = {"FRAMEHALL_DATABASE_URL": DB_URL, "FRAMEHALL_WORKER_HEALTH_FILE": str(path)}
    missing = await asyncio.to_thread(_cli, ["worker", "--check"], env)
    assert missing.returncode == 1
    assert "no health file" in missing.stderr
    write_health(path, _health(time.time() - 30))
    healthy = await asyncio.to_thread(_cli, ["worker", "--check"], env)
    assert healthy.returncode == 0, healthy.stderr
    assert "running 2 job(s)" in healthy.stdout
    stale = await asyncio.to_thread(_cli, ["worker", "--check", "--max-age", "10"], env)
    assert stale.returncode == 1
    assert "has not reported" in stale.stderr
    refused = await asyncio.to_thread(_cli, ["worker", "--check", "--max-age", "0"], env)
    assert refused.returncode == 2


def test_settings_load_without_a_temporary_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    # `framehall migrate` runs in a read-only container without a /tmp: only
    # the worker and its check look for the temporary directory.
    def no_temporary_directory() -> str:
        raise FileNotFoundError("no usable temporary directory")

    monkeypatch.setattr(tempfile, "gettempdir", no_temporary_directory)
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.delenv("FRAMEHALL_WORKER_HEALTH_FILE", raising=False)
    assert Settings().worker_health_file is None


def test_the_health_file_is_in_the_temporary_directory_unless_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    assert health_file_path(None) == tmp_path / "framehall-worker.health"
    configured = tmp_path / "elsewhere.health"
    assert health_file_path(configured) == configured
