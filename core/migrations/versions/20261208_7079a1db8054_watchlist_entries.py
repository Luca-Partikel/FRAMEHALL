"""Watchlists of profiles ("My list").

Creates ``watchlist_entries``: one row per profile and item, removed with
either. The downgrade drops the table and with it every watchlist.

Revision ID: 7079a1db8054
Revises: 68ed4bc18a2d
Create Date: 2026-12-08 07:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7079a1db8054"
down_revision: str | None = "68ed4bc18a2d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "watchlist_entries",
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_watchlist_entries_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            name=op.f("fk_watchlist_entries_profile_id_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("profile_id", "item_id", name=op.f("pk_watchlist_entries")),
    )
    op.create_index(
        op.f("ix_watchlist_entries_item_id"), "watchlist_entries", ["item_id"], unique=False
    )
    op.create_index(
        "ix_watchlist_entries_profile_id_added_at",
        "watchlist_entries",
        ["profile_id", "added_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("watchlist_entries")
