"""The metadata role may set ``people.updated_at``.

``people`` keeps ``updated_at`` (``framehall.db.base.Timestamps``), which the
ORM sets on every change of a row. Migration 5e1d7c0b9a42 let
``framehall_metadata`` update a person's name and photo but not that column,
so a metadata job failed with "permission denied for table people" as soon as
it changed a person stored by an earlier job: a recurring actor with a new
photo or another spelling of the name. The job stopped there, and the items
after it in the library got no metadata.

``GRANT`` of a privilege the role already has changes nothing, so this runs
as well where an administrator granted the column by hand.

Revision ID: 97ad2b3f56b8
Revises: 5e1d7c0b9a42
Create Date: 2026-12-08 23:00:00.000000
"""

from collections.abc import Sequence

from framehall.db import roles

revision: str = "97ad2b3f56b8"
down_revision: str | None = "5e1d7c0b9a42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

METADATA = "framehall_metadata"


def upgrade() -> None:
    roles.grant_columns_to(METADATA, "people", "UPDATE", "updated_at")


def downgrade() -> None:
    roles.revoke_columns_from(METADATA, "people", "UPDATE", "updated_at")
