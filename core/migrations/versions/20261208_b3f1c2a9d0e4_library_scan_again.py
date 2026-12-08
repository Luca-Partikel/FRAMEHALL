"""Libraries remember a scan asked for while one was running.

Adds ``libraries.scan_again``: set when a scan is requested while the
library's scan job runs (for example after an import); the running scan
then walks the library once more. The downgrade drops the column.

Revision ID: b3f1c2a9d0e4
Revises: 7079a1db8054
Create Date: 2026-12-08 07:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3f1c2a9d0e4"
down_revision: str | None = "7079a1db8054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "libraries",
        sa.Column("scan_again", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("libraries", "scan_again")
