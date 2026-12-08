"""Source Manager: downloads joined with their other language version.

Adds ``source_downloads.joined_with_id``: the MediathekView download of the
other language version of the same broadcast, joined with this one into one
file (docs/sources/LANGUAGE_VERSIONS.md). The downloader already has
``UPDATE`` on the whole table (``20a8d612299a``), so no grant changes.

Revision ID: 7c4e2a91b0d5
Revises: ca7092ddabb0
Create Date: 2026-12-09 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c4e2a91b0d5"
down_revision: str | None = "ca7092ddabb0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("source_downloads", sa.Column("joined_with_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_source_downloads_joined_with_id"),
        "source_downloads",
        ["joined_with_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_source_downloads_joined_with_id_source_downloads"),
        "source_downloads",
        "source_downloads",
        ["joined_with_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_source_downloads_joined_with_id_source_downloads"),
        "source_downloads",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_source_downloads_joined_with_id"), table_name="source_downloads")
    op.drop_column("source_downloads", "joined_with_id")
