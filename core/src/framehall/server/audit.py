"""Writing audit events.

Modules record security-relevant actions with ``record_audit_event`` in the
same transaction as the change they describe, so an action and its audit
record are committed or rolled back together. The audit log API (WP-B7) reads
them.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from framehall.db.base import IPAddress
from framehall.db.ids import uuid7
from framehall.logging import redact_value
from framehall.server.models import AUDIT_ACTION_PATTERN, AUDIT_TARGET_TYPE_PATTERN, AuditEvent

_ACTION = re.compile(AUDIT_ACTION_PATTERN)
_TARGET_TYPE = re.compile(AUDIT_TARGET_TYPE_PATTERN)


def _json_default(value: object) -> str:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    msg = f"audit details contain a value that is not JSON serialisable: {type(value).__name__}"
    raise TypeError(msg)


def audit_details(details: Mapping[str, Any] | None) -> dict[str, Any]:
    """JSON-ready copy of ``details`` with sensitive keys masked.

    UUIDs and datetimes become strings; any other non-JSON value is an error,
    so a mistake surfaces in tests instead of producing an unreadable record.
    """
    if not details:
        return {}
    masked = redact_value(dict(details))
    result: dict[str, Any] = json.loads(json.dumps(masked, default=_json_default))
    return result


def record_audit_event(
    session: AsyncSession,
    action: str,
    *,
    actor_user_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    ip_address: IPAddress | None = None,
    request_id: str | None = None,
    details: Mapping[str, Any] | None = None,
) -> AuditEvent:
    """Add an audit event to ``session``; it is written when the session commits.

    ``action`` is a dot-separated name such as ``user.created`` or
    ``auth.login.failed``. Raises ``ValueError`` for malformed names.
    """
    if not _ACTION.fullmatch(action) or len(action) > 100:
        msg = f"invalid audit action: {action!r}"
        raise ValueError(msg)
    if target_type is not None and (
        not _TARGET_TYPE.fullmatch(target_type) or len(target_type) > 50
    ):
        msg = f"invalid audit target type: {target_type!r}"
        raise ValueError(msg)
    if target_id is not None and target_type is None:
        msg = "an audit target id needs a target type"
        raise ValueError(msg)
    event = AuditEvent(
        id=uuid7(),
        action=action,
        actor_user_id=actor_user_id,
        target_type=target_type,
        target_id=target_id,
        ip_address=ip_address,
        request_id=request_id,
        details=audit_details(details),
    )
    session.add(event)
    return event
