"""Refresh token rotation history and CSRF tokens for cookie sessions (WP-B2).

Adds ``auth_rotated_refresh_tokens`` (hashes of exchanged refresh tokens, used
to detect reuse) and ``auth_sessions.csrf_token_hash``. The downgrade drops
both; existing sessions keep working without reuse detection.

Revision ID: 1bef4a907893
Revises: ae1695b47301
Create Date: 2026-12-08 01:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1bef4a907893"
down_revision: str | None = "ae1695b47301"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("auth_sessions", sa.Column("csrf_token_hash", sa.LargeBinary(), nullable=True))
    op.create_check_constraint(
        op.f("ck_auth_sessions_csrf_token_hash_length"),
        "auth_sessions",
        "octet_length(csrf_token_hash) = 32",
    )

    op.create_table(
        "auth_rotated_refresh_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_rotated_refresh_tokens")),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["auth_sessions.id"],
            name=op.f("fk_auth_rotated_refresh_tokens_session_id_auth_sessions"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_rotated_refresh_tokens_token_hash")),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32",
            name=op.f("ck_auth_rotated_refresh_tokens_token_hash_length"),
        ),
    )
    op.create_index(
        op.f("ix_auth_rotated_refresh_tokens_session_id"),
        "auth_rotated_refresh_tokens",
        ["session_id"],
    )


def downgrade() -> None:
    op.drop_table("auth_rotated_refresh_tokens")
    op.drop_constraint(
        op.f("ck_auth_sessions_csrf_token_hash_length"), "auth_sessions", type_="check"
    )
    op.drop_column("auth_sessions", "csrf_token_hash")
