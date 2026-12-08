"""Public server identification used by clients when connecting to a server,
and diagnostics for administrators."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from framehall import __version__
from framehall.api.errors import ProblemDetails
from framehall.auth.permissions import SettingsManager
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.server.diagnostics import Diagnostics, collect
from framehall.server.settings import public_server_name

router = APIRouter(prefix="/system", tags=["system"])


class SystemInfo(BaseModel):
    product: Literal["FRAMEHALL"] = "FRAMEHALL"
    version: str
    api_version: Literal["v1"] = "v1"
    server_name: str


@router.get("/info")
async def system_info(
    request: Request, db: Annotated[AsyncSession, Depends(get_session)]
) -> SystemInfo:
    settings: Settings = request.app.state.settings
    return SystemInfo(version=__version__, server_name=await public_server_name(db, settings))


@router.get(
    "/diagnostics",
    summary="Diagnostics for administrators",
    description="Database schema, Valkey, profile picture sandbox, job queues and free space "
    "in the data folders Core can see. ADMIN and SUPERADMIN. A check that fails says `error` "
    "and nothing else; the server log has the reason.",
    responses={
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in (401, 403)
    },
)
async def system_diagnostics(principal: SettingsManager, request: Request) -> Diagnostics:
    return await collect(
        request.app.state.settings, request.app.state.engine, request.app.state.redis
    )
