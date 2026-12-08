"""Assembly of the versioned API.

Each module exposes an ``APIRouter`` and adds exactly one ``include_router``
line below (see docs/TASKS.md, shared files).
"""

from fastapi import APIRouter

from framehall.server.system import router as system_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(system_router)
