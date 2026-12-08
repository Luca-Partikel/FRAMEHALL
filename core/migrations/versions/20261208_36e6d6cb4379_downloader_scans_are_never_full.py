"""The downloader's role may queue only normal library scans (Security DR-6).

An import asks for a scan of the new files (``request_scan``, ``full``
false). A full scan analyses every file of a library again; only an
administrator asks for one.

Revision ID: 36e6d6cb4379
Revises: 3b7e41a3071a
Create Date: 2026-12-08 09:45:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "36e6d6cb4379"
down_revision: str | None = "3b7e41a3071a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN = "queue = 'sources'"
SCAN = "(type = 'library.scan' AND queue = 'media')"
# A payload whose "full" is no boolean fails the cast, and with it the insert.
NOT_FULL = "NOT COALESCE((payload ->> 'full')::boolean, false)"


def upgrade() -> None:
    op.execute(
        f"ALTER POLICY downloader_adds ON jobs WITH CHECK ({OWN} OR ({SCAN} AND {NOT_FULL}))"
    )


def downgrade() -> None:
    op.execute(f"ALTER POLICY downloader_adds ON jobs WITH CHECK ({OWN} OR {SCAN})")
