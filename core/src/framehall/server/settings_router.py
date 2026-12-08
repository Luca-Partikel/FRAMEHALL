"""``/api/v1/settings``: server settings for administrators (WP-B7)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import ProblemDetails
from framehall.auth.dependencies import client_ip, request_id
from framehall.auth.permissions import SettingsManager
from framehall.auth.service import RequestOrigin
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.server import settings as server_settings
from framehall.server.settings import SettingsOut, SettingsUpdate

router = APIRouter(prefix="/settings", tags=["settings"])

DbSession = Annotated[AsyncSession, Depends(get_session)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


@router.get(
    "",
    summary="The server settings",
    description="Every setting with the value in effect, the defaults and which settings "
    "an administrator set. ADMIN and SUPERADMIN.",
    responses=_problems(401, 403),
)
async def get_settings(principal: SettingsManager, db: DbSession, request: Request) -> SettingsOut:
    config: Settings = request.app.state.settings
    return server_settings.describe(await server_settings.load(db), config)


@router.patch(
    "",
    summary="Change server settings",
    description="Send the `version` you loaded and only the settings to change; `null` "
    "returns a setting to its default. `409 settings_version_conflict` (with the current "
    "`version`) when someone changed them in the meantime. Audited as `settings.changed`; "
    "signed-in clients get `settings.updated`. A change that changes nothing keeps the "
    "version.",
    responses=_problems(401, 403, 409, 422),
)
async def change_settings(
    body: SettingsUpdate, principal: SettingsManager, db: DbSession, request: Request
) -> SettingsOut:
    config: Settings = request.app.state.settings
    origin = RequestOrigin(ip_address=client_ip(request), request_id=request_id(request))
    record = await server_settings.update(db, principal, config, body, origin)
    await db.commit()
    await db.refresh(record)
    return server_settings.describe(record, config)
