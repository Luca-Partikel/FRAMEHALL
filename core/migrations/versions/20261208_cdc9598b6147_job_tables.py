"""Persistent jobs and their transition log (WP-B5, ADR-0005).

Creates ``jobs`` and ``job_events``. States and interruption requests are text
columns with check constraints (docs/DATABASE.md). The downgrade drops both
tables and with them every queued, running and finished job.

Revision ID: cdc9598b6147
Revises: 5c1e0a7d2f43
Create Date: 2026-12-08 02:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "cdc9598b6147"
down_revision: str | None = "5c1e0a7d2f43"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_STATES = (
    "queued",
    "running",
    "paused",
    "retry_scheduled",
    "succeeded",
    "failed",
    "cancelled",
)
INTERRUPTIONS = ("cancel", "pause")
FINAL_STATES = "'cancelled', 'failed', 'succeeded'"
WAITING_STATES = "'queued', 'retry_scheduled'"
ACTIVE_STATES = "'paused', 'queued', 'retry_scheduled', 'running'"


def _one_of(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _timestamp(name: str, *, nullable: bool = False) -> sa.Column[object]:
    if nullable:
        return sa.Column(name, sa.DateTime(timezone=True), nullable=True)
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=100), nullable=False),
        sa.Column("queue", sa.String(length=32), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "run_after", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("lease_owner", sa.String(length=200), nullable=True),
        _timestamp("lease_expires_at", nullable=True),
        sa.Column("interruption", sa.String(length=32), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("progress", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        _timestamp("started_at", nullable=True),
        _timestamp("finished_at", nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_jobs_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(_one_of("state", JOB_STATES), name=op.f("ck_jobs_state")),
        sa.CheckConstraint(
            _one_of("interruption", INTERRUPTIONS), name=op.f("ck_jobs_interruption")
        ),
        sa.CheckConstraint(
            "type ~ '^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$'", name=op.f("ck_jobs_type_format")
        ),
        sa.CheckConstraint("queue ~ '^[a-z][a-z0-9_]{0,31}$'", name=op.f("ck_jobs_queue_format")),
        sa.CheckConstraint("priority BETWEEN -100 AND 100", name=op.f("ck_jobs_priority_range")),
        sa.CheckConstraint(
            "max_attempts BETWEEN 1 AND 100", name=op.f("ck_jobs_max_attempts_range")
        ),
        sa.CheckConstraint(
            "attempts BETWEEN 0 AND max_attempts", name=op.f("ck_jobs_attempts_range")
        ),
        sa.CheckConstraint(
            "(state = 'running') = (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name=op.f("ck_jobs_lease_while_running"),
        ),
        sa.CheckConstraint(
            "interruption IS NULL OR state = 'running'",
            name=op.f("ck_jobs_interruption_while_running"),
        ),
        sa.CheckConstraint(
            f"(finished_at IS NOT NULL) = (state IN ({FINAL_STATES}))",
            name=op.f("ck_jobs_finished_when_final"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'", name=op.f("ck_jobs_payload_is_object")
        ),
        sa.CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 200",
            name=op.f("ck_jobs_idempotency_key_length"),
        ),
    )
    op.create_index(
        "ix_jobs_claim",
        "jobs",
        ["queue", sa.text("priority DESC"), "run_after", "id"],
        postgresql_where=sa.text(f"state IN ({WAITING_STATES})"),
    )
    op.create_index(
        "ix_jobs_lease_expires_at",
        "jobs",
        ["lease_expires_at"],
        postgresql_where=sa.text("state = 'running'"),
    )
    op.create_index(
        "uq_jobs_type_idempotency_key",
        "jobs",
        ["type", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text(f"idempotency_key IS NOT NULL AND state IN ({ACTIVE_STATES})"),
    )
    op.create_index(
        "ix_jobs_finished_at",
        "jobs",
        ["finished_at"],
        postgresql_where=sa.text("finished_at IS NOT NULL"),
    )
    op.create_index(op.f("ix_jobs_created_by_user_id"), "jobs", ["created_by_user_id"])

    op.create_table(
        "job_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("from_state", sa.String(length=32), nullable=True),
        sa.Column("to_state", sa.String(length=32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("worker", sa.String(length=200), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_events")),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_job_events_job_id_jobs"), ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            _one_of("from_state", JOB_STATES), name=op.f("ck_job_events_from_state")
        ),
        sa.CheckConstraint(_one_of("to_state", JOB_STATES), name=op.f("ck_job_events_to_state")),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name=op.f("ck_job_events_details_is_object")
        ),
    )
    op.create_index(op.f("ix_job_events_job_id"), "job_events", ["job_id"])


def downgrade() -> None:
    # Destroys every job and its history.
    op.drop_table("job_events")
    op.drop_table("jobs")
