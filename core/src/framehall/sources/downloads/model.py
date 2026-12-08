"""Downloads and their states.

A ``Download`` is an immutable record; every action returns a new record or
raises ``DownloadStateError``. The states match the job states of ADR-0005
(``queued``, ``running``, ``paused``, ``retry_scheduled``, ``succeeded``,
``failed``, ``cancelled``), so the job framework (WP-B5) can persist them
one to one:

- ``start``: queued, or retry_scheduled once due, to running.
- ``succeed``: running to succeeded.
- ``fail``: running to retry_scheduled (retryable, attempts left) or failed.
- ``expire``: running past its time limit to failed.
- ``interrupt``: running back to queued (or failed when no attempts are left).
- ``pause``: queued, running or retry_scheduled to paused; ``resume``: to queued.
- ``cancel``: any state that is not final to cancelled.
- ``retry_now``: failed, cancelled or retry_scheduled to queued.

Pausing keeps the partial file so that the next attempt can resume it;
cancelling means the partial file is to be deleted. Only failed attempts
count towards the retry limit: a paused attempt does not, an interrupted
one (worker restart, lost lease) does, so a download that crashes the worker
every time cannot loop forever.
"""

from __future__ import annotations

import hashlib
import random as _random
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import IntEnum, StrEnum
from typing import Final

from framehall.sources.downloads.retry import INTERRUPTED, DownloadFailure, RetryPolicy
from framehall.sources.errors import DownloadStateError

TIME_LIMIT_EXCEEDED: Final = DownloadFailure(
    code="download_aborted", reason="time_limit", retryable=False
)


class Priority(IntEnum):
    LOW = 0
    NORMAL = 1
    HIGH = 2


class SourceDownloadState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    RETRY_SCHEDULED = "retry_scheduled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


DownloadState = SourceDownloadState


FINAL_STATES: Final = frozenset(
    {DownloadState.SUCCEEDED, DownloadState.FAILED, DownloadState.CANCELLED}
)


def _require_aware(name: str, value: datetime | None) -> None:
    if value is not None and value.utcoffset() is None:
        msg = f"{name} must be timezone-aware"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Download:
    """One item to download from a provider into a destination.

    ``destination_id`` names the storage the file goes to (a library's
    download directory), so the scheduler can check free space per volume.
    ``expected_bytes`` is the size the provider announced, if any.
    """

    id: str
    provider_id: str
    external_id: str
    destination_id: str
    created_at: datetime
    priority: Priority = Priority.NORMAL
    state: DownloadState = DownloadState.QUEUED
    attempts: int = 0
    failures: int = 0
    expected_bytes: int | None = None
    bytes_done: int = 0
    bytes_total: int | None = None
    started_at: datetime | None = None
    deadline_at: datetime | None = None
    next_attempt_at: datetime | None = None
    finished_at: datetime | None = None
    last_failure: DownloadFailure | None = None

    def __post_init__(self) -> None:
        for name in ("id", "provider_id", "external_id", "destination_id"):
            if not getattr(self, name):
                msg = f"{name} must not be empty"
                raise ValueError(msg)
        for name in ("created_at", "started_at", "deadline_at", "next_attempt_at", "finished_at"):
            _require_aware(name, getattr(self, name))
        if min(self.attempts, self.failures, self.bytes_done) < 0 or self.failures > self.attempts:
            msg = "counters must not be negative, and failures not above attempts"
            raise ValueError(msg)
        for name in ("expected_bytes", "bytes_total"):
            value = getattr(self, name)
            if value is not None and value < 0:
                msg = f"{name} must not be negative"
                raise ValueError(msg)

    @property
    def is_final(self) -> bool:
        return self.state in FINAL_STATES

    @property
    def target(self) -> tuple[str, str, str]:
        """What the download writes: the item at a provider into a destination.

        At most one download per target may run, because partial files (for
        YouTube its staging directory) are keyed by item and destination.
        """
        return (self.provider_id, self.external_id, self.destination_id)

    @property
    def idempotency_key(self) -> str:
        """A bounded key for the job framework's unique index on non-final
        jobs (ADR-0005), so the same target cannot be queued twice."""
        digest = hashlib.sha256("\0".join(self.target).encode("utf-8")).hexdigest()
        return f"download:{digest}"

    @property
    def remaining_bytes(self) -> int | None:
        """Bytes still to write, if the size is known."""
        total = self.bytes_total if self.bytes_total is not None else self.expected_bytes
        if total is None:
            return None
        return max(total - self.bytes_done, 0)

    def is_due(self, now: datetime) -> bool:
        """Whether the scheduler may start it now."""
        if self.state is DownloadState.QUEUED:
            return True
        return (
            self.state is DownloadState.RETRY_SCHEDULED
            and self.next_attempt_at is not None
            and self.next_attempt_at <= now
        )

    def _require(self, action: str, *states: DownloadState) -> None:
        if self.state not in states:
            raise DownloadStateError(self.state.value, action)

    def start(self, *, now: datetime, time_limit: timedelta) -> Download:
        """A worker starts an attempt; it must end by ``deadline_at`` (N7)."""
        self._require("start", DownloadState.QUEUED, DownloadState.RETRY_SCHEDULED)
        if not self.is_due(now):
            raise DownloadStateError(self.state.value, "start before its retry time")
        if time_limit <= timedelta(0):
            msg = "time_limit must be positive"
            raise ValueError(msg)
        return replace(
            self,
            state=DownloadState.RUNNING,
            attempts=self.attempts + 1,
            started_at=now,
            deadline_at=now + time_limit,
            next_attempt_at=None,
        )

    def record_progress(self, *, bytes_done: int, bytes_total: int | None) -> Download:
        self._require("report progress", DownloadState.RUNNING)
        if bytes_done < 0 or (bytes_total is not None and bytes_total < 0):
            msg = "progress must not be negative"
            raise ValueError(msg)
        return replace(self, bytes_done=bytes_done, bytes_total=bytes_total)

    def succeed(self, *, now: datetime, size_bytes: int) -> Download:
        self._require("succeed", DownloadState.RUNNING)
        if size_bytes < 0:
            msg = "size_bytes must not be negative"
            raise ValueError(msg)
        return replace(
            self,
            state=DownloadState.SUCCEEDED,
            bytes_done=size_bytes,
            bytes_total=size_bytes,
            deadline_at=None,
            finished_at=now,
            last_failure=None,
        )

    def fail(
        self,
        failure: DownloadFailure,
        *,
        now: datetime,
        policy: RetryPolicy,
        random: Callable[[], float] = _random.random,
    ) -> Download:
        """End the attempt with ``failure``: retry later or fail for good."""
        self._require("fail", DownloadState.RUNNING)
        failures = self.failures + 1
        if failure.retryable and not policy.gives_up(failures):
            return replace(
                self,
                state=DownloadState.RETRY_SCHEDULED,
                failures=failures,
                deadline_at=None,
                next_attempt_at=now + policy.delay(failures, random),
                last_failure=failure,
            )
        return replace(
            self,
            state=DownloadState.FAILED,
            failures=failures,
            deadline_at=None,
            finished_at=now,
            last_failure=failure,
        )

    def interrupt(self, *, now: datetime, policy: RetryPolicy) -> Download:
        """The worker stopped during the attempt: back to the queue, in its place."""
        self._require("be interrupted", DownloadState.RUNNING)
        failures = self.failures + 1
        if policy.gives_up(failures):
            return replace(
                self,
                state=DownloadState.FAILED,
                failures=failures,
                deadline_at=None,
                finished_at=now,
                last_failure=INTERRUPTED,
            )
        return replace(
            self,
            state=DownloadState.QUEUED,
            failures=failures,
            deadline_at=None,
            last_failure=INTERRUPTED,
        )

    def is_overdue(self, now: datetime) -> bool:
        return (
            self.state is DownloadState.RUNNING
            and self.deadline_at is not None
            and now >= self.deadline_at
        )

    def expire(self, *, now: datetime) -> Download:
        """The attempt ran past its time limit: fail for good (review note N7)."""
        self._require("expire", DownloadState.RUNNING)
        if not self.is_overdue(now):
            raise DownloadStateError(self.state.value, "expire before its time limit")
        return replace(
            self,
            state=DownloadState.FAILED,
            failures=self.failures + 1,
            deadline_at=None,
            finished_at=now,
            last_failure=TIME_LIMIT_EXCEEDED,
        )

    def pause(self) -> Download:
        """Stop or hold the download; its partial file is kept."""
        self._require(
            "pause", DownloadState.QUEUED, DownloadState.RUNNING, DownloadState.RETRY_SCHEDULED
        )
        return replace(self, state=DownloadState.PAUSED, deadline_at=None, next_attempt_at=None)

    def resume(self) -> Download:
        self._require("resume", DownloadState.PAUSED)
        return replace(self, state=DownloadState.QUEUED)

    def cancel(self, *, now: datetime) -> Download:
        """Stop for good; its partial file is to be deleted."""
        if self.is_final:
            raise DownloadStateError(self.state.value, "cancel")
        return replace(
            self,
            state=DownloadState.CANCELLED,
            deadline_at=None,
            next_attempt_at=None,
            finished_at=now,
        )

    def retry_now(self) -> Download:
        """A user asks to try again: failed and cancelled downloads start over
        with a fresh retry count; a scheduled retry is moved forward."""
        self._require(
            "retry", DownloadState.FAILED, DownloadState.CANCELLED, DownloadState.RETRY_SCHEDULED
        )
        if self.state is DownloadState.RETRY_SCHEDULED:
            return replace(self, state=DownloadState.QUEUED, next_attempt_at=None)
        restarted = replace(
            self,
            state=DownloadState.QUEUED,
            failures=0,
            finished_at=None,
            next_attempt_at=None,
            last_failure=None,
        )
        if self.state is DownloadState.CANCELLED:
            # The partial file of a cancelled download is gone.
            return replace(restarted, bytes_done=0, bytes_total=None)
        return restarted
