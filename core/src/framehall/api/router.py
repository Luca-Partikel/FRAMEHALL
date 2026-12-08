"""Assembly of the versioned API.

Each module exposes an ``APIRouter`` and adds exactly one ``include_router``
line below (see docs/TASKS.md, shared files).
"""

from fastapi import APIRouter

from framehall.auth.router import router as auth_router
from framehall.events.router import router as events_router
from framehall.jobs.router import router as jobs_router
from framehall.library.items_router import router as items_router
from framehall.library.metadata_router import router as metadata_router
from framehall.library.router import router as library_router
from framehall.library.search_router import router as search_router
from framehall.media.streaming.router import router as stream_router
from framehall.offline.router import router as downloads_router
from framehall.playback.router import router as playback_router
from framehall.profiles.router import router as profiles_router
from framehall.server.audit_router import router as audit_router
from framehall.server.settings_router import router as settings_router
from framehall.server.system import router as system_router
from framehall.sources.router import router as sources_router
from framehall.users.router import router as users_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(system_router)
api_router.include_router(settings_router)
api_router.include_router(audit_router)
api_router.include_router(jobs_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(profiles_router)
api_router.include_router(events_router)
api_router.include_router(library_router)
api_router.include_router(items_router)
api_router.include_router(metadata_router)
api_router.include_router(search_router)
api_router.include_router(playback_router)
api_router.include_router(stream_router)
api_router.include_router(sources_router)
api_router.include_router(downloads_router)
