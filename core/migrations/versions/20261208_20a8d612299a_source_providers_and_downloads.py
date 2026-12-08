"""Source Manager: provider settings and downloads (WP-S5 job integration).

Creates ``source_providers`` (the provider registry's state),
``source_downloads`` (downloads and their states; one ``sources.download``
job runs one attempt) and ``source_import_roots`` (the folder Core sees at
each import root, security note IR-10). Enumerations are text columns with
check constraints (docs/DATABASE.md). The downloader's role gets what its
jobs use (Security DL-1): reading provider settings and import root
records, reading and updating downloads; Core creates the downloads. The
downgrade drops the tables, and with them their grants and the download
history; files already downloaded stay where they are.

Revision ID: 20a8d612299a
Revises: b19017ef7648
Create Date: 2026-12-08 07:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from framehall.db.roles import grant_to_downloader

revision: str = "20a8d612299a"
down_revision: str | None = "b19017ef7648"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What workers on the sources queue use (docs/DATABASE.md, Database roles).
GRANTS: dict[str, tuple[str, ...]] = {
    "source_providers": ("SELECT",),
    "source_downloads": ("SELECT", "UPDATE"),
    "source_import_roots": ("SELECT",),
}


def upgrade() -> None:
    op.create_table(
        "source_providers",
        sa.Column("provider_id", sa.String(length=40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "config", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "provider_id ~ '^[a-z][a-z0-9-]{1,39}$'",
            name=op.f("ck_source_providers_provider_id_format"),
        ),
        sa.PrimaryKeyConstraint("provider_id", name=op.f("pk_source_providers")),
    )
    op.create_table(
        "source_downloads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.String(length=40), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("destination_root", sa.Text(), nullable=False),
        sa.Column("target_key", sa.String(length=64), nullable=False),
        sa.Column("library_id", sa.Uuid(), nullable=True),
        sa.Column("target_stem", sa.Text(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=True),
        sa.Column(
            "options", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "rights_basis",
            sa.Enum(
                "rights_holder",
                "written_permission",
                name="rights_basis",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("rights_recorded_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("rights_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rights_recorded_by_name", sa.String(length=32), nullable=True),
        sa.Column("priority", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "queued",
                "running",
                "paused",
                "retry_scheduled",
                "succeeded",
                "failed",
                "cancelled",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("expected_bytes", sa.BigInteger(), nullable=True),
        sa.Column("bytes_done", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("bytes_total", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.String(length=64), nullable=True),
        sa.Column("failure_retryable", sa.Boolean(), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "char_length(target_stem) BETWEEN 1 AND 4096 AND left(target_stem, 1) <> '/'",
            name=op.f("ck_source_downloads_target_stem_relative"),
        ),
        sa.CheckConstraint(
            "left(destination_root, 1) = '/' AND char_length(destination_root) <= 4096",
            name=op.f("ck_source_downloads_destination_root_absolute"),
        ),
        sa.CheckConstraint(
            "relative_path IS NULL OR (char_length(relative_path) <= 4096"
            " AND left(relative_path, 1) <> '/')",
            name=op.f("ck_source_downloads_relative_path_relative"),
        ),
        sa.CheckConstraint(
            "state <> 'retry_scheduled' OR next_attempt_at IS NOT NULL",
            name=op.f("ck_source_downloads_retry_time"),
        ),
        sa.CheckConstraint(
            "state <> 'running' OR (started_at IS NOT NULL AND deadline_at IS NOT NULL)",
            name=op.f("ck_source_downloads_running_started"),
        ),
        sa.CheckConstraint(
            "target_key ~ '^[0-9a-f]{64}$'", name=op.f("ck_source_downloads_target_key_format")
        ),
        sa.CheckConstraint(
            "(failure_code IS NULL) = (failure_retryable IS NULL)",
            name=op.f("ck_source_downloads_failure_complete"),
        ),
        sa.CheckConstraint(
            "(rights_basis IS NULL) = (rights_recorded_at IS NULL)",
            name=op.f("ck_source_downloads_rights_recorded"),
        ),
        sa.CheckConstraint(
            "attempts >= 0 AND failures >= 0 AND failures <= attempts",
            name=op.f("ck_source_downloads_counters"),
        ),
        sa.CheckConstraint(
            "bytes_done >= 0 AND (bytes_total IS NULL OR bytes_total >= 0)"
            " AND (expected_bytes IS NULL OR expected_bytes >= 0)",
            name=op.f("ck_source_downloads_sizes"),
        ),
        sa.CheckConstraint(
            "char_length(external_id) BETWEEN 1 AND 2048",
            name=op.f("ck_source_downloads_external_id_length"),
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 500", name=op.f("ck_source_downloads_title_length")
        ),
        sa.CheckConstraint(
            "priority BETWEEN 0 AND 2", name=op.f("ck_source_downloads_priority_range")
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_source_downloads_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_source_downloads_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
            name=op.f("fk_source_downloads_library_id_libraries"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["rights_recorded_by_user_id"],
            ["users.id"],
            name=op.f("fk_source_downloads_rights_recorded_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_downloads")),
    )
    op.create_index(
        op.f("ix_source_downloads_created_by_user_id"),
        "source_downloads",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_downloads_job_id"), "source_downloads", ["job_id"], unique=False
    )
    op.create_index(
        op.f("ix_source_downloads_library_id"), "source_downloads", ["library_id"], unique=False
    )
    op.create_index(
        op.f("ix_source_downloads_rights_recorded_by_user_id"),
        "source_downloads",
        ["rights_recorded_by_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_source_downloads_state_priority",
        "source_downloads",
        ["state", "priority", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_source_downloads_active_target",
        "source_downloads",
        ["target_key"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running', 'paused', 'retry_scheduled')"),
    )
    op.create_table(
        "source_import_roots",
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("device", sa.Numeric(precision=20, scale=0), nullable=False),
        sa.Column("inode", sa.Numeric(precision=20, scale=0), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "left(path, 1) = '/' AND char_length(path) <= 4096",
            name=op.f("ck_source_import_roots_path_absolute"),
        ),
        sa.CheckConstraint(
            "device >= 0 AND inode >= 0", name=op.f("ck_source_import_roots_identity")
        ),
        sa.PrimaryKeyConstraint("path", name=op.f("pk_source_import_roots")),
    )
    for table, privileges in GRANTS.items():
        grant_to_downloader(table, *privileges)


def downgrade() -> None:
    op.drop_table("source_import_roots")
    op.drop_index(
        "uq_source_downloads_active_target",
        table_name="source_downloads",
        postgresql_where=sa.text("state IN ('queued', 'running', 'paused', 'retry_scheduled')"),
    )
    op.drop_index("ix_source_downloads_state_priority", table_name="source_downloads")
    op.drop_index(
        op.f("ix_source_downloads_rights_recorded_by_user_id"), table_name="source_downloads"
    )
    op.drop_index(op.f("ix_source_downloads_library_id"), table_name="source_downloads")
    op.drop_index(op.f("ix_source_downloads_job_id"), table_name="source_downloads")
    op.drop_index(op.f("ix_source_downloads_created_by_user_id"), table_name="source_downloads")
    op.drop_table("source_downloads")
    op.drop_table("source_providers")
