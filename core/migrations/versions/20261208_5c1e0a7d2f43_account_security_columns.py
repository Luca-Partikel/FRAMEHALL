"""Temporary passwords, re-authentication and absolute session lifetime (WP-B3).

- ``users.password_change_required``: set when someone other than the owner
  chose the password; the owner must change it before doing anything else.
- ``auth_sessions.password_verified_at``: last time the password was entered
  in the session; sensitive operations need it to be recent.
- ``auth_sessions.expires_at``: absolute end of the session. Existing
  sessions get 90 days (browser) or 365 days (apps) from their creation, the
  defaults of ``FRAMEHALL_SESSION_MAX_AGE_*``, and their token expiries are
  capped to it.

Revision ID: 5c1e0a7d2f43
Revises: 1bef4a907893
Create Date: 2026-12-08 02:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c1e0a7d2f43"
down_revision: str | None = "1bef4a907893"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "password_change_required", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(
        "auth_sessions",
        sa.Column("password_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("auth_sessions", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.execute(
        """
        UPDATE auth_sessions
        SET expires_at = created_at
            + CASE WHEN platform = 'web' THEN interval '90 days' ELSE interval '365 days' END
        """
    )
    op.execute(
        """
        UPDATE auth_sessions
        SET access_expires_at = least(access_expires_at, expires_at),
            refresh_expires_at = least(refresh_expires_at, expires_at)
        """
    )
    op.alter_column("auth_sessions", "expires_at", nullable=False)
    op.create_check_constraint(
        op.f("ck_auth_sessions_tokens_within_lifetime"),
        "auth_sessions",
        "access_expires_at <= expires_at AND refresh_expires_at <= expires_at",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_auth_sessions_tokens_within_lifetime"), "auth_sessions", type_="check"
    )
    op.drop_column("auth_sessions", "expires_at")
    op.drop_column("auth_sessions", "password_verified_at")
    op.drop_column("users", "password_change_required")
