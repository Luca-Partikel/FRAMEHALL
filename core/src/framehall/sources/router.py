"""Source Manager endpoints (``/api/v1/sources``), WP-S9.

Who may do what (security notes DJ-4, S9-4):

- ``sources.manage`` (ADMIN and SUPERADMIN): providers are listed, items
  looked up and downloads created and controlled.
- ``sources.configure`` (SUPERADMIN only): provider settings, enabling a
  provider and the private-copy confirmation, with the password confirmed
  within the last 10 minutes (``POST /api/v1/auth/reauthenticate``), except
  for disabling.

No permission applies while a child profile is active. Administrators see
every user's lookups and downloads; anyone else who holds the permission
would see only their own (B5-3). Core asks no provider: lookups, self-tests
and index refreshes run as jobs in the downloader and are read back through
``GET /sources/tasks/{task_id}`` (``tasks``). Nothing is published as an
event (the downloader cannot publish, DR-5): clients poll.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Query, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError, FieldError, ProblemDetails
from framehall.api.pagination import (
    DEFAULT_LIMIT,
    CursorParam,
    LimitParam,
    Page,
    decode_cursor,
    encode_cursor,
)
from framehall.auth.dependencies import Principal, client_ip, get_settings, request_id
from framehall.auth.permissions import SourcesConfigurator, SourcesManager
from framehall.auth.service import require_recent_password
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.jobs.service import database_now, wake_workers
from framehall.library.models import Library
from framehall.server.audit import record_audit_event
from framehall.sources import tasks
from framehall.sources.capabilities import DownloadDecision, DownloadReason
from framehall.sources.downloads import service
from framehall.sources.downloads.model import DownloadState
from framehall.sources.errors import (
    DestinationError,
    DownloadNotFoundError,
    DownloadNotPermittedError,
    FilenameTemplateError,
    ItemUnavailableError,
    ProviderConfigError,
    ProviderNotReadyError,
    SourceError,
    UnknownProviderError,
    UrlRejectedError,
)
from framehall.sources.jobs import load_registry
from framehall.sources.models import RemoteItem
from framehall.sources.registry import ProviderRegistry
from framehall.sources.schemas import (
    PRIORITIES,
    ProviderConfigIn,
    SourceDestinationOut,
    SourceDownloadIn,
    SourceDownloadOut,
    SourceItemOut,
    SourceLookupIn,
    SourcePrivateCopyIn,
    SourceProviderOut,
    SourceTaskOut,
    SourceUrlLookupIn,
)
from framehall.sources.settings import SourcesSettings, get_sources_settings
from framehall.sources.store import SessionProviderStateStore
from framehall.sources.tables import SourceDownload
from framehall.sources.tasktypes import ITEM_KINDS

router = APIRouter(prefix="/sources", tags=["sources"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]

_STATUSES: Final[dict[str, int]] = {
    "unknown_provider": 404,
    "download_not_found": 404,
    "provider_disabled": 409,
    "capability_not_supported": 409,
    "provider_not_ready": 409,
    "item_unavailable": 409,
    "invalid_download_state": 409,
    "download_exists": 409,
    "secret_storage_unavailable": 409,
    "private_copy_not_offered": 409,
    "invalid_cursor": 400,
}


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


def _app_error(error: SourceError) -> AppError:
    extensions: dict[str, Any] = {}
    if isinstance(
        error,
        UrlRejectedError
        | DestinationError
        | DownloadNotPermittedError
        | ItemUnavailableError
        | ProviderNotReadyError,
    ):
        extensions["reason"] = str(error.reason)
    if isinstance(error, FilenameTemplateError):
        extensions.update(reason=error.reason, position=error.position)
    if isinstance(error, ProviderConfigError):
        # ``errors`` is reserved for request validation (``ProblemDetails``).
        extensions["config_errors"] = [
            FieldError(
                field=".".join(str(part) for part in item.location) or "config",
                message=item.message,
            ).model_dump()
            for item in error.errors
        ]
    status_code = _STATUSES.get(error.code, 422)
    return AppError(status_code, error.code, str(error), extensions=extensions)


@contextmanager
def _translated() -> Iterator[None]:
    """Source Manager errors as problem details."""
    try:
        yield
    except SourceError as error:
        raise _app_error(error) from None


SourcesConfig = Annotated[SourcesSettings, Depends(get_sources_settings)]


async def get_registry(
    db: DbSession, settings: AppSettings, config: SourcesConfig
) -> ProviderRegistry:
    """The providers with their stored settings, read and written in the
    request's transaction (a change and its audit record commit together)."""
    return await load_registry(SessionProviderStateStore(db), settings, config)


Registry = Annotated[ProviderRegistry, Depends(get_registry)]


async def _commit_and_wake(db: AsyncSession, request: Request) -> None:
    await db.commit()
    redis: Redis = request.app.state.redis
    await wake_workers(db, redis)


def _audit(
    db: AsyncSession,
    request: Request,
    principal: Principal,
    action: str,
    *,
    download_id: uuid.UUID | None = None,
    **details: Any,
) -> None:
    record_audit_event(
        db,
        action,
        actor_user_id=principal.user_id,
        target_type=None if download_id is None else "source_download",
        target_id=download_id,
        ip_address=client_ip(request),
        request_id=request_id(request),
        details=details,
    )


def _provider_out(registry: ProviderRegistry, provider_id: str) -> SourceProviderOut:
    info = registry.info(provider_id)
    return SourceProviderOut.of(
        registry.status(provider_id),
        schema=info.config_model.model_json_schema(),
        rules=info.download_rules,
    )


# Providers


@router.get(
    "/providers",
    summary="Providers",
    description="Every provider with its settings, capabilities and download rules.",
    responses=_problems(401, 403),
)
async def list_providers(principal: SourcesManager, registry: Registry) -> list[SourceProviderOut]:
    return [_provider_out(registry, status.id) for status in registry.statuses()]


@router.get(
    "/providers/{provider_id}",
    summary="One provider",
    responses=_problems(401, 403, 404),
)
async def get_provider(
    provider_id: str, principal: SourcesManager, registry: Registry
) -> SourceProviderOut:
    with _translated():
        return _provider_out(registry, provider_id)


@router.put(
    "/providers/{provider_id}/config",
    summary="Change a provider's settings",
    description="Replaces the settings after checking them against the provider's schema; "
    "unknown settings are refused. The private-copy confirmation is kept while "
    "`server_country` stays the same. SUPERADMIN only, with the password confirmed within "
    "the last 10 minutes.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def configure_provider(
    provider_id: str,
    body: ProviderConfigIn,
    principal: SourcesConfigurator,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceProviderOut:
    require_recent_password(principal.session)
    with _translated():
        await registry.configure(provider_id, body, keep_confirmation=True)
    _audit(
        db,
        request,
        principal,
        "source.provider.configured",
        provider=provider_id,
        keys=sorted(body),
    )
    await db.commit()
    return _provider_out(registry, provider_id)


@router.post(
    "/providers/{provider_id}/enable",
    summary="Enable a provider",
    description="SUPERADMIN only, with the password confirmed within the last 10 minutes.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def enable_provider(
    provider_id: str,
    principal: SourcesConfigurator,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceProviderOut:
    require_recent_password(principal.session)
    with _translated():
        await registry.enable(provider_id)
    _audit(db, request, principal, "source.provider.enabled", provider=provider_id)
    await db.commit()
    return _provider_out(registry, provider_id)


@router.post(
    "/providers/{provider_id}/disable",
    summary="Disable a provider",
    description="Downloads from it fail at their next attempt. SUPERADMIN only.",
    responses=_problems(401, 403, 404, 409),
)
async def disable_provider(
    provider_id: str,
    principal: SourcesConfigurator,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceProviderOut:
    with _translated():
        await registry.disable(provider_id)
    _audit(db, request, principal, "source.provider.disabled", provider=provider_id)
    await db.commit()
    return _provider_out(registry, provider_id)


@router.post(
    "/providers/{provider_id}/private-copy",
    summary="Confirm private copies",
    description="Records that copies from this provider are made for private use only, "
    "with your user name and the time; needs `server_country` in the settings. Only for "
    "providers with private copies (MediathekView). SUPERADMIN only, with the password "
    "confirmed within the last 10 minutes.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def confirm_private_copy(
    provider_id: str,
    body: SourcePrivateCopyIn,
    principal: SourcesConfigurator,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceProviderOut:
    require_recent_password(principal.session)
    now = await database_now(db)
    with _translated():
        await registry.confirm_private_copy(provider_id, by=principal.user.username, at=now)
    country = registry.status(provider_id).config or {}
    _audit(
        db,
        request,
        principal,
        "source.private_copy.confirmed",
        provider=provider_id,
        server_country=country.get("server_country"),
    )
    await db.commit()
    return _provider_out(registry, provider_id)


@router.delete(
    "/providers/{provider_id}/private-copy",
    summary="Withdraw the private-copy confirmation",
    description="Downloads that rely on it are refused from their next attempt. SUPERADMIN "
    "only, with the password confirmed within the last 10 minutes.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def withdraw_private_copy(
    provider_id: str,
    principal: SourcesConfigurator,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceProviderOut:
    require_recent_password(principal.session)
    with _translated():
        await registry.confirm_private_copy(provider_id, by=None, at=None)
    _audit(db, request, principal, "source.private_copy.withdrawn", provider=provider_id)
    await db.commit()
    return _provider_out(registry, provider_id)


@router.post(
    "/providers/{provider_id}/test",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Test a provider",
    description="Runs the provider's self-test in the downloader, also for a disabled "
    "provider; poll the task.",
    responses=_problems(401, 403, 404, 429),
)
async def test_provider(
    provider_id: str,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceTaskOut:
    with _translated():
        task = await tasks.start_self_test(
            db, registry, user_id=principal.user_id, provider_id=provider_id
        )
    view = await tasks.view(db, task)
    await _commit_and_wake(db, request)
    return SourceTaskOut.of(view)


@router.post(
    "/providers/{provider_id}/refresh",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Refresh a provider's index",
    description="Imports the MediathekView film list now (film list backend); at most once "
    "every 10 minutes. Poll the task.",
    responses=_problems(401, 403, 404, 409),
)
async def refresh_provider(
    provider_id: str,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceTaskOut:
    with _translated():
        task = await tasks.start_refresh(
            db, registry, user_id=principal.user_id, provider_id=provider_id
        )
    view = await tasks.view(db, task)
    await _commit_and_wake(db, request)
    return SourceTaskOut.of(view)


# Lookups and tasks


def _decision(registry: ProviderRegistry, item: RemoteItem) -> DownloadDecision:
    try:
        return registry.decide_download(item.provider_id, item, rights_basis=None)
    except UnknownProviderError:
        return DownloadDecision(permitted=False, reason=DownloadReason.NO_DOWNLOAD_CAPABILITY)


def _task_out(registry: ProviderRegistry, view: tasks.TaskView) -> SourceTaskOut:
    items = None
    if view.state is tasks.SourceTaskState.SUCCEEDED and view.kind in ITEM_KINDS:
        items = [SourceItemOut.of(item, _decision(registry, item)) for item in view.items]
    return SourceTaskOut.of(view, items)


@router.post(
    "/lookups",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Look up a URL or search a provider",
    description="The URL is checked at once (`url_rejected`, `no_provider_for_url`); the "
    "lookup itself runs in the downloader. Poll `GET /sources/tasks/{task_id}`. At most 5 "
    "unfinished lookups per user and 20 in all (429 `too_many_lookups`).",
    responses=_problems(401, 403, 404, 409, 422, 429),
)
async def create_lookup(
    body: SourceLookupIn,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    registry: Registry,
) -> SourceTaskOut:
    with _translated():
        if isinstance(body, SourceUrlLookupIn):
            task = await tasks.start_url_lookup(
                db, registry, user_id=principal.user_id, url=body.url
            )
        else:
            task = await tasks.start_search(
                db,
                registry,
                user_id=principal.user_id,
                provider_id=body.provider_id,
                terms=body.query,
                cursor=body.cursor,
            )
    view = await tasks.view(db, task)
    await _commit_and_wake(db, request)
    return SourceTaskOut.of(view)


@router.get(
    "/tasks/{task_id}",
    summary="A lookup, self-test or refresh",
    description="Found items carry `download`: whether they may be downloaded without a "
    "rights basis. A failed task carries only an error code.",
    responses=_problems(401, 403, 404, 422),
)
async def get_task(
    task_id: uuid.UUID, principal: SourcesManager, db: DbSession, registry: Registry
) -> SourceTaskOut:
    return _task_out(registry, await tasks.get_task(db, principal, task_id))


# Destinations


@router.get(
    "/destinations",
    summary="Download destinations",
    description="The downloads folder and the import roots of libraries "
    "(`FRAMEHALL_SOURCES_IMPORT_ROOTS`), with whether each can be used now.",
    responses=_problems(401, 403),
)
async def list_destinations(
    principal: SourcesManager, db: DbSession, settings: AppSettings, config: SourcesConfig
) -> list[SourceDestinationOut]:
    roots = service.configured_roots(settings, config)
    destinations = [
        SourceDestinationOut(
            path=str(roots[0]),
            kind="downloads",
            library_id=None,
            library_name=None,
            usable=True,
            problem=None,
        )
    ]
    for root in roots[1:]:
        library_id = None
        problem = None
        try:
            library_id = await service.check_import_root(db, settings, config, Path(root))
        except DestinationError as error:
            problem = error.reason
        library = None if library_id is None else await db.get(Library, library_id)
        destinations.append(
            SourceDestinationOut(
                path=str(root),
                kind="library",
                library_id=library_id,
                library_name=None if library is None else library.name,
                usable=problem is None,
                problem=problem,
            )
        )
    await db.rollback()  # check_import_root locks the libraries it finds
    return destinations


# Downloads


async def _visible_download(
    db: AsyncSession, principal: Principal, download_id: uuid.UUID
) -> SourceDownload:
    with _translated():
        row = await service.get_download(db, download_id)
        if not tasks.visible_to(principal, row.created_by_user_id):
            raise DownloadNotFoundError
    return row


@router.get(
    "/downloads",
    summary="Downloads",
    description="Newest first. Administrators see every download, anyone else their own. "
    "Poll while downloads run: progress is not sent as events.",
    responses=_problems(400, 401, 403, 422),
)
async def list_downloads(
    principal: SourcesManager,
    db: DbSession,
    state: Annotated[list[DownloadState] | None, Query(max_length=7)] = None,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[SourceDownloadOut]:
    rows = await service.list_downloads(
        db,
        states=state,
        limit=limit + 1,
        created_by=None if tasks.sees_everything(principal) else principal.user_id,
        before=decode_cursor(cursor),
    )
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].id) if len(rows) > limit else None
    return Page[SourceDownloadOut](
        items=[SourceDownloadOut.of(row) for row in page], next_cursor=next_cursor
    )


@router.post(
    "/downloads",
    status_code=status.HTTP_201_CREATED,
    summary="Download an item",
    description="Downloads an item found by one of your lookups (at most one hour old). The "
    "download permission is decided again here and before every attempt; a rights basis is "
    "recorded with your user name and the time. `destination` is the `path` of a "
    "destination (`GET /sources/destinations`).",
    responses=_problems(401, 403, 404, 409, 422),
)
async def create_download(
    body: SourceDownloadIn,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
    config: SourcesConfig,
    registry: Registry,
) -> SourceDownloadOut:
    item = await tasks.lookup_item(db, principal, body.task_id, body.external_id)
    with _translated():
        new = service.NewDownload(
            provider_id=item.provider_id,
            external_id=item.external_id,
            destination=None if body.destination is None else Path(body.destination),
            priority=PRIORITIES[body.priority],
            rights_basis=body.rights_basis,
            options=body.options,
            filename_template=body.filename_template,
        )
        row = await service.create_download(
            db, registry, settings, config, new, user_id=principal.user_id, item=item
        )
    _audit(
        db,
        request,
        principal,
        "source.download.created",
        download_id=row.id,
        provider=row.provider_id,
        rights_basis=None if row.rights_basis is None else str(row.rights_basis),
        imported=row.library_id is not None,
    )
    await _commit_and_wake(db, request)
    return SourceDownloadOut.of(row)


@router.get(
    "/downloads/{download_id}",
    summary="One download",
    responses=_problems(401, 403, 404, 422),
)
async def get_download(
    download_id: uuid.UUID, principal: SourcesManager, db: DbSession
) -> SourceDownloadOut:
    return SourceDownloadOut.of(await _visible_download(db, principal, download_id))


@router.post(
    "/downloads/{download_id}/pause",
    summary="Pause a download",
    description="A running download stops at once; its partial files are kept.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def pause_download(
    download_id: uuid.UUID,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    config: SourcesConfig,
) -> SourceDownloadOut:
    await _visible_download(db, principal, download_id)
    with _translated():
        row = await service.pause_download(db, config, download_id)
    await _commit_and_wake(db, request)
    return SourceDownloadOut.of(row)


@router.post(
    "/downloads/{download_id}/resume",
    summary="Resume a paused download",
    responses=_problems(401, 403, 404, 409, 422),
)
async def resume_download(
    download_id: uuid.UUID,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    config: SourcesConfig,
) -> SourceDownloadOut:
    await _visible_download(db, principal, download_id)
    with _translated():
        row = await service.resume_download(db, config, download_id)
    await _commit_and_wake(db, request)
    return SourceDownloadOut.of(row)


@router.post(
    "/downloads/{download_id}/cancel",
    summary="Cancel a download",
    description="Stops it for good; its partial files are deleted.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def cancel_download(
    download_id: uuid.UUID,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    config: SourcesConfig,
) -> SourceDownloadOut:
    await _visible_download(db, principal, download_id)
    with _translated():
        row = await service.cancel_download(db, config, download_id)
    await _commit_and_wake(db, request)
    return SourceDownloadOut.of(row)


@router.post(
    "/downloads/{download_id}/retry",
    summary="Retry a download",
    description="Tries a failed or cancelled download again, or a scheduled retry now.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def retry_download(
    download_id: uuid.UUID,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    config: SourcesConfig,
) -> SourceDownloadOut:
    await _visible_download(db, principal, download_id)
    with _translated():
        row = await service.retry_download(db, config, download_id)
    await _commit_and_wake(db, request)
    return SourceDownloadOut.of(row)
