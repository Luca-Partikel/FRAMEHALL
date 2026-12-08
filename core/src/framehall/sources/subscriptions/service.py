"""Subscriptions in the database, and the cycle that runs them (WP-S6).

Core asks no provider. The cycle (``sources.subscriptions``, in the worker,
with Core's database role) does the following for each subscription, under
an advisory lock so that one cycle runs at a time:

1. Checks the owner: an account that is gone, disabled or without
   ``sources.manage`` pauses the subscription (``owner_lost``, audited;
   security note SUB-1).
2. Reads its finished monitor job, the one whose id Core keeps in the
   subscription's row, as untrusted input (S9-2, SUB-3): size first, then
   strict parsing, then every id and URL with the provider's own rules and
   every text cleaned. Any fault fails the whole result.
3. A listing updates the items and decides by the rules which are wanted; a
   resolve turns the items Core asked for into downloads, through
   ``create_download`` with every check of the download path.
4. Starts the next monitor job: a listing when the check is due, otherwise
   the details of up to 20 wanted items, in the subscription's order.

Limits (SUB-6): at most :data:`MAX_OPEN_MONITORS` monitor jobs at once, at
most :data:`MAX_DOWNLOADS_PER_CYCLE` new downloads per cycle and none while
:data:`MAX_OPEN_SUBSCRIPTION_DOWNLOADS` downloads of subscriptions are
unfinished. Logs carry ids and codes only, never URLs, queries or titles
(SUB-8).
"""

from __future__ import annotations

import contextlib
import random
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Final

import structlog
from pydantic import ValidationError
from sqlalchemy import Select, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.auth.permissions import Permission, has_permission
from framehall.config import Settings
from framehall.jobs.models import WAITING_STATES, Job, JobState
from framehall.jobs.service import JobStateConflictError, cancel_job, database_now, enqueue
from framehall.metadata.text import strip_unsafe
from framehall.server.audit import record_audit_event
from framehall.sources.capabilities import Capability, RightsBasis
from framehall.sources.downloads.model import Priority
from framehall.sources.downloads.service import (
    NewDownload,
    RightsRecord,
    check_destination,
    create_download,
    request_dispatch,
)
from framehall.sources.downloads.templates import FilenameTemplate
from framehall.sources.errors import (
    CapabilityNotSupportedError,
    CheckTooSoonError,
    DestinationError,
    DownloadExistsError,
    DownloadNotPermittedError,
    FilenameTemplateError,
    SourceError,
    SubscriptionItemNotFoundError,
    SubscriptionNotFoundError,
    SubscriptionUrlError,
    SubscriptionUrlKindError,
    TooManySubscriptionsError,
)
from framehall.sources.locks import CYCLE_LOCK, CYCLE_SCHEDULE_LOCK, SUBSCRIPTIONS_LOCK
from framehall.sources.models import Availability, CollectionKind, RemoteItem, check_remote_url
from framehall.sources.provider import Provider
from framehall.sources.registry import ProviderRegistry
from framehall.sources.settings import SourcesSettings
from framehall.sources.subscriptions.jobtypes import (
    CYCLE,
    LIST_RESULT_MAX_BYTES,
    MONITOR,
    RESOLVE_BATCH,
    RESOLVE_RESULT_MAX_BYTES,
    CyclePayload,
    ListResult,
    MonitorAction,
    MonitorPayload,
    ResolveRequest,
    ResolveResult,
)
from framehall.sources.subscriptions.model import (
    KIND_CAPABILITY,
    RETRY_AFTER_FAILURE,
    UNLISTED_KEPT_FOR,
    URL_KINDS,
    Candidate,
    ImportMode,
    ItemOrder,
    ItemState,
    Rules,
    SkipReason,
    SubscriptionKind,
    dedupe_listing,
    next_check_at,
    ordered,
    reconsider,
    unavailable_until,
    wanted,
)
from framehall.sources.tables import (
    ACTIVE_STATES,
    TITLE_MAX_LENGTH,
    SourceDownload,
    SourceSubscription,
    SourceSubscriptionItem,
    item_key,
)
from framehall.sources.tasks import checked_item, error_code, read_result, single_line
from framehall.sources.tasktypes import SourceSearchTerms
from framehall.users.models import User

log = structlog.get_logger(__name__)

MAX_SUBSCRIPTIONS: Final = 200
MAX_ITEM_ROWS: Final = 5000
MAX_OPEN_MONITORS: Final = 4
MAX_DOWNLOADS_PER_CYCLE: Final = 200
MAX_OPEN_SUBSCRIPTION_DOWNLOADS: Final = 1000
CHECK_REQUEST_INTERVAL: Final = timedelta(minutes=10)
OWNER_LOST: Final = "owner_lost"


# Settings


@dataclass(frozen=True, slots=True)
class SubscriptionSettings:
    """What an administrator sets on a subscription (all of it on a change)."""

    name: str
    mode: ImportMode
    since: date | None = None
    order: ItemOrder = ItemOrder.LISTING
    interval: timedelta = timedelta(hours=6)
    max_entries: int = 1000
    destination: Path | None = None
    priority: Priority = Priority.NORMAL
    options: Mapping[str, str] = field(default_factory=dict)
    filename_template: str = "{title}"
    rights_basis: RightsBasis | None = None
    enabled: bool = True

    @property
    def rules(self) -> Rules:
        return Rules(self.mode, self.since)


@dataclass(frozen=True, slots=True)
class NewSubscription:
    provider_id: str
    kind: SubscriptionKind
    settings: SubscriptionSettings
    url: str | None = None
    search: SourceSearchTerms | None = None


def settings_of(row: SourceSubscription) -> SubscriptionSettings:
    return SubscriptionSettings(
        name=row.name,
        mode=row.import_mode,
        since=row.since,
        order=row.item_order,
        interval=timedelta(minutes=row.interval_minutes),
        max_entries=row.max_entries,
        destination=None if row.destination is None else Path(row.destination),
        priority=Priority(row.priority),
        options=dict(row.options or {}),
        filename_template=row.filename_template,
        rights_basis=row.rights_basis,
        enabled=row.enabled,
    )


def _check_names(provider_id: str, settings: SubscriptionSettings) -> None:
    """Rules, template and options, as a download would check them."""
    settings.rules  # noqa: B018 - raises ValueError for a mode without its date
    FilenameTemplate.parse(settings.filename_template)
    NewDownload(provider_id=provider_id, external_id="-", options=settings.options)


async def _check_settings(
    db: AsyncSession,
    provider_id: str,
    settings: SubscriptionSettings,
    app_settings: Settings,
    config: SourcesSettings,
) -> None:
    _check_names(provider_id, settings)
    # The destination now, so that a wrong one is refused at once; the
    # cycle checks it again for every download (IR-1, IR-10).
    await check_destination(db, app_settings, config, settings.destination)


def _apply_settings(row: SourceSubscription, settings: SubscriptionSettings) -> None:
    row.name = settings.name
    row.import_mode = settings.mode
    row.since = settings.since
    row.item_order = settings.order
    row.interval_minutes = int(settings.interval.total_seconds() // 60)
    row.max_entries = settings.max_entries
    row.destination = None if settings.destination is None else str(settings.destination)
    row.priority = int(settings.priority)
    row.options = dict(settings.options) or None
    row.filename_template = settings.filename_template


def _record_rights(
    row: SourceSubscription, basis: RightsBasis | None, user: User, now: datetime
) -> None:
    """Record a rights basis with the user and the database time (SUB-2)."""
    row.rights_basis = basis
    row.rights_recorded_by_user_id = None if basis is None else user.id
    row.rights_recorded_by_name = None if basis is None else user.username
    row.rights_recorded_at = None if basis is None else now


# Creating and changing subscriptions


def _provider_for(registry: ProviderRegistry, provider_id: str, kind: SubscriptionKind) -> Provider:
    provider = registry.get(provider_id)
    capabilities = provider.info.capabilities
    for capability in (Capability.MONITOR, KIND_CAPABILITY[kind]):
        if capability not in capabilities:
            raise CapabilityNotSupportedError(provider_id, capability)
    return provider


async def create_subscription(
    db: AsyncSession,
    registry: ProviderRegistry,
    app_settings: Settings,
    config: SourcesSettings,
    new: NewSubscription,
    *,
    user: User,
) -> SourceSubscription:
    """Check and store a subscription; its first check starts in the next cycle.

    The URL is checked here with the providers' URL rules, without DNS
    (SUB-7); the downloader checks it again before every listing.
    """
    await db.execute(select(func.pg_advisory_xact_lock(SUBSCRIPTIONS_LOCK)))
    count = await db.scalar(select(func.count()).select_from(SourceSubscription)) or 0
    if count >= MAX_SUBSCRIPTIONS:
        raise TooManySubscriptionsError(MAX_SUBSCRIPTIONS)
    _provider_for(registry, new.provider_id, new.kind)
    url = None
    if new.kind in URL_KINDS:
        if new.url is None:
            msg = "playlists and channels need a URL"
            raise ValueError(msg)
        provider, validated = registry.find_for_url(new.url)
        if provider.info.id != new.provider_id:
            raise SubscriptionUrlError(new.provider_id)
        if provider.collection_kind(validated) != CollectionKind(new.kind.value):
            raise SubscriptionUrlKindError(new.kind.value)
        url = validated.url
    elif new.search is None:
        msg = "a search subscription needs a query"
        raise ValueError(msg)
    await _check_settings(db, new.provider_id, new.settings, app_settings, config)
    now = await database_now(db)
    row = SourceSubscription(
        provider_id=new.provider_id,
        kind=new.kind,
        url=url,
        search=None if new.search is None else new.search.model_dump(mode="json"),
        enabled=new.settings.enabled,
        user_id=user.id,
        created_at=now,
        updated_at=now,
        next_check_at=now,
    )
    _apply_settings(row, new.settings)
    _record_rights(row, new.settings.rights_basis, user, now)
    db.add(row)
    await db.flush()
    if row.enabled:
        await schedule_cycle(db)
    log.info(
        "source_subscription_created",
        subscription_id=str(row.id),
        provider=row.provider_id,
        kind=row.kind,
    )
    return row


async def update_subscription(
    db: AsyncSession,
    app_settings: Settings,
    config: SourcesSettings,
    row: SourceSubscription,
    settings: SubscriptionSettings,
    *,
    user: User,
    record_rights: bool,
) -> None:
    """Change a subscription. With ``record_rights`` the rights basis in
    ``settings`` is recorded anew for ``user`` (``None`` removes it).

    A new mode or date applies to the items already seen, except those with
    a download or skipped. Enabling it again clears a pause and checks soon.
    """
    await _check_settings(db, row.provider_id, settings, app_settings, config)
    now = await database_now(db)
    rules_changed = (settings.mode, settings.since) != (row.import_mode, row.since)
    interval = int(settings.interval.total_seconds() // 60)
    if interval < row.interval_minutes:
        row.next_check_at = min(row.next_check_at, now + settings.interval)
    _apply_settings(row, settings)
    if record_rights:
        _record_rights(row, settings.rights_basis, user, now)
    if settings.enabled and not row.enabled:
        row.paused_reason = None
        row.next_check_at = min(row.next_check_at, now)
    row.enabled = settings.enabled
    row.updated_at = now
    if rules_changed:
        await _reconsider_items(db, row)
    await db.flush()
    if row.enabled:
        await schedule_cycle(db)


async def _reconsider_items(db: AsyncSession, row: SourceSubscription) -> None:
    rules = Rules(row.import_mode, row.since)
    items = await db.scalars(
        select(SourceSubscriptionItem).where(
            SourceSubscriptionItem.subscription_id == row.id,
            SourceSubscriptionItem.state.in_(
                (ItemState.SEEN, ItemState.WANTED, ItemState.UNAVAILABLE)
            ),
        )
    )
    for item in items:
        wants = wanted(
            rules,
            picked=item.picked,
            published_at=item.published_at,
            first_check=item.first_check,
        )
        item.state = reconsider(item.state, wants=wants)
        if item.state is ItemState.SEEN:
            item.retry_at = None


async def delete_subscription(db: AsyncSession, row: SourceSubscription) -> None:
    """Remove a subscription and its item rows; downloads and files stay."""
    if row.job_id is not None:
        with contextlib.suppress(JobStateConflictError):
            await cancel_job(db, row.job_id)
    await db.delete(row)
    await db.flush()


async def request_check(db: AsyncSession, row: SourceSubscription) -> None:
    """Check soon: at most once every :data:`CHECK_REQUEST_INTERVAL` (SUB-7)."""
    now = await database_now(db)
    if row.check_requested_at is not None:
        wait = row.check_requested_at + CHECK_REQUEST_INTERVAL - now
        if wait > timedelta(0):
            raise CheckTooSoonError(max(1, int(wait.total_seconds()) + 1))
    row.check_requested_at = now
    row.next_check_at = now
    await db.flush()
    if row.enabled:
        await schedule_cycle(db)


async def pick_item(
    db: AsyncSession, row: SourceSubscription, item_id: uuid.UUID, *, download: bool
) -> SourceSubscriptionItem:
    """The administrator picks an item for download or skips it."""
    item = await db.get(SourceSubscriptionItem, item_id, with_for_update=True)
    if item is None or item.subscription_id != row.id:
        raise SubscriptionItemNotFoundError
    if item.state is ItemState.QUEUED:
        return item
    item.picked = download
    if download:
        item.state = ItemState.WANTED
        item.skip_reason = None
        item.detail = None
        item.unavailable_since = None
        item.retry_at = None
    else:
        # A resolve that is under way still answers for it; the answer is
        # then ignored, because the item is no longer wanted.
        _skip(item, SkipReason.SKIPPED_BY_ADMIN, None)
    await db.flush()
    if row.enabled and download:
        await schedule_cycle(db)
    return item


# Reading


def visible(
    query: Select[tuple[SourceSubscription]], *, user_id: uuid.UUID | None
) -> Select[tuple[SourceSubscription]]:
    """Administrators (``user_id`` None) see every subscription, others their own."""
    if user_id is None:
        return query
    return query.where(SourceSubscription.user_id == user_id)


async def get_subscription(
    db: AsyncSession,
    subscription_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    for_update: bool = False,
) -> SourceSubscription:
    row = await db.get(
        SourceSubscription,
        subscription_id,
        with_for_update=for_update or None,
        populate_existing=for_update,
    )
    if row is None or (user_id is not None and row.user_id != user_id):
        raise SubscriptionNotFoundError
    return row


async def list_subscriptions(
    db: AsyncSession, *, user_id: uuid.UUID | None, limit: int, before: uuid.UUID | None
) -> list[SourceSubscription]:
    query = visible(select(SourceSubscription), user_id=user_id)
    if before is not None:
        query = query.where(SourceSubscription.id < before)
    return list(await db.scalars(query.order_by(SourceSubscription.id.desc()).limit(limit)))


async def list_items(
    db: AsyncSession,
    row: SourceSubscription,
    *,
    states: Sequence[ItemState] | None,
    limit: int,
    before: uuid.UUID | None,
) -> list[SourceSubscriptionItem]:
    query = select(SourceSubscriptionItem).where(SourceSubscriptionItem.subscription_id == row.id)
    if states:
        query = query.where(SourceSubscriptionItem.state.in_(states))
    if before is not None:
        query = query.where(SourceSubscriptionItem.id < before)
    return list(await db.scalars(query.order_by(SourceSubscriptionItem.id.desc()).limit(limit)))


async def item_counts(db: AsyncSession, row: SourceSubscription) -> dict[ItemState, int]:
    result = await db.execute(
        select(SourceSubscriptionItem.state, func.count())
        .where(SourceSubscriptionItem.subscription_id == row.id)
        .group_by(SourceSubscriptionItem.state)
    )
    return {state: count for state, count in result}


# The cycle


async def schedule_cycle(db: AsyncSession, *, delay: timedelta | None = None) -> None:
    """Keep one waiting cycle job while any subscription is enabled or has a job."""
    active = await db.scalar(
        select(func.count())
        .select_from(SourceSubscription)
        .where(SourceSubscription.enabled | SourceSubscription.job_action.is_not(None))
    )
    if not active:
        return
    await db.execute(select(func.pg_advisory_xact_lock(CYCLE_SCHEDULE_LOCK)))
    # Only rows on the cycle's own queue count: the downloader's role may
    # write job rows on the sources queue, and a forged cycle row there
    # must not stop the real one (security note PJ-1, SUB-4).
    waiting = await db.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.type == CYCLE.name,
            Job.queue == CYCLE.queue,
            Job.state.in_(WAITING_STATES),
        )
    )
    if not waiting:
        await enqueue(db, CYCLE, CyclePayload(), delay=delay)


@dataclass(slots=True)
class _Budget:
    """How many downloads the cycle may still create (SUB-6)."""

    downloads: int
    monitors: int


@dataclass(frozen=True, slots=True)
class CycleReport:
    checked: int = 0
    resolved: int = 0
    created: int = 0
    paused: int = 0
    started: int = 0


@dataclass(slots=True)
class _Counts:
    checked: int = 0
    resolved: int = 0
    created: int = 0
    paused: int = 0
    started: int = 0


async def _open_subscription_downloads(db: AsyncSession) -> int:
    """Unfinished downloads of subscriptions, counted from Core's own rows."""
    count = await db.scalar(
        select(func.count())
        .select_from(SourceSubscriptionItem)
        .join(SourceDownload, SourceDownload.id == SourceSubscriptionItem.download_id)
        .where(SourceDownload.state.in_(ACTIVE_STATES))
    )
    return count or 0


async def run_cycle(
    db: AsyncSession,
    registry: ProviderRegistry,
    app_settings: Settings,
    config: SourcesSettings,
) -> CycleReport:
    """One cycle over every subscription (see the module's description)."""
    await db.execute(select(func.pg_advisory_xact_lock(CYCLE_LOCK)))
    now = await database_now(db)
    rows = list(
        await db.scalars(
            select(SourceSubscription)
            .where(SourceSubscription.enabled | SourceSubscription.job_action.is_not(None))
            .order_by(SourceSubscription.next_check_at, SourceSubscription.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    job_states = await _job_states(db, rows)
    open_monitors = sum(
        1
        for row in rows
        if row.job_id is not None
        and (state := job_states.get(row.job_id)) is not None
        and not state.is_final
    )
    room = MAX_OPEN_SUBSCRIPTION_DOWNLOADS - await _open_subscription_downloads(db)
    budget = _Budget(
        downloads=max(0, min(MAX_DOWNLOADS_PER_CYCLE, room)),
        monitors=max(0, MAX_OPEN_MONITORS - open_monitors),
    )
    allowed = budget.downloads
    counts = _Counts()
    for row in rows:
        if row.enabled and not await _owner_may_run(db, row):
            _pause(db, row, OWNER_LOST, now)
            counts.paused += 1
        if row.job_action is not None:
            state = None if row.job_id is None else job_states.get(row.job_id)
            if state is not None and not state.is_final:
                continue
            collected = await _collect(db, registry, app_settings, config, row, state, now, budget)
            if collected is MonitorAction.LIST:
                counts.checked += 1
            elif collected is MonitorAction.RESOLVE:
                counts.resolved += 1
            else:
                continue  # a resolve that waits for room for its downloads
        if row.enabled and budget.monitors > 0 and await _start_next(db, row, now, budget):
            budget.monitors -= 1
            counts.started += 1
    counts.created = allowed - budget.downloads
    if counts.created:
        # The downloader starts them: the cycle may not change downloads (WR-5).
        await request_dispatch(db)
    await db.flush()
    report = CycleReport(
        checked=counts.checked,
        resolved=counts.resolved,
        created=counts.created,
        paused=counts.paused,
        started=counts.started,
    )
    if report != CycleReport():
        log.info(
            "source_subscriptions_cycle",
            checked=report.checked,
            resolved=report.resolved,
            created=report.created,
            paused=report.paused,
            started=report.started,
        )
    return report


async def _job_states(
    db: AsyncSession, rows: Sequence[SourceSubscription]
) -> dict[uuid.UUID, JobState]:
    job_ids = [row.job_id for row in rows if row.job_id is not None]
    if not job_ids:
        return {}
    result = await db.execute(select(Job.id, Job.state).where(Job.id.in_(job_ids)))
    return {job_id: state for job_id, state in result}


async def _owner_may_run(db: AsyncSession, row: SourceSubscription) -> bool:
    """SUB-1: the owner still exists, is active and holds ``sources.manage``.

    Reads only the columns the cycle's database role may read (Security
    CONT-06): the role and whether the account is disabled.
    """
    owner = (
        await db.execute(select(User.role, User.disabled_at).where(User.id == row.user_id))
    ).first()
    return (
        owner is not None
        and owner.disabled_at is None
        and has_permission(owner.role, Permission.SOURCES_MANAGE)
    )


def _pause(db: AsyncSession, row: SourceSubscription, reason: str, now: datetime) -> None:
    row.enabled = False
    row.paused_reason = reason
    row.updated_at = now
    record_audit_event(
        db,
        "source.subscription.paused",
        target_type="source_subscription",
        target_id=row.id,
        details={"reason": reason, "provider": row.provider_id},
    )
    log.warning("source_subscription_paused", subscription_id=str(row.id), reason=reason)


def _failed(row: SourceSubscription, code: str, now: datetime) -> None:
    row.failures += 1
    row.last_error = code
    row.next_check_at = next_check_at(
        now,
        timedelta(minutes=row.interval_minutes),
        failures=row.failures,
        jitter=random.random(),  # noqa: S311 - spreading checks, not security
    )
    log.warning("source_subscription_check_failed", subscription_id=str(row.id), code=code)


async def _collect(
    db: AsyncSession,
    registry: ProviderRegistry,
    app_settings: Settings,
    config: SourcesSettings,
    row: SourceSubscription,
    state: JobState | None,
    now: datetime,
    budget: _Budget,
) -> MonitorAction | None:
    """Use a finished monitor job and forget it; ``None`` leaves it for later."""
    action = row.job_action
    job_id = row.job_id
    if (
        action is MonitorAction.RESOLVE
        and row.enabled
        and state is JobState.SUCCEEDED
        and (budget.downloads < RESOLVE_BATCH)
    ):
        return None
    row.job_id = None
    row.job_action = None
    requested = (
        await _requested(db, row, job_id)
        if action is MonitorAction.RESOLVE and job_id is not None
        else []
    )
    if not row.enabled:
        _release(requested, retry_at=None)
        return action
    code: str | None
    if job_id is None or state is None:
        code = "check_lost"
    elif state is not JobState.SUCCEEDED:
        job = await db.get(Job, job_id)
        code = error_code(None if job is None else job.error)
    elif action is MonitorAction.LIST:
        code = await _apply_listing(db, registry, row, job_id, now)
    else:
        code = await _apply_resolve(
            db, registry, app_settings, config, row, job_id, requested, now, budget
        )
    if code is None:
        return action
    if action is MonitorAction.LIST:
        _failed(row, code, now)
    else:
        _release(requested, retry_at=now + RETRY_AFTER_FAILURE)
        row.last_error = code
        log.warning("source_subscription_resolve_failed", subscription_id=str(row.id), code=code)
    return action


async def _requested(
    db: AsyncSession, row: SourceSubscription, job_id: uuid.UUID
) -> list[SourceSubscriptionItem]:
    """The items Core asked the resolve job for (Core's own record, SUB-3)."""
    return list(
        await db.scalars(
            select(SourceSubscriptionItem)
            .where(
                SourceSubscriptionItem.subscription_id == row.id,
                SourceSubscriptionItem.resolve_job_id == job_id,
            )
            .with_for_update()
        )
    )


def _release(items: Sequence[SourceSubscriptionItem], *, retry_at: datetime | None) -> None:
    for item in items:
        item.resolve_job_id = None
        if item.state in (ItemState.WANTED, ItemState.UNAVAILABLE):
            item.retry_at = retry_at


# Listings


def _clean_title(value: str | None) -> str | None:
    if value is None:
        return None
    return single_line(value)[:TITLE_MAX_LENGTH] or None


def _checked_entry(
    registry: ProviderRegistry,
    provider: Provider,
    row: SourceSubscription,
    external_id: str,
    url: str,
) -> str:
    """The entry's URL after the provider's own rules (SUB-3); raises ``ValueError``."""
    if strip_unsafe(external_id) != external_id or not provider.valid_external_id(external_id):
        msg = "an entry has an id the provider does not use"
        raise ValueError(msg)
    if row.kind in URL_KINDS:
        try:
            owner, validated = registry.find_for_url(url)
        except SourceError:
            msg = "an entry's URL is refused"
            raise ValueError(msg) from None
        if owner.info.id != row.provider_id:
            msg = "an entry's URL belongs to another provider"
            raise ValueError(msg)
        if not provider.is_item_url(validated, external_id):
            msg = "an entry's URL is not the link of that entry"
            raise ValueError(msg)
        return validated.url
    check_remote_url(url)
    return url


async def _apply_listing(
    db: AsyncSession,
    registry: ProviderRegistry,
    row: SourceSubscription,
    job_id: uuid.UUID,
    now: datetime,
) -> str | None:
    """Update the items from a finished listing; an error code if the result is refused."""
    try:
        provider = registry.get(row.provider_id)
    except SourceError as error:
        return error.code
    raw = await read_result(db, job_id, max_bytes=LIST_RESULT_MAX_BYTES)
    if raw is None:
        return "result_too_large"
    try:
        result = ListResult.model_validate_json(raw, strict=True)
        if len(result.entries) > row.max_entries:
            # More than Core asked for (security note SC-5). After a change
            # of max_entries during a check, the next check asks again.
            msg = "the listing is longer than asked for"
            raise ValueError(msg)
        entries = [
            (
                position,
                entry,
                _checked_entry(registry, provider, row, entry.external_id, entry.url),
            )
            for position, entry in dedupe_listing(result.entries, key=lambda e: e.external_id)
        ]
    except (ValidationError, ValueError):
        log.warning("source_subscription_result_invalid", subscription_id=str(row.id))
        return "result_invalid"
    row.checks += 1
    row.failures = 0
    row.last_error = None
    row.last_checked_at = now
    row.title = _clean_title(result.title)
    row.next_check_at = next_check_at(
        now,
        timedelta(minutes=row.interval_minutes),
        failures=0,
        jitter=random.random(),  # noqa: S311 - spreading checks, not security
    )
    existing = {
        item.item_key: item
        for item in await db.scalars(
            select(SourceSubscriptionItem)
            .where(SourceSubscriptionItem.subscription_id == row.id)
            .with_for_update()
        )
    }
    rules = Rules(row.import_mode, row.since)
    listed: set[str] = set()
    for position, entry, url in entries:
        key = item_key(entry.external_id)
        listed.add(key)
        item = existing.get(key)
        if item is None:
            wants = rules.wants(published_at=entry.published_at, first_check=row.checks)
            item = SourceSubscriptionItem(
                subscription_id=row.id,
                external_id=entry.external_id,
                item_key=key,
                first_check=row.checks,
                first_seen_at=now,
                state=ItemState.WANTED if wants else ItemState.SEEN,
            )
            db.add(item)
            existing[key] = item
        item.url = url
        item.title = _clean_title(entry.title)
        item.published_at = entry.published_at
        item.position = position
        item.listed = True
        item.last_seen_at = now
    if not result.truncated:
        for key, item in existing.items():
            if key not in listed:
                item.listed = False
    await db.flush()
    await _prune(db, row, now)
    return None


async def _prune(db: AsyncSession, row: SourceSubscription, now: datetime) -> None:
    """Drop rows of items never downloaded that left the listing long ago, and
    the oldest unlisted ones beyond :data:`MAX_ITEM_ROWS`."""
    removable = (
        SourceSubscriptionItem.subscription_id == row.id,
        SourceSubscriptionItem.listed.is_(False),
        SourceSubscriptionItem.download_id.is_(None),
        SourceSubscriptionItem.resolve_job_id.is_(None),
    )
    await db.execute(
        delete(SourceSubscriptionItem).where(
            *removable, SourceSubscriptionItem.last_seen_at < now - UNLISTED_KEPT_FOR
        )
    )
    total = await db.scalar(
        select(func.count())
        .select_from(SourceSubscriptionItem)
        .where(SourceSubscriptionItem.subscription_id == row.id)
    )
    excess = (total or 0) - MAX_ITEM_ROWS
    if excess > 0:
        oldest = (
            select(SourceSubscriptionItem.id)
            .where(*removable)
            .order_by(SourceSubscriptionItem.last_seen_at)
            .limit(excess)
        )
        await db.execute(
            delete(SourceSubscriptionItem).where(SourceSubscriptionItem.id.in_(oldest))
        )


# Resolves and downloads


async def _apply_resolve(
    db: AsyncSession,
    registry: ProviderRegistry,
    app_settings: Settings,
    config: SourcesSettings,
    row: SourceSubscription,
    job_id: uuid.UUID,
    requested: list[SourceSubscriptionItem],
    now: datetime,
    budget: _Budget,
) -> str | None:
    """Create downloads from a finished resolve; an error code if it is refused."""
    try:
        provider = registry.get(row.provider_id)
    except SourceError as error:
        return error.code
    raw = await read_result(db, job_id, max_bytes=RESOLVE_RESULT_MAX_BYTES)
    if raw is None:
        return "result_too_large"
    by_id = {item.external_id: item for item in requested}
    try:
        result = ResolveResult.model_validate_json(raw, strict=True)
        found: dict[str, RemoteItem] = {}
        for data in result.items:
            item = checked_item(row.provider_id, data)
            if item.external_id not in by_id or item.external_id in found:
                msg = "the result names an item Core did not ask for"
                raise ValueError(msg)
            if not provider.valid_external_id(item.external_id):
                msg = "an item has an id the provider does not use"
                raise ValueError(msg)
            found[item.external_id] = item
        failures: dict[str, str] = {}
        for failure in result.failures:
            if failure.external_id not in by_id or failure.external_id in found:
                msg = "the result names an item Core did not ask for"
                raise ValueError(msg)
            failures[failure.external_id] = failure.code
    except (ValidationError, ValueError):
        log.warning("source_subscription_result_invalid", subscription_id=str(row.id))
        return "result_invalid"
    rules = Rules(row.import_mode, row.since)
    next_try = max(row.next_check_at, now + RETRY_AFTER_FAILURE)
    candidates: list[Candidate[tuple[SourceSubscriptionItem, RemoteItem]]] = []
    for subscribed in requested:
        subscribed.resolve_job_id = None
        if subscribed.state not in (ItemState.WANTED, ItemState.UNAVAILABLE) or not wanted(
            rules,
            picked=subscribed.picked,
            published_at=subscribed.published_at,
            first_check=subscribed.first_check,
        ):
            continue
        resolved = found.get(subscribed.external_id)
        if resolved is None:
            _unavailable(
                subscribed,
                failures.get(subscribed.external_id, "not_resolved"),
                now,
                None,
                next_try,
            )
            continue
        if resolved.availability is not Availability.AVAILABLE or (
            resolved.available_from is not None and resolved.available_from > now
        ):
            code = (
                resolved.availability.value
                if resolved.availability is not Availability.AVAILABLE
                else "not_yet_available"
            )
            _unavailable(subscribed, code, now, resolved.available_from, next_try)
            continue
        candidates.append(
            Candidate((subscribed, resolved), subscribed.position, subscribed.published_at)
        )
    for subscribed, resolved in ordered(candidates, row.item_order):
        if budget.downloads <= 0:
            subscribed.retry_at = None
            continue
        refused = await _download(
            db, registry, app_settings, config, row, subscribed, resolved, now
        )
        if refused is not None:
            # SUB-5: a destination that cannot be used is the subscription's
            # error until its next check, not a retry every minute: also for
            # an item that was unavailable before (security note SC-2).
            for candidate in candidates:
                waiting, _ = candidate.value
                if waiting.state in (ItemState.WANTED, ItemState.UNAVAILABLE):
                    waiting.retry_at = next_try
            row.last_error = refused
            log.warning(
                "source_subscription_destination_refused", subscription_id=str(row.id), code=refused
            )
            return None
        if subscribed.state is ItemState.QUEUED:
            budget.downloads -= 1
    row.last_error = None
    return None


def _unavailable(
    item: SourceSubscriptionItem,
    code: str,
    now: datetime,
    available_from: datetime | None,
    next_try: datetime,
) -> None:
    item.unavailable_since = item.unavailable_since or now
    until = unavailable_until(
        now, unavailable_since=item.unavailable_since, available_from=available_from
    )
    if until is None:
        item.state = ItemState.SKIPPED
        item.skip_reason = SkipReason.GONE
        item.detail = code
        item.retry_at = None
        return
    item.state = ItemState.UNAVAILABLE
    item.detail = code
    item.retry_at = (
        available_from
        if available_from is not None and available_from > now
        else min(next_try, until)
    )


async def _download(
    db: AsyncSession,
    registry: ProviderRegistry,
    app_settings: Settings,
    config: SourcesSettings,
    row: SourceSubscription,
    subscribed: SourceSubscriptionItem,
    item: RemoteItem,
    now: datetime,
) -> str | None:
    """Create the item's download; an error code that stops the subscription's
    downloads for now (its destination), ``None`` otherwise."""
    request = NewDownload(
        provider_id=row.provider_id,
        external_id=item.external_id,
        destination=None if row.destination is None else Path(row.destination),
        priority=Priority(row.priority),
        rights_basis=row.rights_basis,
        options=dict(row.options or {}),
        filename_template=row.filename_template,
    )
    rights = None
    if row.rights_basis is not None and row.rights_recorded_at is not None:
        rights = RightsRecord(
            basis=row.rights_basis,
            user_id=row.rights_recorded_by_user_id,
            name=row.rights_recorded_by_name,
            at=row.rights_recorded_at,
        )
    try:
        async with db.begin_nested():
            download = await create_download(
                db,
                registry,
                app_settings,
                config,
                request,
                user_id=row.user_id,
                item=item,
                rights=rights,
                subscription_id=row.id,
                index=subscribed.position,
                start=False,
            )
    except DestinationError as error:
        return f"destination_{error.reason}"[:64]
    except DownloadNotPermittedError as error:
        _skip(subscribed, SkipReason.NOT_PERMITTED, error.reason)
        return None
    except DownloadExistsError:
        _skip(subscribed, SkipReason.DOWNLOAD_EXISTS, None)
        return None
    except (FilenameTemplateError, ValueError):
        _skip(subscribed, SkipReason.INVALID_NAME, None)
        return None
    subscribed.state = ItemState.QUEUED
    subscribed.download_id = download.id
    subscribed.queued_at = now
    subscribed.retry_at = None
    subscribed.detail = None
    record_audit_event(
        db,
        "source.download.created",
        actor_user_id=row.user_id,
        target_type="source_download",
        target_id=download.id,
        details={
            "provider": download.provider_id,
            "rights_basis": None if download.rights_basis is None else download.rights_basis.value,
            "imported": download.library_id is not None,
            "subscription_id": str(row.id),
        },
    )
    return None


def _skip(item: SourceSubscriptionItem, reason: SkipReason, detail: str | None) -> None:
    item.state = ItemState.SKIPPED
    item.skip_reason = reason
    item.detail = None if detail is None else detail[:64]
    item.retry_at = None


# Starting monitor jobs


async def _start_next(
    db: AsyncSession,
    row: SourceSubscription,
    now: datetime,
    budget: _Budget,
) -> bool:
    """Start a listing when the check is due, else a resolve of waiting items."""
    if row.job_action is not None:
        return False
    if row.next_check_at <= now:
        payload = MonitorPayload(
            subscription_id=row.id,
            action=MonitorAction.LIST,
            provider_id=row.provider_id,
            kind=row.kind,
            url=row.url,
            search=None if row.search is None else SourceSearchTerms.model_validate(row.search),
            max_entries=row.max_entries,
        )
        await _enqueue(db, row, payload)
        return True
    if budget.downloads < RESOLVE_BATCH:
        return False
    waiting = list(
        await db.scalars(
            select(SourceSubscriptionItem)
            .where(
                SourceSubscriptionItem.subscription_id == row.id,
                SourceSubscriptionItem.resolve_job_id.is_(None),
                SourceSubscriptionItem.state.in_((ItemState.WANTED, ItemState.UNAVAILABLE)),
                (SourceSubscriptionItem.retry_at.is_(None))
                | (SourceSubscriptionItem.retry_at <= now),
            )
            .with_for_update()
        )
    )
    if not waiting:
        return False
    batch = ordered(
        (Candidate(item, item.position, item.published_at) for item in waiting), row.item_order
    )[:RESOLVE_BATCH]
    payload = MonitorPayload(
        subscription_id=row.id,
        action=MonitorAction.RESOLVE,
        provider_id=row.provider_id,
        kind=row.kind,
        items=[
            ResolveRequest(
                external_id=item.external_id, url=item.url if row.kind in URL_KINDS else None
            )
            for item in batch
        ],
    )
    job = await _enqueue(db, row, payload)
    for item in batch:
        item.resolve_job_id = job.id
    return True


async def _enqueue(db: AsyncSession, row: SourceSubscription, payload: MonitorPayload) -> Job:
    """Queue a monitor job and record it in the subscription's row, in one
    transaction: Core reads only the job it recorded (SUB-3).

    The job names no creator: the cycle's database role may not set one
    (Security WR-1), and the subscription's row says whose it is.
    """
    job = await enqueue(db, MONITOR, payload)
    row.job_id = job.id
    row.job_action = payload.action
    return job
