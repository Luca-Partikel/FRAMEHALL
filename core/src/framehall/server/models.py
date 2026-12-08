"""Server identity, runtime settings and the audit log."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, String, text, true
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, CreatedAt, IPAddress, Timestamps, UUIDPrimaryKey

# Dot-separated lowercase segments, at least two: ``user.created``, ``auth.login.failed``.
AUDIT_ACTION_PATTERN = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"
AUDIT_TARGET_TYPE_PATTERN = r"^[a-z][a-z0-9_]*$"


class ServerInstance(UUIDPrimaryKey, CreatedAt, Base):
    """The identity of this FRAMEHALL server: exactly one row.

    The row is created by the first migration, so every migrated database has
    a server id. Clients use it to recognise a server across address changes.
    """

    __tablename__ = "server_instance"
    __table_args__ = (CheckConstraint("singleton", name="singleton"),)

    # Always true; the unique constraint on it allows only one row.
    singleton: Mapped[bool] = mapped_column(default=True, server_default=true(), unique=True)


class ServerSettingsRecord(UUIDPrimaryKey, Timestamps, Base):
    """The settings administrators change at runtime: exactly one row (WP-B7).

    ``document`` holds only the values an administrator set; every other
    setting has its default (``framehall.server.settings``). ``version`` grows
    by one with every change, so two administrators cannot overwrite each
    other's change unseen. ``updated_by`` has no foreign key, like the audit
    log: the account may be deleted later.
    """

    __tablename__ = "server_settings"
    __table_args__ = (
        CheckConstraint("singleton", name="singleton"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("jsonb_typeof(document) = 'object'", name="document_is_object"),
    )

    singleton: Mapped[bool] = mapped_column(default=True, server_default=true(), unique=True)
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    document: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    updated_by: Mapped[uuid.UUID | None]


class AuditEvent(UUIDPrimaryKey, CreatedAt, Base):
    """An append-only record of a security-relevant action.

    ``actor_user_id`` and ``target_id`` deliberately have no foreign keys: the
    record must stay unchanged when the user or object it names is deleted.
    ``details`` never contains secrets; ``framehall.server.audit`` masks
    sensitive keys before writing.
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(f"action ~ '{AUDIT_ACTION_PATTERN}'", name="action_format"),
        CheckConstraint(f"target_type ~ '{AUDIT_TARGET_TYPE_PATTERN}'", name="target_type_format"),
        CheckConstraint("target_id IS NULL OR target_type IS NOT NULL", name="target_id_has_type"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
    )

    action: Mapped[str] = mapped_column(String(100))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    target_type: Mapped[str | None] = mapped_column(String(50))
    target_id: Mapped[uuid.UUID | None]
    ip_address: Mapped[IPAddress | None] = mapped_column(INET)
    request_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
