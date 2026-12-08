"""Library endpoints (``/api/v1/libraries``), WP-B9.

Every signed-in account lists libraries; creating, changing, scanning and
deleting them needs ``libraries.manage``. Server folders (``roots``) are
shown only to holders of that permission.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import ProblemDetails
from framehall.auth.dependencies import (
    CurrentPrincipal,
    Principal,
    client_ip,
    get_settings,
    request_id,
)
from framehall.auth.permissions import LibrariesManager, Permission, has_permission
from framehall.auth.service import RequestOrigin
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.jobs.service import wake_workers
from framehall.library import service
from framehall.library.models import Library
from framehall.library.roots import FOLDER_PAGE_MAX, list_folders
from framehall.library.schemas import (
    EmptyRootsRemoval,
    FolderOut,
    FolderPageOut,
    LibraryCreate,
    LibraryOut,
    LibraryUpdate,
    RootProblem,
    ScanAccepted,
)
from framehall.profiles.restrictions import restriction_for

router = APIRouter(prefix="/libraries", tags=["libraries"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


def _origin(request: Request) -> RequestOrigin:
    return RequestOrigin(ip_address=client_ip(request), request_id=request_id(request))


async def _wake(db: AsyncSession, request: Request) -> None:
    redis: Redis = request.app.state.redis
    await wake_workers(db, redis)


async def _render(
    db: AsyncSession, principal: Principal, libraries: list[Library]
) -> list[LibraryOut]:
    restriction = await restriction_for(db, principal)
    ids = [library.id for library in libraries]
    counts = await service.item_counts(db, restriction, ids)
    manager = has_permission(principal.role, Permission.LIBRARIES_MANAGE)
    paths = await service.root_paths(db, ids) if manager else {}
    problems = await service.root_problems(db, ids) if manager else {}
    job_states = await service.scan_job_states(db, libraries)
    rendered = []
    for library in libraries:
        out = LibraryOut.of(
            library,
            item_count=counts.get(library.id, 0),
            roots=paths.get(library.id, []) if manager else None,
            root_problems=[
                RootProblem(path=path, problem=problem, items=items)
                for path, problem, items in problems.get(library.id, [])
            ]
            if manager
            else None,
        )
        out.scan.state = service.effective_scan_state(library, job_states)
        rendered.append(out)
    return rendered


@router.get(
    "",
    summary="Libraries",
    description="Every library, sorted by name; always one page. `item_count` counts what "
    "the active profile may see.",
    responses=_problems(401, 409),
)
async def list_libraries(principal: CurrentPrincipal, db: DbSession) -> list[LibraryOut]:
    return await _render(db, principal, await service.list_libraries(db))


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a library",
    description="Checks the roots and queues a first scan.",
    responses=_problems(401, 403, 409, 422),
)
async def create_library(
    body: LibraryCreate,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> LibraryOut:
    library = await service.create_library(
        db,
        settings,
        principal,
        _origin(request),
        name=body.name,
        kind=body.kind,
        language=body.language,
        roots=body.roots,
    )
    await _wake(db, request)
    return (await _render(db, principal, [library]))[0]


@router.get(
    "/folders",
    summary="Folder picker",
    description=(
        "Subfolders of `path`, which must be inside the server's media folders "
        "(`FRAMEHALL_MEDIA_ROOTS`); without `path`, the media folders themselves. Only "
        f"folder names are listed, never files, at most {FOLDER_PAGE_MAX} per page. A path "
        "outside the media folders and one that does not exist give the same 422."
    ),
    responses=_problems(401, 403, 409, 422),
)
async def list_library_folders(
    principal: LibrariesManager,
    settings: AppSettings,
    path: Annotated[str | None, Query(max_length=4096)] = None,
    cursor: Annotated[
        str | None, Query(max_length=1024, description="The `next_cursor` of the previous page.")
    ] = None,
) -> FolderPageOut:
    page = await asyncio.to_thread(list_folders, path, settings, after=cursor)
    return FolderPageOut(
        path=page.path,
        parent=page.parent,
        folders=[FolderOut(name=folder.name, path=folder.path) for folder in page.folders],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/{library_id}",
    summary="One library",
    responses=_problems(401, 404, 409, 422),
)
async def get_library(
    library_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> LibraryOut:
    library = await service.get_library(db, library_id)
    return (await _render(db, principal, [library]))[0]


@router.patch(
    "/{library_id}",
    summary="Change a library",
    description="Name, language and roots. Removing a root removes its items from FRAMEHALL "
    "(never the files); adding one queues a scan.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def update_library(
    library_id: uuid.UUID,
    body: LibraryUpdate,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> LibraryOut:
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is None:
        del changes["name"]
    library = await service.update_library(
        db, settings, principal, _origin(request), library_id, changes
    )
    await _wake(db, request)
    return (await _render(db, principal, [library]))[0]


@router.delete(
    "/{library_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a library",
    description="Removes its items, versions and watch progress from FRAMEHALL; files are never "
    "touched. Needs the password confirmed within the last 10 minutes "
    "(`POST /api/v1/auth/reauthenticate`).",
    responses=_problems(401, 403, 404, 422),
)
async def delete_library(
    library_id: uuid.UUID, principal: LibrariesManager, request: Request, db: DbSession
) -> Response:
    await service.delete_library(db, principal, _origin(request), library_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{library_id}/scan",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Scan a library",
    description="Queues a scan, or returns the scan already queued or running. `full=true` "
    "analyses every file again.",
    responses=_problems(401, 403, 404, 422),
)
async def scan_library(
    library_id: uuid.UUID,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
    full: bool = False,
) -> ScanAccepted:
    job = await service.start_scan(db, principal, library_id, full=full)
    await _wake(db, request)
    return ScanAccepted(job_id=job.id)


@router.post(
    "/{library_id}/remove-empty-roots",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Remove the entries of empty roots",
    description="For roots that `root_problems` lists as `empty`: queues a scan (or returns "
    "the scan already queued or running, which walks the library once more) that removes "
    "the entries of these roots if they are still empty then. A root with files again or "
    "one the scan cannot reach keeps every entry; the request applies to the next scan of "
    "each root only. Files are never touched. Needs the password confirmed within the last "
    "10 minutes (`POST /api/v1/auth/reauthenticate`). 422 `not_a_library_root` when a path "
    "is not a root of this library.",
    responses=_problems(401, 403, 404, 422),
)
async def remove_empty_roots(
    library_id: uuid.UUID,
    body: EmptyRootsRemoval,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
) -> ScanAccepted:
    job = await service.remove_empty_roots(db, principal, _origin(request), library_id, body.roots)
    await _wake(db, request)
    return ScanAccepted(job_id=job.id)
