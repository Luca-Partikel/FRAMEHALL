"""Persistent PIN lock of profiles (WP-B4, AUTH_REQUIREMENTS RL-4).

Adds ``profiles.pin_locked_at``, set after 10 wrong PINs within 24 hours and
cleared when the account password is entered again. Existing PINs (none are
set before WP-B4) stay as they are. CHILD accounts get child profiles: their
existing profiles become child profiles, rated 0 where no limit was set.
The downgrade drops the column; the child flags stay.

Revision ID: 249a384ddf87
Revises: cdc9598b6147
Create Date: 2026-12-08 03:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "249a384ddf87"
down_revision: str | None = "cdc9598b6147"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("profiles", sa.Column("pin_locked_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE profiles SET is_child = true, max_age_rating = COALESCE(max_age_rating, 0) "
        "WHERE user_id IN (SELECT id FROM users WHERE role = 'child') AND NOT is_child"
    )


def downgrade() -> None:
    op.drop_column("profiles", "pin_locked_at")
