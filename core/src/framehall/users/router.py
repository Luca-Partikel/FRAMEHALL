"""User administration endpoints (``/api/v1/users``), WP-B3.

Reading accounts needs ``users.read``, changing them ``users.manage``, and
other users' sessions ``sessions.manage``; on top of that, the caller's role
must be allowed to manage the target account (see ``users.service``).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import anyio.to_thread
from fastapi import APIRouter, Depends, Query, Request, status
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
from framehall.auth import service as auth_service
from framehall.auth.dependencies import client_ip, get_settings, request_id
from framehall.auth.models import SessionRevocationReason
from framehall.auth.permissions import SessionsManager, UsersManager, UsersReader
from framehall.auth.schemas import SessionInfo
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.library.artwork import remove_artwork
from framehall.server import settings as server_settings
from framehall.users import service
from framehall.users.models import UserRole
from framehall.users.schemas import UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


def _origin(request: Request) -> auth_service.RequestOrigin:
    return auth_service.RequestOrigin(ip_address=client_ip(request), request_id=request_id(request))


@router.get("", summary="List accounts", responses=_problems(400, 401, 403, 422))
async def list_users(
    principal: UsersReader,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
    role: Annotated[UserRole | None, Query(description="Only accounts with this role.")] = None,
) -> Page[UserOut]:
    rows = await service.list_users(db, limit=limit, after=decode_cursor(cursor), role=role)
    page, more = rows[:limit], len(rows) > limit
    return Page[UserOut](
        items=[UserOut.of(user) for user in page],
        next_cursor=encode_cursor(page[-1].id) if more else None,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create an account with its first profile",
    responses=_problems(401, 403, 409, 422),
)
async def create_user(
    body: UserCreate,
    principal: UsersManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> UserOut:
    user = await service.create_user(
        db,
        principal,
        username=body.username,
        password=body.password,
        role=body.role,
        display_name=body.display_name,
        origin=_origin(request),
        server_name=await server_settings.server_name(db, settings),
    )
    return UserOut.of(user)


@router.get("/{user_id}", summary="One account", responses=_problems(401, 403, 404, 422))
async def get_user(user_id: uuid.UUID, principal: UsersReader, db: DbSession) -> UserOut:
    return UserOut.of(await service.get_user(db, user_id))


@router.patch(
    "/{user_id}",
    summary="Change role, disable or enable, or reset the password",
    description=(
        "Disabling or resetting the password signs out every session of the account. "
        "The last active SUPERADMIN cannot be demoted or disabled (`409 last_superadmin`)."
    ),
    responses=_problems(401, 403, 404, 409, 422),
)
async def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    principal: UsersManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> UserOut:
    changes = body.model_dump(include=body.model_fields_set, exclude_none=True)
    user = await service.update_user(
        db,
        principal,
        user_id,
        changes=changes,
        origin=_origin(request),
        server_name=await server_settings.server_name(db, settings),
    )
    return UserOut.of(user)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an account with its profiles and sessions",
    responses=_problems(401, 403, 404, 409, 422),
)
async def delete_user(
    user_id: uuid.UUID,
    principal: UsersManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> None:
    avatars = await service.delete_user(db, principal, user_id, origin=_origin(request))
    await anyio.to_thread.run_sync(remove_artwork, settings, avatars, "avatars")


@router.get(
    "/{user_id}/sessions",
    summary="Active sessions of an account",
    responses=_problems(400, 401, 403, 404, 422),
)
async def list_user_sessions(
    user_id: uuid.UUID,
    principal: SessionsManager,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[SessionInfo]:
    user = await service.get_user(db, user_id)
    service.ensure_can_manage(principal, user)
    rows = await auth_service.list_active_sessions(
        db, user.id, limit=limit, after=decode_cursor(cursor)
    )
    page, more = rows[:limit], len(rows) > limit
    return Page[SessionInfo](
        items=[SessionInfo.of(row, current_id=principal.session.id) for row in page],
        next_cursor=encode_cursor(page[-1].id) if more else None,
    )


@router.delete(
    "/{user_id}/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sign out a session of an account",
    responses=_problems(401, 403, 404, 422),
)
async def revoke_user_session(
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    principal: SessionsManager,
    request: Request,
    db: DbSession,
) -> None:
    user = await service.get_user(db, user_id)
    service.ensure_can_manage(principal, user)
    auth_session = await auth_service.get_active_session(db, user.id, session_id)
    await auth_service.revoke_session(
        db,
        auth_session,
        SessionRevocationReason.REVOKED_BY_ADMIN,
        actor_user_id=principal.user_id,
        client_ip=client_ip(request),
        request_id=request_id(request),
    )
