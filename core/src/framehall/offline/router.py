"""``/api/v1/downloads``: offline downloads for the apps (contract §5)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated, Any

import anyio.to_thread
from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import FileResponse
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
from framehall.auth.dependencies import CurrentPrincipal, Principal
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.jobs.service import wake_workers
from framehall.library.pins import pinned_roots
from framehall.media import (
    MediaError,
    MediaFileResponse,
    MediaRoot,
    OpenMediaFile,
    media_read_limiter,
    open_media_file,
    plan_file_reply,
)
from framehall.media.streaming.copy_cache import open_download_copy
from framehall.media.streaming.streams import transcode_root
from framehall.offline import service
from framehall.offline.models import DownloadState
from framehall.offline.schemas import DownloadCreate, DownloadOut
from framehall.profiles.restrictions import restriction_for
from framehall.server import settings as server_settings

router = APIRouter(prefix="/downloads", tags=["downloads"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
SLOTS = service.FileSlots()


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


async def _ensure_allowed(db: AsyncSession, principal: Principal, request: Request) -> None:
    """The server setting ``download_roles`` (WP-B7) allows the caller's role."""
    if not await server_settings.downloads_allowed(db, request.app.state.settings, principal.role):
        raise service.DownloadsNotAllowedError


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Download an item for offline use",
    description="`original` is the library file itself and is `ready` at once. `high`, "
    "`medium`, `low` and `compatible` are MP4 copies the server makes for the device's "
    "`capabilities`: `ready` at once when the copy exists, else `preparing` with "
    "`download.updated` events until `ready` or `failed`. The same item, version, quality "
    "and device name again answer `200` with the existing download (asking again for a "
    "`failed` copy). `403 downloads_not_allowed` when the server settings turn downloads off "
    "for the caller's role; `409 profile_required` without an active profile; "
    "`409 download_limit_reached` beyond "
    f"{service.MAX_DOWNLOADS_PER_PROFILE} per profile; `422 copy_not_possible` when no copy "
    "can be made for the device; `409 copy_failed` within an hour of a failed copy; "
    "`429 copies_busy` when the server makes as many copies as it allows.",
    responses={
        200: {"model": DownloadOut, "description": "The existing download."},
        **_problems(401, 403, 404, 409, 422, 429),
    },
)
async def create_offline_download(
    body: DownloadCreate,
    principal: CurrentPrincipal,
    db: DbSession,
    request: Request,
    response: Response,
) -> DownloadOut:
    await _ensure_allowed(db, principal, request)
    restriction = await restriction_for(db, principal)
    download, version, created = await service.create_download(
        db, request.app.state.settings, principal, restriction, body
    )
    await db.commit()
    await wake_workers(db, request.app.state.redis)
    if not created:
        response.status_code = status.HTTP_200_OK
    return service.describe(download, version)


@router.get(
    "",
    summary="The active profile's downloads",
    description="Newest first; items the profile may no longer see are left out.",
    responses=_problems(401, 409),
)
async def list_offline_downloads(
    principal: CurrentPrincipal,
    db: DbSession,
    request: Request,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[DownloadOut]:
    restriction = await restriction_for(db, principal)
    rows, last = await service.list_downloads(
        db, principal, restriction, after=decode_cursor(cursor), limit=limit
    )
    if await service.settle_copies(
        db, request.app.state.settings, [download for download, _ in rows]
    ):
        await db.commit()
    return Page[DownloadOut](
        items=[service.describe(download, version) for download, version in rows],
        next_cursor=encode_cursor(last) if last is not None else None,
    )


@router.get(
    "/{download_id}",
    summary="One download of the active profile",
    responses=_problems(401, 404, 409),
)
async def get_offline_download(
    download_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession, request: Request
) -> DownloadOut:
    restriction = await restriction_for(db, principal)
    download, version = await service.own_download(db, principal, restriction, download_id)
    if await service.settle_copies(db, request.app.state.settings, [download]):
        await db.commit()
    return service.describe(download, version)


@router.delete(
    "/{download_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Forget a download",
    description="The device deletes its copy itself; the server stops serving the file.",
    responses=_problems(401, 404, 409),
)
async def delete_offline_download(
    download_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> None:
    await service.delete_download(db, principal, download_id)
    await db.commit()


@router.get(
    "/{download_id}/file",
    summary="The file of a download",
    description="Send the bearer header. One `Range` per request (several ranges get the "
    "whole file) and `If-Range` with the `ETag` resume an interrupted download; "
    "`Content-Disposition: attachment` names the file. `HEAD` answers the same headers. "
    f"`429 download_busy` beyond {service.FILES_PER_ACCOUNT} files at once per account; "
    "`403 downloads_not_allowed` as for creating.",
    response_class=FileResponse,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The file."},
        206: {"description": "The requested range."},
        **_problems(401, 403, 404, 409, 416, 429),
    },
)
async def get_offline_download_file(
    download_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession, request: Request
) -> MediaFileResponse:
    return await _file(download_id, principal, db, request)


@router.head("/{download_id}/file", include_in_schema=False)
async def head_offline_download_file(
    download_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession, request: Request
) -> MediaFileResponse:
    return await _file(download_id, principal, db, request)


async def _file(
    download_id: uuid.UUID, principal: Principal, db: AsyncSession, request: Request
) -> MediaFileResponse:
    await _ensure_allowed(db, principal, request)
    restriction = await restriction_for(db, principal)
    settings: Settings = request.app.state.settings
    found, download, version = await service.download_file(db, principal, restriction, download_id)
    if found.copy_key is not None:
        file = await _open_copy(found.copy_key, settings)
        if file is None:
            # The copy is gone (the cache was cleared): make it again.
            await service.copy_lost(db, settings, download, version)
            await db.commit()
            await wake_workers(db, request.app.state.redis)
            if download.state != DownloadState.READY or download.copy_key is None:
                raise service.DownloadNotReadyError(download.state)
            file = await _open_copy(download.copy_key, settings)
            if file is None:
                raise service.DownloadFileMissingError
    elif found.path is not None:
        file = await _open_original(found.path, await pinned_roots(db, settings))
    else:
        raise service.DownloadFileMissingError
    try:
        # No database connection is held while the file is sent.
        await db.commit()
        release = SLOTS.take(principal.user_id)
    except BaseException:
        file.close()
        raise
    try:
        reply = plan_file_reply(
            method=request.method,
            size=file.size,
            etag=file.etag,
            last_modified=file.last_modified,
            content_type=found.content_type,
            range_header=request.headers.get("range"),
            if_range=request.headers.get("if-range"),
            if_none_match=request.headers.get("if-none-match"),
            extra_headers={"content-disposition": found.disposition},
        )
        return MediaFileResponse(file, reply, on_close=release)
    except BaseException:
        file.close()
        release()
        raise


async def _open_copy(key: str, settings: Settings) -> OpenMediaFile | None:
    try:
        return await anyio.to_thread.run_sync(
            open_download_copy, transcode_root(settings), key, limiter=media_read_limiter()
        )
    except MediaError:
        raise service.DownloadFileMissingError from None


async def _open_original(path: Path, roots: list[MediaRoot]) -> OpenMediaFile:
    try:
        return await anyio.to_thread.run_sync(
            open_media_file, path, roots, limiter=media_read_limiter()
        )
    except MediaError:
        raise service.DownloadFileMissingError from None
