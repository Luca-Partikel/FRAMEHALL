"""Downloads in the database: create, pause, resume, cancel, retry and start them.

Like ``framehall.jobs.service``, these functions work in the caller's session
and never commit, so a download and the jobs it starts are written in one
transaction. Call ``framehall.jobs.wake_workers`` after the commit.

Starting downloads (``dispatch``) runs the approved scheduler
(``scheduler.plan``: priorities, global and per-provider limits, free space,
one attempt per target) under a transaction-level advisory lock, so two
dispatches never start the same download. It runs after every change that
can free or need a slot, and in the ``sources.tick`` job for retries that
come due and for attempts whose worker died.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import stat
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Final

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.config import Settings
from framehall.jobs.models import WAITING_STATES, Job, JobState
from framehall.jobs.service import JobStateConflictError, cancel_job, database_now, enqueue
from framehall.library import service as library_service
from framehall.library.models import Library
from framehall.library.roots import overlaps
from framehall.library.service import ImportRootError, import_library
from framehall.sources.capabilities import Capability, RightsBasis
from framehall.sources.downloads.jobtypes import (
    CLEANUP,
    DOWNLOAD,
    TICK,
    DownloadPayload,
    TickPayload,
    attempt_key,
    cleanup_key,
)
from framehall.sources.downloads.model import Download, DownloadState, Priority
from framehall.sources.downloads.retry import DownloadFailure
from framehall.sources.downloads.scheduler import SchedulePlan, plan
from framehall.sources.downloads.storage import StorageStatus, read_storage
from framehall.sources.downloads.templates import DEFAULT_TEMPLATE, FilenameTemplate, TemplateValues
from framehall.sources.downloads.workdir import RootIdentity
from framehall.sources.errors import (
    CapabilityNotSupportedError,
    DestinationError,
    DownloadExistsError,
    DownloadNotFoundError,
    DownloadNotPermittedError,
)
from framehall.sources.locks import DISPATCH_LOCK
from framehall.sources.models import RemoteItem
from framehall.sources.providers.local_directory import LocalDirectoryProvider
from framehall.sources.registry import ProviderRegistry
from framehall.sources.settings import SourcesSettings
from framehall.sources.tables import (
    ACTIVE_STATES,
    CODE_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    SourceDownload,
    SourceImportRoot,
    target_key,
)
from framehall.users.models import User

log = structlog.get_logger(__name__)

TICK_INTERVAL: Final = timedelta(seconds=60)
MIN_TICK_DELAY: Final = timedelta(seconds=1)
MAX_OPTIONS: Final = 8
_CODE_CHARACTERS: Final = re.compile(r"[^a-z0-9_]+")
OPTION_MAX_LENGTH: Final = 64
# The library service's reasons (``ImportRootError``) as destination reasons.
_IMPORT_ROOT_REASONS: Final = {
    "outside_media_roots": "not_in_media_root",
    "media_root": "not_in_media_root",
    "link": "unsafe_path",
    "not_a_library_root": "no_library",
    "overlapping_root": "overlaps_library",
}

type StorageReader = Callable[[Path], StorageStatus | None]


def _storage(root: Path) -> StorageStatus | None:
    """Free space of a destination, or ``None`` where it is not mounted
    (the API process): the attempt checks again on the worker."""
    try:
        return read_storage(root)
    except OSError:
        return None


# Rows and domain records


def to_download(row: SourceDownload) -> Download:
    failure = None
    if row.failure_code is not None:
        failure = DownloadFailure(
            code=row.failure_code,
            reason=row.failure_reason,
            retryable=bool(row.failure_retryable),
        )
    return Download(
        id=str(row.id),
        provider_id=row.provider_id,
        external_id=row.external_id,
        destination_id=row.destination_root,
        created_at=row.created_at,
        priority=Priority(row.priority),
        state=DownloadState(row.state),
        attempts=row.attempts,
        failures=row.failures,
        expected_bytes=row.expected_bytes,
        bytes_done=row.bytes_done,
        bytes_total=row.bytes_total,
        started_at=row.started_at,
        deadline_at=row.deadline_at,
        next_attempt_at=row.next_attempt_at,
        finished_at=row.finished_at,
        last_failure=failure,
    )


def apply(row: SourceDownload, download: Download) -> None:
    """Copy the changeable fields of ``download`` onto its row."""
    row.state = download.state
    row.priority = int(download.priority)
    row.attempts = download.attempts
    row.failures = download.failures
    row.bytes_done = download.bytes_done
    row.bytes_total = download.bytes_total
    row.started_at = download.started_at
    row.deadline_at = download.deadline_at
    row.next_attempt_at = download.next_attempt_at
    row.finished_at = download.finished_at
    failure = download.last_failure
    row.failure_code = None if failure is None else clean_code(failure.code)
    row.failure_reason = None if failure is None else clean_reason(failure.reason)
    row.failure_retryable = None if failure is None else failure.retryable


def clean_code(text: str) -> str:
    """A stored error code: lower-case letters, digits and ``_``, bounded (DJ-3)."""
    return _CODE_CHARACTERS.sub("_", text.lower())[:CODE_MAX_LENGTH] or "unknown"


def clean_reason(text: str | None) -> str | None:
    """Failure reasons are codes too, never server text, URLs or paths (DJ-3)."""
    return None if text is None else clean_code(text)


# Destinations


@dataclass(frozen=True, slots=True)
class Destination:
    """Where a download goes: the downloads folder, or an import root of a library."""

    root: Path
    library_id: uuid.UUID | None


def _normalise(path: Path) -> Path:
    return Path(os.path.normpath(path))


def configured_roots(settings: Settings, config: SourcesSettings) -> list[Path]:
    """The downloads folder first, then the import roots, as configured.

    Paths are compared as configured (normalised, not resolved), because the
    API process does not mount the downloads folder. The worker refuses a
    root that does not resolve to itself (a link), see ``workdir.open_root``.
    """
    roots = [_normalise(config.downloads_directory(settings))]
    roots.extend(_normalise(root) for root in config.import_roots)
    return roots


async def check_import_root(
    db: AsyncSession, settings: Settings, config: SourcesSettings, root: Path
) -> uuid.UUID:
    """The library of an import root, after the checks of security note IR-1.

    An import root is exactly the root of one library, a real folder inside
    a media root (never the media root itself), and overlaps no other
    library's root and none of FRAMEHALL's own folders (the library
    service's ``import_library``, plus the Source Manager's folders).
    Checked when a download is created and again at every attempt; the
    library row stays locked until the transaction ends.
    """
    own_folders = [config.downloads_directory(settings), config.state_directory(settings)]
    if any(overlaps(root, _normalise(folder)) for folder in own_folders):
        raise DestinationError("protected_folder")
    try:
        library = await import_library(db, settings, root)
    except ImportRootError as error:
        raise DestinationError(_IMPORT_ROOT_REASONS.get(error.reason, "no_library")) from None
    return library.id


def observe_import_root(root: Path) -> RootIdentity:
    """Device and inode of an import root as this process sees it (IR-10).

    Meant for Core, which mounts the media root read-only and so sees a link
    put in the import root's place, where Docker would follow it when it
    mounts the root into the downloader. The root must be a real folder all
    the way (no link in any component) owned by this process's user, which
    is the downloader's user.
    """
    try:
        if Path(os.path.realpath(root)) != root:
            raise DestinationError("unsafe_path")
        info = os.lstat(root)
    except FileNotFoundError:
        raise DestinationError("unavailable") from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise DestinationError("unsafe_path")
    return info.st_dev, info.st_ino


async def record_import_root(db: AsyncSession, root: Path) -> None:
    """Record what Core sees at an import root, for the downloader to compare (IR-10)."""
    device, inode = await asyncio.to_thread(observe_import_root, root)
    statement = insert(SourceImportRoot).values(path=str(root), device=device, inode=inode)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[SourceImportRoot.path],
            set_={"device": device, "inode": inode, "recorded_at": func.now()},
        )
    )


async def import_root_identity(db: AsyncSession, root: Path) -> RootIdentity:
    """The identity Core recorded for an import root; without one nothing is imported."""
    row = await db.get(SourceImportRoot, str(root), populate_existing=True)
    if row is None:
        raise DestinationError("import_root_changed")
    return int(row.device), int(row.inode)


async def check_destination(
    db: AsyncSession, settings: Settings, config: SourcesSettings, requested: Path | None
) -> Destination:
    """Check a requested destination: ``None`` is the downloads folder; anything
    else must be a configured import root (IR-1, IR-2), whose identity is
    recorded for the downloader (IR-10). Runs in Core, never in the downloader."""
    roots = configured_roots(settings, config)
    if requested is None:
        return Destination(root=roots[0], library_id=None)
    if not requested.is_absolute():
        raise DestinationError("not_configured")
    root = _normalise(requested)
    if root not in roots[1:]:
        raise DestinationError("not_configured")
    library_id = await check_import_root(db, settings, config, root)
    await record_import_root(db, root)
    return Destination(root=root, library_id=library_id)


# Creating downloads


@dataclass(frozen=True, slots=True)
class NewDownload:
    """A download request, by URL or by provider and item id.

    ``rights_basis`` is what the administrator records as the reason a copy
    may be stored (YouTube); it is saved with the user and the time.
    ``options`` are provider choices (MediathekView: ``quality``).
    """

    url: str | None = None
    provider_id: str | None = None
    external_id: str | None = None
    destination: Path | None = None
    priority: Priority = Priority.NORMAL
    rights_basis: RightsBasis | None = None
    options: Mapping[str, str] = field(default_factory=dict)
    filename_template: str = DEFAULT_TEMPLATE

    def __post_init__(self) -> None:
        if (self.url is None) == (self.provider_id is None or self.external_id is None):
            msg = "give either a URL or a provider and an item id"
            raise ValueError(msg)
        if len(self.options) > MAX_OPTIONS or any(
            not 1 <= len(key) <= OPTION_MAX_LENGTH or len(value) > OPTION_MAX_LENGTH
            for key, value in self.options.items()
        ):
            msg = f"at most {MAX_OPTIONS} options of up to {OPTION_MAX_LENGTH} characters"
            raise ValueError(msg)


async def _find_item(registry: ProviderRegistry, request: NewDownload) -> RemoteItem:
    if request.url is not None:
        accepted = await registry.accept_url(request.url)
        return await accepted.provider.resolve_item(accepted.url)
    provider_id, external_id = request.provider_id or "", request.external_id or ""
    provider = registry.get(provider_id)
    if isinstance(provider, LocalDirectoryProvider):
        return await provider.resolve_location(external_id)
    if Capability.SEARCH in provider.info.capabilities:
        return await provider.get_item(external_id)
    raise CapabilityNotSupportedError(provider_id, Capability.SEARCH)


def _title(item: RemoteItem) -> str:
    title = " ".join(item.title.split())[:TITLE_MAX_LENGTH]
    return title or item.external_id[:TITLE_MAX_LENGTH]


@dataclass(frozen=True, slots=True)
class RightsRecord:
    """A rights basis recorded earlier, with who recorded it and when: a
    subscription's downloads carry the subscription's record (SUB-2)."""

    basis: RightsBasis
    user_id: uuid.UUID | None
    name: str | None
    at: datetime


async def create_download(
    db: AsyncSession,
    registry: ProviderRegistry,
    settings: Settings,
    config: SourcesSettings,
    request: NewDownload,
    *,
    user_id: uuid.UUID | None,
    item: RemoteItem | None = None,
    rights: RightsRecord | None = None,
    subscription_id: uuid.UUID | None = None,
    index: int | None = None,
    start: bool = True,
) -> SourceDownload:
    """Check a request and queue the download; starts it when a slot is free.

    Checks the provider, the item, the download permission (rights basis,
    private copy confirmation, DRM), the file name template and the
    destination before anything is stored. ``item`` is the item as a lookup
    found it (the API, where Core asks no provider); without it the item is
    looked up here. ``rights`` is a rights basis recorded before (a
    subscription's); otherwise a basis in the request is recorded now for
    ``user_id``. ``index`` is the template's ``{index}``. Without ``start``
    the caller dispatches once after creating several downloads.
    """
    if rights is not None and rights.basis is not request.rights_basis:
        msg = "the recorded rights basis is not the one requested"
        raise ValueError(msg)
    template = FilenameTemplate.parse(request.filename_template)
    destination = await check_destination(db, settings, config, request.destination)
    if item is None:
        item = await _find_item(registry, request)
    elif (item.provider_id, item.external_id) != (request.provider_id, request.external_id):
        msg = "the item is not the one requested"
        raise ValueError(msg)
    decision = registry.decide_download(item.provider_id, item, rights_basis=request.rights_basis)
    if not decision.permitted:
        raise DownloadNotPermittedError(decision.reason.value)
    stem = template.render(TemplateValues.from_item(item, index=index))
    now = await database_now(db)
    if rights is None and request.rights_basis is not None:
        recorder = await db.get(User, user_id) if user_id is not None else None
        rights = RightsRecord(
            basis=request.rights_basis,
            user_id=user_id,
            name=None if recorder is None else recorder.username,
            at=now,
        )
    row = SourceDownload(
        provider_id=item.provider_id,
        external_id=item.external_id,
        title=_title(item),
        destination_root=str(destination.root),
        target_key=target_key(item.provider_id, item.external_id, str(destination.root)),
        library_id=destination.library_id,
        target_stem=str(stem),
        options=dict(request.options) or None,
        rights_basis=request.rights_basis,
        rights_recorded_by_user_id=None if rights is None else rights.user_id,
        rights_recorded_by_name=None if rights is None else rights.name,
        rights_recorded_at=None if rights is None else rights.at,
        priority=int(request.priority),
        state=DownloadState.QUEUED,
        expected_bytes=item.size_bytes,
        created_at=now,
        created_by_user_id=user_id,
        subscription_id=subscription_id,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError as error:
        if "uq_source_downloads_active_target" in str(error.orig):
            raise DownloadExistsError from None
        raise
    log.info(
        "source_download_created",
        download_id=str(row.id),
        provider=row.provider_id,
        imported=row.library_id is not None,
    )
    if start:
        await dispatch(db, config)
    return row


# Actions


async def get_download(
    db: AsyncSession, download_id: uuid.UUID, *, for_update: bool = False
) -> SourceDownload:
    row = await db.get(
        SourceDownload,
        download_id,
        with_for_update=for_update or None,
        populate_existing=for_update,
    )
    if row is None:
        raise DownloadNotFoundError
    return row


async def list_downloads(
    db: AsyncSession,
    *,
    states: Sequence[DownloadState] | None = None,
    limit: int = 100,
    created_by: uuid.UUID | None = None,
    before: uuid.UUID | None = None,
) -> list[SourceDownload]:
    """Newest first (ids are UUIDv7, so by creation time). ``created_by``
    keeps one user's downloads; ``before`` continues after that id."""
    statement = select(SourceDownload).order_by(SourceDownload.id.desc()).limit(limit)
    if states:
        statement = statement.where(SourceDownload.state.in_(states))
    if created_by is not None:
        statement = statement.where(SourceDownload.created_by_user_id == created_by)
    if before is not None:
        statement = statement.where(SourceDownload.id < before)
    return list(await db.scalars(statement))


async def joined_partners(
    db: AsyncSession, rows: Sequence[SourceDownload]
) -> dict[uuid.UUID, uuid.UUID]:
    """The language-version partner of each row, as far as Core can confirm
    it: the downloader writes ``joined_with_id`` (PJ-1), so a partner is shown
    only when it points back and belongs to the same user (C3), who can see
    both downloads."""
    wanted = {row.joined_with_id for row in rows if row.joined_with_id is not None}
    if not wanted:
        return {}
    found = await db.execute(
        select(
            SourceDownload.id, SourceDownload.joined_with_id, SourceDownload.created_by_user_id
        ).where(SourceDownload.id.in_(wanted))
    )
    partners = {row.id: (row.joined_with_id, row.created_by_user_id) for row in found}
    confirmed: dict[uuid.UUID, uuid.UUID] = {}
    for row in rows:
        partner = partners.get(row.joined_with_id) if row.joined_with_id else None
        if (
            partner is not None
            and row.joined_with_id is not None
            and partner == (row.id, row.created_by_user_id)
            and row.created_by_user_id is not None
        ):
            confirmed[row.id] = row.joined_with_id
    return confirmed


async def _stop_attempt(db: AsyncSession, row: SourceDownload) -> None:
    """Cancel the job of the running attempt; the worker stops it at its
    next heartbeat and keeps or deletes the partial files by the row's state."""
    if row.job_id is None:
        return
    with contextlib.suppress(JobStateConflictError):  # the attempt has just ended
        await cancel_job(db, row.job_id)


async def pause_download(
    db: AsyncSession, config: SourcesSettings, download_id: uuid.UUID
) -> SourceDownload:
    """Stop or hold a download; its partial files are kept for later."""
    row = await get_download(db, download_id, for_update=True)
    running = row.state == DownloadState.RUNNING
    apply(row, to_download(row).pause())
    if running:
        await _stop_attempt(db, row)
        await dispatch(db, config)
    return row


async def resume_download(
    db: AsyncSession, config: SourcesSettings, download_id: uuid.UUID
) -> SourceDownload:
    row = await get_download(db, download_id, for_update=True)
    apply(row, to_download(row).resume())
    await dispatch(db, config)
    return row


async def cancel_download(
    db: AsyncSession, config: SourcesSettings, download_id: uuid.UUID
) -> SourceDownload:
    """Stop for good; a cleanup job deletes the partial files."""
    row = await get_download(db, download_id, for_update=True)
    running = row.state == DownloadState.RUNNING
    apply(row, to_download(row).cancel(now=await database_now(db)))
    if running:
        await _stop_attempt(db, row)
    await enqueue(
        db,
        CLEANUP,
        DownloadPayload(download_id=row.id),
        idempotency_key=cleanup_key(row.id),
    )
    if running:
        await dispatch(db, config)
    return row


async def retry_download(
    db: AsyncSession, config: SourcesSettings, download_id: uuid.UUID
) -> SourceDownload:
    """Try a failed or cancelled download again, or a scheduled retry now."""
    row = await get_download(db, download_id, for_update=True)
    apply(row, to_download(row).retry_now())
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as error:
        if "uq_source_downloads_active_target" in str(error.orig):
            raise DownloadExistsError from None
        raise
    await dispatch(db, config)
    return row


# Dispatch


async def dispatch(
    db: AsyncSession,
    config: SourcesSettings,
    *,
    storage: StorageReader = _storage,
) -> SchedulePlan:
    """Start due downloads within the limits and stop overdue attempts.

    Also finds running downloads whose attempt job ended without a result
    (a worker that crashed or lost its lease) and puts them back in the
    queue, and keeps a ``sources.tick`` scheduled while any download is
    unfinished.
    """
    await db.execute(select(func.pg_advisory_xact_lock(DISPATCH_LOCK)))
    now = await database_now(db)
    rows = list(
        await db.scalars(
            select(SourceDownload)
            .where(SourceDownload.state.in_(ACTIVE_STATES))
            .order_by(SourceDownload.created_at, SourceDownload.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    await _recover_lost_attempts(db, rows, config, now)
    by_id = {str(row.id): row for row in rows}
    downloads = [to_download(row) for row in rows]
    available: dict[str, int] = {}
    for root in {item.destination_id for item in downloads if item.is_due(now)}:
        status = storage(Path(root))
        if status is not None:
            available[root] = config.storage_policy.available(status)
    limits = config.queue_limits
    result = plan(downloads, limits, now=now, available_bytes=available)
    for item in result.overdue:
        row = by_id[item.id]
        apply(row, item.expire(now=now))
        await _stop_attempt(db, row)
        log.warning("source_download_time_limit", download_id=item.id)
    for item in result.start:
        row = by_id[item.id]
        apply(row, item.start(now=now, time_limit=limits.time_limit))
        job = await enqueue(
            db, DOWNLOAD, DownloadPayload(download_id=row.id), idempotency_key=attempt_key(row.id)
        )
        row.job_id = job.id
    await db.flush()
    await _schedule_tick(db, [to_download(row) for row in rows], now)
    return result


async def request_dispatch(db: AsyncSession) -> None:
    """Have the downloader dispatch now: a ``sources.tick`` that runs at once,
    unless one waits to run already.

    For callers that may not change downloads themselves, such as the
    subscription cycle (Security WR-5): dispatch recovers lost attempts,
    expires overdue ones and cancels their jobs, which only the downloader and
    Core may do.
    """
    now = await database_now(db)
    due = await db.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.type == TICK.name,
            Job.queue == TICK.queue,
            Job.state == JobState.QUEUED,
            Job.run_after <= now,
        )
    )
    if not due:
        await enqueue(db, TICK, TickPayload())


async def _recover_lost_attempts(
    db: AsyncSession, rows: list[SourceDownload], config: SourcesSettings, now: datetime
) -> None:
    running = [row for row in rows if row.state == DownloadState.RUNNING]
    if not running:
        return
    job_ids = [row.job_id for row in running if row.job_id is not None]
    states: dict[uuid.UUID, JobState] = {}
    if job_ids:
        result = await db.execute(select(Job.id, Job.state).where(Job.id.in_(job_ids)))
        states = {job_id: state for job_id, state in result}
    for row in running:
        state = None if row.job_id is None else states.get(row.job_id)
        if state is not None and not state.is_final:
            continue
        apply(row, to_download(row).interrupt(now=now, policy=config.retry_policy))
        row.job_id = None
        log.warning("source_download_attempt_lost", download_id=str(row.id))


async def _schedule_tick(db: AsyncSession, downloads: list[Download], now: datetime) -> None:
    """Keep one waiting ``sources.tick`` while any download is unfinished.

    It runs at the next retry or time limit, at most ``TICK_INTERVAL`` away.
    Dispatch holds the advisory lock, so two never schedule a tick at once.
    """
    pending = [item for item in downloads if not item.is_final]
    if not pending:
        return
    waiting = await db.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.type == TICK.name, Job.state.in_(WAITING_STATES))
    )
    if waiting:
        return
    due = [now + TICK_INTERVAL]
    due.extend(
        item.next_attempt_at
        for item in pending
        if item.state is DownloadState.RETRY_SCHEDULED and item.next_attempt_at is not None
    )
    due.extend(
        item.deadline_at
        for item in pending
        if item.state is DownloadState.RUNNING and item.deadline_at is not None
    )
    delay = max(min(due) - now, MIN_TICK_DELAY)
    await enqueue(db, TICK, TickPayload(), delay=delay)


# Import


async def request_scan(db: AsyncSession, library_id: uuid.UUID) -> None:
    """Scan the library a finished download was imported into.

    The library service reuses a waiting scan and lets a running one walk
    the library again, so a run of downloads leads to few scans.
    """
    library = await db.get(Library, library_id, with_for_update=True)
    if library is not None:
        await library_service.request_scan(db, library)


def target_stem(row: SourceDownload) -> PurePosixPath:
    return PurePosixPath(row.target_stem)
