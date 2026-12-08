"""``/api/v1/audit``: the audit log for SUPERADMINs (WP-B7, AUTH_REQUIREMENTS AU-1).

The log holds every account's sign-ins with their addresses, so only
SUPERADMINs read it (``audit.read``). Events are written in the same
transaction as the change they describe (``framehall.server.audit``) and are
never changed or deleted through the API. ``details`` was masked when it
was written: no passwords, PINs or tokens.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import ProblemDetails
from framehall.api.pagination import (
    DEFAULT_LIMIT,
    CursorParam,
    LimitParam,
    Page,
    decode_cursor,
    encode_cursor,
)
from framehall.auth.permissions import AuditReader
from framehall.db.session import get_session
from framehall.server.models import AUDIT_TARGET_TYPE_PATTERN, AuditEvent
from framehall.users.models import User

router = APIRouter(prefix="/audit", tags=["audit"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
# An action (``user.created``) or a group of them (``auth.*``).
ACTION_FILTER_PATTERN = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*(\.\*)?$"


class AuditEventOut(BaseModel):
    id: uuid.UUID
    action: str
    created_at: datetime
    actor_user_id: uuid.UUID | None
    actor_username: str | None = Field(
        description="The actor's username now; `null` without an actor or once the account "
        "is deleted."
    )
    target_type: str | None
    target_id: uuid.UUID | None
    ip_address: str | None
    request_id: str | None
    details: dict[str, Any]


@router.get(
    "",
    summary="The audit log",
    description="Newest first. Filters: `action` (exact, or a group such as `auth.*`), "
    "`actor_user_id`, `target_type` with `target_id`, `since` and `until` (RFC 3339 with a "
    "time zone; `since` inclusive, `until` exclusive). SUPERADMIN only.",
    responses={
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in (400, 401, 403, 422)
    },
)
async def list_audit_events(
    principal: AuditReader,
    db: DbSession,
    action: Annotated[str | None, Query(max_length=100, pattern=ACTION_FILTER_PATTERN)] = None,
    actor_user_id: uuid.UUID | None = None,
    target_type: Annotated[
        str | None, Query(max_length=50, pattern=AUDIT_TARGET_TYPE_PATTERN)
    ] = None,
    target_id: uuid.UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[AuditEventOut]:
    query = (
        select(AuditEvent, User.username)
        .outerjoin(User, User.id == AuditEvent.actor_user_id)
        .order_by(AuditEvent.id.desc())
        .limit(limit + 1)
    )
    if action is not None:
        if action.endswith(".*"):
            query = query.where(AuditEvent.action.startswith(action[:-1], autoescape=True))
        else:
            query = query.where(AuditEvent.action == action)
    if actor_user_id is not None:
        query = query.where(AuditEvent.actor_user_id == actor_user_id)
    if target_type is not None:
        query = query.where(AuditEvent.target_type == target_type)
    if target_id is not None:
        query = query.where(AuditEvent.target_id == target_id)
    if since is not None:
        query = query.where(AuditEvent.created_at >= since)
    if until is not None:
        query = query.where(AuditEvent.created_at < until)
    after = decode_cursor(cursor)
    if after is not None:
        query = query.where(AuditEvent.id < after)
    rows = (await db.execute(query)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return Page[AuditEventOut](
        items=[
            AuditEventOut(
                id=event.id,
                action=event.action,
                created_at=event.created_at,
                actor_user_id=event.actor_user_id,
                actor_username=username,
                target_type=event.target_type,
                target_id=event.target_id,
                ip_address=str(event.ip_address) if event.ip_address is not None else None,
                request_id=event.request_id,
                details=event.details,
            )
            for event, username in rows
        ],
        next_cursor=encode_cursor(rows[-1][0].id) if more and rows else None,
    )
