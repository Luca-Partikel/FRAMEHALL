"""Source Manager: tasks users started (WP-S9, security note S9-1).

Creates ``source_tasks``: lookups (resolve a URL, search, self-test) and
index refreshes that run as jobs in the downloader. Core alone writes it;
who started a task and when come from here, never from the job, which the
downloader's role may change. The downloader's role gets no grant on it.

Revision ID: 4c1f7e2a9b35
Revises: e6f674e4b4e9
Create Date: 2026-12-08 10:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4c1f7e2a9b35"
down_revision: str | None = "e6f674e4b4e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "url",
                "search",
                "test",
                "refresh",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("provider_id", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "provider_id ~ '^[a-z][a-z0-9-]{1,39}$'",
            name=op.f("ck_source_tasks_provider_id_format"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_source_tasks_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_source_tasks_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_tasks")),
    )
    op.create_index("ix_source_tasks_created_at", "source_tasks", ["created_at"])
    op.create_index(op.f("ix_source_tasks_job_id"), "source_tasks", ["job_id"])
    op.create_index("ix_source_tasks_user_id_created_at", "source_tasks", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_table("source_tasks")
