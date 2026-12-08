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
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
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
    CheckTooSoonError,
    DestinationError,
    DownloadNotFoundError,
    DownloadNotPermittedError,
    FilenameTemplateError,
    ItemUnavailableError,
    ProviderConfigError,
    ProviderDisabledError,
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
    SourceSubscriptionIn,
    SourceSubscriptionItemOut,
    SourceSubscriptionOut,
    SourceSubscriptionPatch,
    SourceTaskOut,
    SourceUrlLookupIn,
)
from framehall.sources.settings import SourcesSettings, get_sources_settings
from framehall.sources.store import SessionProviderStateStore
from framehall.sources.subscriptions import service as subscriptions
from framehall.sources.subscriptions.model import ImportMode, ItemState
from framehall.sources.tables import SourceDownload, SourceSubscription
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
    "subscription_not_found": 404,
    "subscription_item_not_found": 404,
    "too_many_subscriptions": 409,
    "check_too_soon": 409,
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
    if isinstance(error, ProviderDisabledError):
        # Which provider to turn on, for example YouTube for a youtu.be link.
        extensions["provider_id"] = error.provider_id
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
    headers: dict[str, str] = {}
    if isinstance(error, CheckTooSoonError):
        extensions["retry_after"] = error.retry_after_seconds
        headers["Retry-After"] = str(error.retry_after_seconds)
    status_code = _STATUSES.get(error.code, 422)
    return AppError(status_code, error.code, str(error), headers=headers, extensions=extensions)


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
    subscription_id: uuid.UUID | None = None,
    **details: Any,
) -> None:
    target_type = None
    if download_id is not None:
        target_type = "source_download"
    elif subscription_id is not None:
        target_type = "source_subscription"
    record_audit_event(
        db,
        action,
        actor_user_id=principal.user_id,
        target_type=target_type,
        target_id=download_id or subscription_id,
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


async def _outs(db: AsyncSession, rows: Sequence[SourceDownload]) -> list[SourceDownloadOut]:
    partners = await service.joined_partners(db, rows)
    return [SourceDownloadOut.of(row, joined_with_id=partners.get(row.id)) for row in rows]


async def _out(db: AsyncSession, row: SourceDownload) -> SourceDownloadOut:
    return (await _outs(db, [row]))[0]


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
    return Page[SourceDownloadOut](items=await _outs(db, page), next_cursor=next_cursor)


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
    return await _out(db, row)


@router.get(
    "/downloads/{download_id}",
    summary="One download",
    responses=_problems(401, 403, 404, 422),
)
async def get_download(
    download_id: uuid.UUID, principal: SourcesManager, db: DbSession
) -> SourceDownloadOut:
    return await _out(db, await _visible_download(db, principal, download_id))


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
    return await _out(db, row)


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
    return await _out(db, row)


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
    return await _out(db, row)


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
    return await _out(db, row)


# Subscriptions (WP-S6, docs/sources/SUBSCRIPTIONS.md)


def _owner_filter(principal: Principal) -> uuid.UUID | None:
    """``None`` for administrators, who see every subscription (SUB-7)."""
    return None if tasks.sees_everything(principal) else principal.user_id


async def _subscription_out(db: AsyncSession, row: SourceSubscription) -> SourceSubscriptionOut:
    return SourceSubscriptionOut.of(row, await subscriptions.item_counts(db, row))


async def _visible_subscription(
    db: AsyncSession, principal: Principal, subscription_id: uuid.UUID, *, for_update: bool = False
) -> SourceSubscription:
    with _translated():
        return await subscriptions.get_subscription(
            db, subscription_id, user_id=_owner_filter(principal), for_update=for_update
        )


def _settings_of(
    body: SourceSubscriptionIn | SourceSubscriptionPatch,
    current: subscriptions.SubscriptionSettings | None,
) -> subscriptions.SubscriptionSettings:
    """The subscription's settings with the fields given in ``body``."""
    given = body.model_dump(exclude_unset=current is not None)
    values: dict[str, Any] = {}
    if current is not None:
        values = {
            name: getattr(current, name) for name in subscriptions.SubscriptionSettings.__slots__
        }
    names = {
        "name": "name",
        "import_mode": "mode",
        "since": "since",
        "item_order": "order",
        "max_entries": "max_entries",
        "options": "options",
        "filename_template": "filename_template",
        "rights_basis": "rights_basis",
        "enabled": "enabled",
    }
    for field, name in names.items():
        if field in given:
            values[name] = getattr(body, field)
    if "interval_minutes" in given:
        values["interval"] = timedelta(minutes=given["interval_minutes"])
    if "priority" in given:
        values["priority"] = PRIORITIES[given["priority"]]
    if "destination" in given:
        destination = given["destination"]
        values["destination"] = None if destination is None else Path(destination)
    if "import_mode" in given and given["import_mode"] != ImportMode.NEW and "since" not in given:
        values["since"] = None
    return subscriptions.SubscriptionSettings(**values)


@router.get(
    "/subscriptions",
    summary="Subscriptions",
    description="Newest first. Administrators see every subscription, anyone else their own.",
    responses=_problems(401, 403, 422),
)
async def list_subscriptions(
    principal: SourcesManager,
    db: DbSession,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[SourceSubscriptionOut]:
    rows = await subscriptions.list_subscriptions(
        db, user_id=_owner_filter(principal), limit=limit + 1, before=decode_cursor(cursor)
    )
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].id) if len(rows) > limit else None
    return Page[SourceSubscriptionOut](
        items=[await _subscription_out(db, row) for row in page], next_cursor=next_cursor
    )


@router.post(
    "/subscriptions",
    status_code=status.HTTP_201_CREATED,
    summary="Subscribe to a playlist, channel or search",
    description="The provider must be enabled and able to monitor that kind of source. The URL "
    "is checked with the providers' URL rules, the destination, file name template and options "
    "as for a download. A rights basis is recorded with your user name and the time. The first "
    "check starts within a minute.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def create_subscription(
    body: SourceSubscriptionIn,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
    config: SourcesConfig,
    registry: Registry,
) -> SourceSubscriptionOut:
    try:
        with _translated():
            new = subscriptions.NewSubscription(
                provider_id=body.provider_id,
                kind=body.kind,
                url=body.url,
                search=body.query,
                settings=_settings_of(body, None),
            )
            row = await subscriptions.create_subscription(
                db, registry, settings, config, new, user=principal.user
            )
    except ValueError as error:
        raise AppError(422, "invalid_subscription", str(error)) from None
    _audit(
        db,
        request,
        principal,
        "source.subscription.created",
        subscription_id=row.id,
        provider=row.provider_id,
        kind=str(row.kind),
        import_mode=str(row.import_mode),
        rights_basis=None if row.rights_basis is None else str(row.rights_basis),
    )
    await _commit_and_wake(db, request)
    return await _subscription_out(db, row)


@router.get(
    "/subscriptions/{subscription_id}",
    summary="One subscription",
    responses=_problems(401, 403, 404, 422),
)
async def get_subscription(
    subscription_id: uuid.UUID, principal: SourcesManager, db: DbSession
) -> SourceSubscriptionOut:
    return await _subscription_out(db, await _visible_subscription(db, principal, subscription_id))


@router.patch(
    "/subscriptions/{subscription_id}",
    summary="Change a subscription",
    description="Only the fields given change. A new mode or date applies to the items already "
    "seen, except those with a download or skipped. Giving `rights_basis` records it anew with "
    "your user name and the time. Enabling a paused subscription checks it soon.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def update_subscription(
    subscription_id: uuid.UUID,
    body: SourceSubscriptionPatch,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
    config: SourcesConfig,
) -> SourceSubscriptionOut:
    row = await _visible_subscription(db, principal, subscription_id, for_update=True)
    changed = sorted(body.model_fields_set)
    try:
        with _translated():
            new_settings = _settings_of(body, subscriptions.settings_of(row))
            await subscriptions.update_subscription(
                db,
                settings,
                config,
                row,
                new_settings,
                user=principal.user,
                record_rights="rights_basis" in body.model_fields_set,
            )
    except ValueError as error:
        raise AppError(422, "invalid_subscription", str(error)) from None
    _audit(
        db,
        request,
        principal,
        "source.subscription.changed",
        subscription_id=row.id,
        fields=changed,
        rights_basis=None if row.rights_basis is None else str(row.rights_basis),
    )
    await _commit_and_wake(db, request)
    return await _subscription_out(db, row)


@router.delete(
    "/subscriptions/{subscription_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a subscription",
    description="Its item list goes with it. Downloads it created stay, with their files, and "
    "follow the rules of every download (`/sources/downloads`).",
    responses=_problems(401, 403, 404, 422),
)
async def delete_subscription(
    subscription_id: uuid.UUID, principal: SourcesManager, request: Request, db: DbSession
) -> None:
    row = await _visible_subscription(db, principal, subscription_id, for_update=True)
    provider_id = row.provider_id
    await subscriptions.delete_subscription(db, row)
    _audit(
        db,
        request,
        principal,
        "source.subscription.deleted",
        subscription_id=subscription_id,
        provider=provider_id,
    )
    await _commit_and_wake(db, request)


@router.post(
    "/subscriptions/{subscription_id}/check",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Check a subscription now",
    description="The check starts within a minute. At most once every 10 minutes "
    "(409 `check_too_soon` with `Retry-After`).",
    responses=_problems(401, 403, 404, 409, 422),
)
async def check_subscription(
    subscription_id: uuid.UUID, principal: SourcesManager, request: Request, db: DbSession
) -> SourceSubscriptionOut:
    row = await _visible_subscription(db, principal, subscription_id, for_update=True)
    with _translated():
        await subscriptions.request_check(db, row)
    await _commit_and_wake(db, request)
    return await _subscription_out(db, row)


@router.get(
    "/subscriptions/{subscription_id}/items",
    summary="A subscription's items",
    description="Every item its checks listed, newest record first; `state` filters "
    "(repeatable). Items carry no links.",
    responses=_problems(401, 403, 404, 422),
)
async def list_subscription_items(
    subscription_id: uuid.UUID,
    principal: SourcesManager,
    db: DbSession,
    state: Annotated[list[ItemState] | None, Query()] = None,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[SourceSubscriptionItemOut]:
    row = await _visible_subscription(db, principal, subscription_id)
    rows = await subscriptions.list_items(
        db, row, states=state, limit=limit + 1, before=decode_cursor(cursor)
    )
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].id) if len(rows) > limit else None
    return Page[SourceSubscriptionItemOut](
        items=[SourceSubscriptionItemOut.of(item) for item in page], next_cursor=next_cursor
    )


async def _pick(
    subscription_id: uuid.UUID,
    item_id: uuid.UUID,
    principal: Principal,
    request: Request,
    db: AsyncSession,
    *,
    download: bool,
) -> SourceSubscriptionItemOut:
    row = await _visible_subscription(db, principal, subscription_id, for_update=True)
    with _translated():
        item = await subscriptions.pick_item(db, row, item_id, download=download)
    await _commit_and_wake(db, request)
    return SourceSubscriptionItemOut.of(item)


@router.post(
    "/subscriptions/{subscription_id}/items/{item_id}/select",
    summary="Download an item of a subscription",
    description="Overrides the rules for this item; also picks a skipped item again.",
    responses=_problems(401, 403, 404, 422),
)
async def select_subscription_item(
    subscription_id: uuid.UUID,
    item_id: uuid.UUID,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
) -> SourceSubscriptionItemOut:
    return await _pick(subscription_id, item_id, principal, request, db, download=True)


@router.post(
    "/subscriptions/{subscription_id}/items/{item_id}/skip",
    summary="Skip an item of a subscription",
    description="Overrides the rules for this item. An item with a download keeps it.",
    responses=_problems(401, 403, 404, 422),
)
async def skip_subscription_item(
    subscription_id: uuid.UUID,
    item_id: uuid.UUID,
    principal: SourcesManager,
    request: Request,
    db: DbSession,
) -> SourceSubscriptionItemOut:
    return await _pick(subscription_id, item_id, principal, request, db, download=False)
