"""The installer's log file: every event of every run, root only.

Event messages are logged; outcomes are not (the setup token is in the
outcome). Used by the executor and by the maintenance operations.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import TextIO

from framehall_installer.plan.runner import Emit, RunEvent

LOG_PATH = "/var/log/framehall-installer.log"


def open_log(path: str | None) -> TextIO | None:
    """Open ``path`` for appending; None for no log."""
    if path is None:
        return None
    # No symbolic link (a writable /var/log must not redirect root's
    # writes), and root-only even if the file existed with another mode.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
    except OSError:
        os.close(descriptor)
        raise
    return os.fdopen(descriptor, "a", encoding="utf-8")


def logging_emit(emit: Emit, log_file: TextIO | None, *, operation: str = "") -> Emit:
    """``emit`` that also writes each event's message to ``log_file``."""
    if log_file is None:
        return emit
    prefix = f"{operation} " if operation else ""

    def logged(event: RunEvent) -> None:
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        step = "" if event.step is None else f" step {event.step + 1}"
        # Only the message: the outcome (with the setup token) is never logged.
        log_file.write(f"{stamp} {prefix}{event.kind.value}{step}: {event.message}\n")
        log_file.flush()
        emit(event)

    return logged
