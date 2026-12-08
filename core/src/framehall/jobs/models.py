"""Persistent jobs and their state transitions (ADR-0005).

A job moves through an explicit state machine::

    queued ──► running ──► succeeded | failed | cancelled
      ▲  │        │ ▲
      │  ▼        ▼ │
    paused   retry_scheduled

``running`` jobs carry a lease (``lease_owner``, ``lease_expires_at``) that
their worker renews; a job whose lease expired is recovered by any worker.
Every transition is recorded in ``job_events``.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, SmallInteger, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, CreatedAt, Timestamps, UUIDPrimaryKey, text_enum
from framehall.users.models import User

# Job type names: dot-separated lowercase segments, at least two (``media.analyse``).
JOB_TYPE_PATTERN = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"
JOB_TYPE_MAX_LENGTH = 100
# Queue names: lowercase letters, digits and "_", at most 32 characters.
QUEUE_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
PRIORITY_RANGE = (-100, 100)
MAX_ATTEMPTS_LIMIT = 100


class JobState(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    RETRY_SCHEDULED = "retry_scheduled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_final(self) -> bool:
        return self in FINAL_STATES


FINAL_STATES = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED})
# States a worker claims from.
WAITING_STATES = (JobState.QUEUED, JobState.RETRY_SCHEDULED)
# States that hold an idempotency key.
ACTIVE_STATES = (JobState.QUEUED, JobState.RUNNING, JobState.PAUSED, JobState.RETRY_SCHEDULED)


class JobInterruption(enum.StrEnum):
    """What someone asked a worker to do with a running job."""

    CANCEL = "cancel"
    PAUSE = "pause"


def _in(column: str, states: tuple[JobState, ...] | frozenset[JobState]) -> str:
    values = sorted(state.value for state in states)
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


ACTIVE_KEY_WHERE = f"idempotency_key IS NOT NULL AND {_in('state', ACTIVE_STATES)}"


class Job(UUIDPrimaryKey, Timestamps, Base):
    """A unit of background work. Payloads are typed per job type and never hold secrets."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(f"type ~ '{JOB_TYPE_PATTERN}'", name="type_format"),
        CheckConstraint(f"queue ~ '{QUEUE_PATTERN}'", name="queue_format"),
        CheckConstraint(
            f"priority BETWEEN {PRIORITY_RANGE[0]} AND {PRIORITY_RANGE[1]}", name="priority_range"
        ),
        CheckConstraint(
            f"max_attempts BETWEEN 1 AND {MAX_ATTEMPTS_LIMIT}", name="max_attempts_range"
        ),
        CheckConstraint("attempts BETWEEN 0 AND max_attempts", name="attempts_range"),
        CheckConstraint(
            "(state = 'running') = (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="lease_while_running",
        ),
        CheckConstraint(
            "interruption IS NULL OR state = 'running'", name="interruption_while_running"
        ),
        CheckConstraint(
            f"(finished_at IS NOT NULL) = ({_in('state', FINAL_STATES)})",
            name="finished_when_final",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_is_object"),
        CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 200", name="idempotency_key_length"
        ),
        # Workers claim by queue in priority order, oldest first.
        Index(
            "ix_jobs_claim",
            "queue",
            text("priority DESC"),
            "run_after",
            "id",
            postgresql_where=text(_in("state", WAITING_STATES)),
        ),
        Index(
            "ix_jobs_lease_expires_at",
            "lease_expires_at",
            postgresql_where=text("state = 'running'"),
        ),
        # At most one unfinished job per type and idempotency key.
        Index(
            "uq_jobs_type_idempotency_key",
            "type",
            "idempotency_key",
            unique=True,
            postgresql_where=text(ACTIVE_KEY_WHERE),
        ),
        Index(
            "ix_jobs_finished_at", "finished_at", postgresql_where=text("finished_at IS NOT NULL")
        ),
    )

    type: Mapped[str] = mapped_column(String(JOB_TYPE_MAX_LENGTH))
    queue: Mapped[str] = mapped_column(String(32))
    state: Mapped[JobState] = mapped_column(
        text_enum(JobState, name="state"), default=JobState.QUEUED
    )
    priority: Mapped[int] = mapped_column(SmallInteger, default=0, server_default=text("0"))
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    max_attempts: Mapped[int]
    run_after: Mapped[datetime] = mapped_column(server_default=text("now()"))
    lease_owner: Mapped[str | None] = mapped_column(String(200))
    lease_expires_at: Mapped[datetime | None]
    interruption: Mapped[JobInterruption | None] = mapped_column(
        text_enum(JobInterruption, name="interruption")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    # ``{"current": n, "total": n | null, "message": str | null}``
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # ``{"type": str, "message": str}`` of the last failure.
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(User.id, ondelete="SET NULL"), index=True
    )
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class JobEvent(UUIDPrimaryKey, CreatedAt, Base):
    """One state transition of a job, kept with the job and deleted with it."""

    __tablename__ = "job_events"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    from_state: Mapped[JobState | None] = mapped_column(text_enum(JobState, name="from_state"))
    to_state: Mapped[JobState] = mapped_column(text_enum(JobState, name="to_state"))
    attempt: Mapped[int]
    worker: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
