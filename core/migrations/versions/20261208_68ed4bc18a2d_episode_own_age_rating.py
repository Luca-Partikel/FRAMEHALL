"""Episodes keep the age rating of their own ``.nfo`` when it is higher.

Adds ``media_items.own_age_rating``: the rating an episode's own ``.nfo``
gave it. Scans and rating edits then store the higher of the show's rating
and that one as the episode's ``age_rating``. Existing rows get no value;
the next scan that reads an episode's ``.nfo`` fills it in. The downgrade
drops the column; episodes keep the rating they have until the next scan.

Revision ID: 68ed4bc18a2d
Revises: 9489c6ca2b51
Create Date: 2026-12-08 07:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "68ed4bc18a2d"
down_revision: str | None = "9489c6ca2b51"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("media_items", sa.Column("own_age_rating", sa.SmallInteger(), nullable=True))
    op.create_check_constraint(
        op.f("ck_media_items_own_age_rating_range"),
        "media_items",
        "own_age_rating BETWEEN 0 AND 21",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_media_items_own_age_rating_range"), "media_items", type_="check")
    op.drop_column("media_items", "own_age_rating")
