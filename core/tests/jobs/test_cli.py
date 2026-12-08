"""``framehall worker`` and the worker settings (WP-B5)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from framehall.config import QUEUE_CONCURRENCY, Settings, parse_worker_queues
from framehall.jobs import models
from framehall.jobs.registry import JOB_MODULES, load_job_types

CORE = Path(__file__).resolve().parents[2]
DB_URL = "postgresql+asyncpg://framehall:pw@db:5432/framehall"


def _framehall(settings: Settings, *args: str) -> subprocess.Popen[str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("FRAMEHALL_")}
    env.update(
        {
            "FRAMEHALL_DATABASE_URL": settings.database_url.get_secret_value(),
            "FRAMEHALL_REDIS_URL": settings.redis_url.get_secret_value(),
            "FRAMEHALL_LOG_FORMAT": "console",
        }
    )
    return subprocess.Popen(  # noqa: S603 - the test's own interpreter and fixed arguments
        [sys.executable, "-m", "framehall", *args],
        env=env,
        cwd=CORE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


@pytest.mark.parametrize(
    ("spec", "queues"),
    [
        ("default=2,media=1", {"default": 2, "media": 1}),
        (" transcode ", {"transcode": 1}),
        ("sources, media=3", {"sources": 2, "media": 3}),
    ],
)
def test_queue_specifications(spec: str, queues: dict[str, int]) -> None:
    assert parse_worker_queues(spec, QUEUE_CONCURRENCY) == queues


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("", "at least one queue"),
        ("Media=1", "invalid queue name"),
        ("media=many", "not a number"),
        ("media=0", "between 1 and 64"),
        ("media=65", "between 1 and 64"),
    ],
)
def test_invalid_queue_specifications(spec: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_worker_queues(spec)


def test_worker_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("FRAMEHALL_WORKER_QUEUES", "FRAMEHALL_JOB_LEASE_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.model_validate({"database_url": DB_URL})
    # Downloads (sources) never run in a worker that did not ask for them.
    assert defaults.worker_queues == {
        "default": 2,
        "media": 1,
        "transcode": 1,
        "metadata": 1,
        "copies": 1,
    }
    downloader = Settings.model_validate({"database_url": DB_URL, "worker_queues": "sources"})
    assert downloader.worker_queues == {"sources": 2}
    assert defaults.job_lease_seconds == 60
    assert defaults.job_retention_days == 30

    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.setenv("FRAMEHALL_WORKER_QUEUES", "transcode=2,media")
    monkeypatch.setenv("FRAMEHALL_JOB_LEASE_SECONDS", "120")
    configured = Settings()
    assert configured.worker_queues == {"transcode": 2, "media": 1}
    assert configured.job_lease_seconds == 120
    assert configured.redacted()["worker_queues"] == {"transcode": 2, "media": 1}

    for bad in ({"worker_queues": "x y"}, {"job_lease_seconds": 5}, {"worker_queues": {"a": 0}}):
        with pytest.raises(ValidationError):
            Settings.model_validate({"database_url": DB_URL, **bad})


def test_queue_names_follow_the_database_rule() -> None:
    from framehall import config

    assert config._QUEUE_NAME.pattern == models.QUEUE_PATTERN


def test_job_modules_load() -> None:
    assert load_job_types() is not None
    assert all(name.startswith("framehall.") for name in JOB_MODULES)


def test_burst_worker_exits_when_idle(settings: Settings) -> None:
    process = _framehall(settings, "worker", "--burst", "--queues", "default,media=2")
    output, _ = process.communicate(timeout=30)
    assert process.returncode == 0, output
    assert "worker_started" in output
    assert "worker_stopped" in output


def test_a_worker_serves_downloads_only_when_asked(settings: Settings) -> None:
    # No FRAMEHALL_WORKER_QUEUES: the default queues.
    process = _framehall(settings, "worker", "--burst")
    output, _ = process.communicate(timeout=30)
    assert process.returncode == 0, output
    started = next(line for line in output.splitlines() if "worker_started" in line)
    queues = "{'default': 2, 'media': 1, 'transcode': 1, 'metadata': 1, 'copies': 1}"
    assert queues in started, started

    process = _framehall(settings, "worker", "--burst", "--queues", "sources")
    output, _ = process.communicate(timeout=30)
    assert process.returncode == 0, output
    started = next(line for line in output.splitlines() if "worker_started" in line)
    assert "{'sources': 2}" in started, started


def test_worker_stops_on_sigterm(settings: Settings) -> None:
    process = _framehall(settings, "worker", "--queues", "default")
    try:
        deadline = time.monotonic() + 20
        lines: list[str] = []
        while time.monotonic() < deadline:
            line = process.stdout.readline() if process.stdout else ""
            lines.append(line)
            if "worker_started" in line:
                break
        else:
            pytest.fail("".join(lines))
        process.send_signal(signal.SIGTERM)
        output, _ = process.communicate(timeout=20)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(10)
    assert process.returncode == 0, output
    assert "worker_stopped" in output


def test_invalid_queues_on_the_command_line(settings: Settings) -> None:
    process = _framehall(settings, "worker", "--queues", "Media=1")
    output, _ = process.communicate(timeout=30)
    assert process.returncode == 2
    assert "Invalid --queues: invalid queue name 'Media'" in output
