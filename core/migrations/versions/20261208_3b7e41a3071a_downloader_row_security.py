"""Row-level security on the job tables and column grants on libraries for
the downloader's database role (Security DR-1, DR-2).

The downloader's role may read, change and delete only jobs on the
``sources`` queue, and add those or a library scan (what an import asks
for). It reads scan jobs too, because queueing one returns the job and finds
a waiting one. Job events follow their job. On ``libraries`` it may change
only the scan bookkeeping, no names, kinds or roots. Core and the other
workers connect as the tables' owner, which row-level security does not
restrict.

Revision ID: 3b7e41a3071a
Revises: 138ee0200c0d
Create Date: 2026-12-08 09:10:00.000000
"""

from collections.abc import Sequence

from alembic import op

from framehall.db.roles import (
    grant_columns_to_downloader,
    grant_to_downloader,
    revoke_from_downloader,
)

revision: str = "3b7e41a3071a"
down_revision: str | None = "138ee0200c0d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "framehall_downloader"
# What request_scan writes (updated_at: the ORM sets it on every change).
LIBRARY_COLUMNS = ("scan_state", "scan_job_id", "scan_again", "updated_at")
OWN = "queue = 'sources'"
# Scans run on the media queue (framehall.library.jobs.SCAN).
SCAN = "(type = 'library.scan' AND queue = 'media')"
OF_A_VISIBLE_JOB = "EXISTS (SELECT FROM jobs WHERE jobs.id = job_events.job_id)"
POLICIES = (
    ("jobs", "downloader_reads", "SELECT", f"USING ({OWN} OR {SCAN})"),
    ("jobs", "downloader_adds", "INSERT", f"WITH CHECK ({OWN} OR {SCAN})"),
    ("jobs", "downloader_changes", "UPDATE", f"USING ({OWN}) WITH CHECK ({OWN})"),
    ("jobs", "downloader_deletes", "DELETE", f"USING ({OWN})"),
    ("job_events", "downloader_reads", "SELECT", f"USING ({OF_A_VISIBLE_JOB})"),
    ("job_events", "downloader_adds", "INSERT", f"WITH CHECK ({OF_A_VISIBLE_JOB})"),
)


def upgrade() -> None:
    revoke_from_downloader("libraries")
    grant_to_downloader("libraries", "SELECT")
    grant_columns_to_downloader("libraries", "UPDATE", *LIBRARY_COLUMNS)
    for table in ("jobs", "job_events"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, name, command, condition in POLICIES:
        op.execute(f"CREATE POLICY {name} ON {table} FOR {command} TO {ROLE} {condition}")


def downgrade() -> None:
    for table, name, _, _ in reversed(POLICIES):
        op.execute(f"DROP POLICY IF EXISTS {name} ON {table}")
    for table in ("job_events", "jobs"):
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    revoke_from_downloader("libraries")
    grant_to_downloader("libraries", "SELECT", "UPDATE")
