"""Server settings that administrators change at runtime (WP-B7).

Creates ``server_settings`` with its single row: version 1 and no setting
set, so every setting has its default (``framehall.server.settings``). The
downgrade drops the table and with it every setting an administrator made.

Revision ID: c1659ccb0a5b
Revises: a5622a78d6b9
Create Date: 2026-12-08 12:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from framehall.db.ids import uuid7

revision: str = "c1659ccb0a5b"
down_revision: str | None = "a5622a78d6b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "server_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("singleton", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "document",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint("singleton", name=op.f("ck_server_settings_singleton")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_server_settings_version_positive")),
        sa.CheckConstraint(
            "jsonb_typeof(document) = 'object'", name=op.f("ck_server_settings_document_is_object")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_server_settings")),
        sa.UniqueConstraint("singleton", name=op.f("uq_server_settings_singleton")),
    )
    server_settings = sa.table("server_settings", sa.column("id", sa.Uuid()))
    op.bulk_insert(server_settings, [{"id": uuid7()}])


def downgrade() -> None:
    op.drop_table("server_settings")
