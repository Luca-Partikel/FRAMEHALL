"""Offline downloads of the apps.

Creates ``offline_downloads``: one row per download a profile keeps on a
device (item, version, quality, state). Removed with the account, the
profile, the item or the version. No grant for the downloader's role. The
downgrade drops the table and with it every download record (the files on
devices stay, but the server no longer serves them).

Revision ID: eab9acf876fe
Revises: f70518fad691
Create Date: 2026-12-08 11:34:06.842275
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "eab9acf876fe"
down_revision: str | None = "f70518fad691"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "offline_downloads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "quality",
            sa.Enum(
                "original",
                "high",
                "medium",
                "low",
                "compatible",
                name="quality",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "preparing",
                "ready",
                "failed",
                "expired",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("progress", sa.Double(), nullable=True),
        sa.Column("device_name", sa.String(length=100), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "device_name IS NULL OR char_length(device_name) BETWEEN 1 AND 100",
            name=op.f("ck_offline_downloads_device_name_length"),
        ),
        sa.CheckConstraint(
            "progress IS NULL OR (progress >= 0 AND progress <= 1)",
            name=op.f("ck_offline_downloads_progress_fraction"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["users.id"],
            name=op.f("fk_offline_downloads_account_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_offline_downloads_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            name=op.f("fk_offline_downloads_profile_id_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["media_versions.id"],
            name=op.f("fk_offline_downloads_version_id_media_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_offline_downloads")),
    )
    op.create_index(
        "ix_offline_downloads_account_id_profile_id_id",
        "offline_downloads",
        ["account_id", "profile_id", "id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_offline_downloads_item_id"), "offline_downloads", ["item_id"], unique=False
    )
    op.create_index(
        op.f("ix_offline_downloads_profile_id"), "offline_downloads", ["profile_id"], unique=False
    )
    op.create_index(
        op.f("ix_offline_downloads_version_id"), "offline_downloads", ["version_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_offline_downloads_version_id"), table_name="offline_downloads")
    op.drop_index(op.f("ix_offline_downloads_profile_id"), table_name="offline_downloads")
    op.drop_index(op.f("ix_offline_downloads_item_id"), table_name="offline_downloads")
    op.drop_index("ix_offline_downloads_account_id_profile_id_id", table_name="offline_downloads")
    op.drop_table("offline_downloads")
