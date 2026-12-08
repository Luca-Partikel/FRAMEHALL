"""A restricted database role for the downloader (Security DL-1).

Creates ``framehall_downloader`` (``NOLOGIN``, cluster-wide, only if it does
not exist) and grants it what jobs on the ``sources`` queue use: the job
tables, and reading libraries and their roots and marking a library for a
scan after an import. The Source Manager's own tables get their grants in
their own migration (``framehall.db.roles.grant_to_downloader``).
``framehall migrate`` gives the role a login when a password is configured.
The downgrade revokes the grants in this database; the role stays, since
other databases of the cluster may use it.

Revision ID: b19017ef7648
Revises: b3f1c2a9d0e4
Create Date: 2026-12-08 07:50:00.000000
"""

from collections.abc import Sequence

from framehall.db.roles import (
    grant_to_downloader,
    revoke_database_from_downloader,
    revoke_from_downloader,
)

revision: str = "b19017ef7648"
down_revision: str | None = "b3f1c2a9d0e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What a worker on the sources queue needs: claiming, leases, retries and
# retention on jobs (their events go with them through the foreign key, which
# runs as the table owner); enqueue; scans after imports.
GRANTS: dict[str, tuple[str, ...]] = {
    "jobs": ("SELECT", "INSERT", "UPDATE", "DELETE"),
    "job_events": ("SELECT", "INSERT"),
    "libraries": ("SELECT", "UPDATE"),
    "library_roots": ("SELECT",),
}


def upgrade() -> None:
    for table, privileges in GRANTS.items():
        grant_to_downloader(table, *privileges)


def downgrade() -> None:
    for table in GRANTS:
        revoke_from_downloader(table)
    revoke_database_from_downloader()
