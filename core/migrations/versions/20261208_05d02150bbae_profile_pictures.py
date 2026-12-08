"""Profile pictures: a stored file and a version for its URL.

Revision ID: 05d02150bbae
Revises: 36e6d6cb4379
Create Date: 2026-12-08 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "05d02150bbae"
down_revision: str | None = "36e6d6cb4379"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("profiles", sa.Column("avatar_file", sa.String(length=64), nullable=True))
    op.add_column(
        "profiles",
        sa.Column("avatar_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_unique_constraint(op.f("uq_profiles_avatar_file"), "profiles", ["avatar_file"])
    op.create_check_constraint(
        op.f("ck_profiles_avatar_file_format"), "profiles", "avatar_file ~ '^[0-9a-f]{32}\\.jpg$'"
    )
    op.create_check_constraint(
        op.f("ck_profiles_avatar_version_not_negative"), "profiles", "avatar_version >= 0"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_profiles_avatar_version_not_negative"), "profiles", type_="check")
    op.drop_constraint(op.f("ck_profiles_avatar_file_format"), "profiles", type_="check")
    op.drop_constraint(op.f("uq_profiles_avatar_file"), "profiles", type_="unique")
    op.drop_column("profiles", "avatar_version")
    op.drop_column("profiles", "avatar_file")
