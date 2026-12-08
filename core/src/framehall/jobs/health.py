"""A worker's health file, for container health checks (``framehall worker --check``).

The worker rewrites the file after every pass of its loop (at most once a
second); the check only reads it. So the check needs neither the database
nor Valkey, and works for every worker the same way, the downloader with its
restricted role included. Keep the file on a filesystem of the container
itself (``/tmp``), not on a shared volume.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# A loop pass waits at most the poll interval; anything far older means stuck.
MIN_MAX_AGE: Final = 60.0
MAX_FILE_BYTES: Final = 4096
FILE_NAME: Final = "framehall-worker.health"


def health_file_path(configured: Path | None) -> Path:
    """The configured health file, or one in the system's temporary directory.

    Looked up only by the worker and its check: finding the temporary
    directory writes a probe file there, which a read-only container without
    a ``/tmp`` cannot do.
    """
    if configured is not None:
        return configured
    return Path(tempfile.gettempdir()) / FILE_NAME


@dataclass(frozen=True)
class Health:
    at: float
    pid: int
    database_available: bool
    running_jobs: int


def write_health(path: Path, health: Health) -> None:
    """Replace the health file in one step (blocking)."""
    data = json.dumps(
        {
            "at": health.at,
            "pid": health.pid,
            "database_available": health.database_available,
            "running_jobs": health.running_jobs,
        }
    ).encode()
    partial = path.with_name(f".{path.name}.{os.getpid()}.partial")
    descriptor = os.open(
        partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
    )
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
        os.replace(partial, path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def default_max_age(poll_interval: float) -> float:
    return max(MIN_MAX_AGE, 4 * poll_interval)


def check_health(path: Path, max_age: float, now: float | None = None) -> tuple[bool, str]:
    """Whether the worker behind ``path`` is alive and reaches its database."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False, f"no health file at {path}: the worker has not started"
    except OSError as error:
        return False, f"cannot open the health file: {error.strerror}"
    with os.fdopen(descriptor, "rb") as file:
        raw = file.read(MAX_FILE_BYTES + 1)
    try:
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError
        values = json.loads(raw)
        health = Health(
            at=float(values["at"]),
            pid=int(values["pid"]),
            database_available=bool(values["database_available"]),
            running_jobs=int(values["running_jobs"]),
        )
    except (ValueError, KeyError, TypeError):
        return False, "the health file is not one a worker wrote"
    age = (time.time() if now is None else now) - health.at
    if age > max_age:
        return False, f"the worker has not reported for {age:.0f} s (limit {max_age:.0f} s)"
    if not health.database_available:
        return False, "the worker cannot reach the database"
    return True, f"the worker is running {health.running_jobs} job(s)"
