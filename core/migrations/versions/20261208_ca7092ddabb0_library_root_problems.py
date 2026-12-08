"""Library roots remember what the last scan found wrong with them.

A root that a scan finds empty while the library still has files of it was
treated as an unmounted share: its entries stayed, and nobody could tell or
empty the library. Each scan now writes ``library_roots.problem`` (``empty``
or ``unavailable``, null when the root was fine), shown to administrators.
``library_roots.remove_if_empty_job_id`` marks a root whose entries an
administrator confirmed to remove, with the scan job the request returned.
Every scan of the root clears the mark; only that job acts on it, and removes
the entries only if the root is reachable and empty then. A mark left by a
scan that failed or ended early never removes anything later.

The worker's role (``media`` queue, which runs scans) may update these two
columns and no other column of ``library_roots``. The downgrade drops them.

Revision ID: ca7092ddabb0
Revises: 97ad2b3f56b8
Create Date: 2026-12-08 23:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from framehall.db import roles

revision: str = "ca7092ddabb0"
down_revision: str | None = "97ad2b3f56b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WORKER = "framehall_worker"
COLUMNS = ("problem", "remove_if_empty_job_id")


def upgrade() -> None:
    op.add_column("library_roots", sa.Column("problem", sa.String(length=32), nullable=True))
    op.add_column("library_roots", sa.Column("remove_if_empty_job_id", sa.Uuid(), nullable=True))
    op.create_check_constraint(
        op.f("ck_library_roots_problem"),
        "library_roots",
        "problem IN ('empty', 'unavailable')",
    )
    roles.grant_columns_to(WORKER, "library_roots", "UPDATE", *COLUMNS)


def downgrade() -> None:
    roles.revoke_columns_from(WORKER, "library_roots", "UPDATE", *COLUMNS)
    op.drop_constraint(op.f("ck_library_roots_problem"), "library_roots", type_="check")
    op.drop_column("library_roots", "remove_if_empty_job_id")
    op.drop_column("library_roots", "problem")
