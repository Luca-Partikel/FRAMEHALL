"""Offline downloads in transcoded qualities.

Adds the copy of a download to ``offline_downloads``: the copy's key (set
for every quality but ``original``, which the checks enforce), what the
device plays, the copy's size and ETag once made, the picture subtitles it
leaves out and the failure code. Existing rows are all ``original``. The
downgrade deletes downloads of transcoded qualities, which the earlier
schema cannot serve, then drops the columns.

Revision ID: 0931165289b8
Revises: c1659ccb0a5b
Create Date: 2026-12-08 14:58:57.510739
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0931165289b8"
down_revision: str | None = "c1659ccb0a5b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "offline_downloads"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("copy_key", sa.String(length=32), nullable=True))
    op.add_column(
        TABLE,
        sa.Column("copy_capabilities", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(TABLE, sa.Column("copy_size_bytes", sa.BigInteger(), nullable=True))
    op.add_column(TABLE, sa.Column("copy_etag", sa.String(length=64), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "omitted_subtitles",
            postgresql.ARRAY(sa.Integer()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column(TABLE, sa.Column("error_code", sa.String(length=64), nullable=True))
    op.create_check_constraint(
        op.f("ck_offline_downloads_copy_key_for_copies"),
        TABLE,
        "(quality = 'original') = (copy_key IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_offline_downloads_copy_key_format"),
        TABLE,
        "copy_key IS NULL OR copy_key ~ '^[0-9a-f]{32}$'",
    )
    op.create_check_constraint(
        op.f("ck_offline_downloads_copy_size_bytes_not_negative"),
        TABLE,
        "copy_size_bytes IS NULL OR copy_size_bytes >= 0",
    )
    op.create_check_constraint(
        op.f("ck_offline_downloads_error_code_format"),
        TABLE,
        "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_]{0,63}$'",
    )
    op.create_index(
        "ix_offline_downloads_copy_key",
        TABLE,
        ["copy_key"],
        unique=False,
        postgresql_where=sa.text("copy_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM offline_downloads WHERE quality <> 'original'"))
    op.drop_index(
        "ix_offline_downloads_copy_key",
        table_name=TABLE,
        postgresql_where=sa.text("copy_key IS NOT NULL"),
    )
    for name in (
        "error_code_format",
        "copy_size_bytes_not_negative",
        "copy_key_format",
        "copy_key_for_copies",
    ):
        op.drop_constraint(op.f(f"ck_offline_downloads_{name}"), TABLE, type_="check")
    for column in (
        "error_code",
        "omitted_subtitles",
        "copy_etag",
        "copy_size_bytes",
        "copy_capabilities",
        "copy_key",
    ):
        op.drop_column(TABLE, column)
