"""Public server identification used by clients when connecting to a server."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from framehall import __version__
from framehall.config import Settings

router = APIRouter(prefix="/system", tags=["system"])


class SystemInfo(BaseModel):
    product: Literal["FRAMEHALL"] = "FRAMEHALL"
    version: str
    api_version: Literal["v1"] = "v1"
    server_name: str


@router.get("/info")
async def system_info(request: Request) -> SystemInfo:
    settings: Settings = request.app.state.settings
    return SystemInfo(version=__version__, server_name=settings.server_name)
