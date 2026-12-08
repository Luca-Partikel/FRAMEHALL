"""The downloader's role writes only the job types of the sources queue (Security PJ-1).

Its policies allowed any job type on the ``sources`` queue. A row with the
type of a periodic job of another queue and the key ``periodic`` would hold
that type's idempotency key without ever being claimed, and stop its cycle.
Now it may add, change and delete only the types that run on ``sources``
(and normal library scans, as before). A new job type on that queue needs a
migration that adds it here (``tests/library/test_downloader_role.py``
checks every registered type).

Revision ID: f70518fad691
Revises: 4c1f7e2a9b35
Create Date: 2026-12-08 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f70518fad691"
down_revision: str | None = "4c1f7e2a9b35"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Every job type declared on the sources queue: downloads (framehall.sources
# .downloads.jobtypes) and the source manager's lookups (framehall.sources
# .tasktypes).
SOURCES_TYPES = (
    "sources.cleanup",
    "sources.download",
    "sources.lookup",
    "sources.refresh",
    "sources.tick",
)
OLD_OWN = "queue = 'sources'"
OWN = "(queue = 'sources' AND type IN ({}))".format(
    ", ".join(f"'{name}'" for name in SOURCES_TYPES)
)
SCAN = "(type = 'library.scan' AND queue = 'media')"
NOT_FULL = "NOT COALESCE((payload ->> 'full')::boolean, false)"


def _policies(own: str) -> tuple[tuple[str, str], ...]:
    return (
        ("downloader_reads", f"USING ({own} OR {SCAN})"),
        ("downloader_adds", f"WITH CHECK ({own} OR ({SCAN} AND {NOT_FULL}))"),
        ("downloader_changes", f"USING ({own}) WITH CHECK ({own})"),
        ("downloader_deletes", f"USING ({own})"),
    )


def upgrade() -> None:
    for name, condition in _policies(OWN):
        op.execute(f"ALTER POLICY {name} ON jobs {condition}")


def downgrade() -> None:
    for name, condition in _policies(OLD_OWN):
        op.execute(f"ALTER POLICY {name} ON jobs {condition}")
