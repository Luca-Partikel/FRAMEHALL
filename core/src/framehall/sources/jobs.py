"""Handlers of the download manager's jobs (queue ``sources``).

Job types and their meaning: ``framehall.sources.downloads.jobtypes``.
Workers that serve the ``sources`` queue run in the ``downloader``
container, which mounts the destination folders read-write.

One attempt (``run_attempt``):

1. Lock the row; go on only if it is ``running`` with this job's id.
2. Check the destination again: still the downloads folder or a configured
   import root, and for an import still the root of its library and the
   folder Core sees there (IR-10: every descriptor of the root is compared
   with the device and inode Core recorded).
3. Create or reuse the work directory (``workdir``) and hold it open until
   step 4 is done: the provider gets ``/proc/<pid>/fd/<n>`` of it (DJ-7c).
   A finished file left by an earlier attempt is used as it is; otherwise
   check the free space
   and let the provider fetch the item, with progress written at most every
   two seconds and the attempt guard (time limit, minimum rate; S5-3)
   checked in the progress callback.
4. Lock the row again; if it is still this attempt, link the file into
   place (S5-1), record the result, ask for a library scan for an import
   and start the next downloads, all in one transaction.

Cancellation (pause, cancel, a worker stopping, the job's own timeout)
reaches the provider as ``asyncio.CancelledError``; providers that run a
thread set its cancel event. The row is left as the caller set it: a paused
download keeps its partial files, a cancelled one is cleaned up by
``sources.cleanup``, and a worker that stops returns the job to the queue.

Tasks (``tasktypes``): ``sources.lookup`` resolves a URL, searches a
provider or runs its self-test and returns the result, which Core checks
again before it shows it (``tasks``); ``sources.refresh`` refreshes a
provider's index.

Subscriptions (``subscriptions.jobtypes``): ``sources.monitor`` reads a
subscription's listing or the details of some of its items, in the
downloader; ``sources.subscriptions`` is the cycle in the worker, which
schedules its successor before it does anything else
(``subscriptions.service``).
"""

from __future__ import annotations

import asyncio
import re
import threading
import uuid
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Final

import structlog
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.jobs.models import Job
from framehall.jobs.service import database_now
from framehall.jobs.types import JobContext, JobError, PermanentJobError
from framehall.media import MediaError, MediaToolError, analyze_file
from framehall.sources.capabilities import RightsBasis
from framehall.sources.downloads.jobtypes import (
    CLEANUP,
    DOWNLOAD,
    TICK,
    DownloadPayload,
    TickPayload,
)
from framehall.sources.downloads.join import join_language_versions
from framehall.sources.downloads.model import DownloadState
from framehall.sources.downloads.progress import AttemptGuard
from framehall.sources.downloads.retry import DownloadFailure, classify
from framehall.sources.downloads.service import (
    apply,
    check_import_root,
    configured_roots,
    dispatch,
    import_root_identity,
    request_scan,
    to_download,
)
from framehall.sources.downloads.storage import check_space, read_storage
from framehall.sources.downloads.workdir import (
    RootIdentity,
    finished_file,
    hold_work_directory,
    place,
    remove_work_directory,
)
from framehall.sources.errors import DestinationError, DownloadAbortedError, SourceError
from framehall.sources.models import ItemReference, RemoteItem
from framehall.sources.provider import DownloadRequest, Provider
from framehall.sources.providers import BUILTIN_PROVIDERS
from framehall.sources.providers.mediathekview.provider import MediathekViewProvider
from framehall.sources.registry import ProviderRegistry, ProviderStateStore
from framehall.sources.settings import SourcesSettings, get_sources_settings
from framehall.sources.store import PostgresProviderStateStore
from framehall.sources.subscriptions import service as subscriptions
from framehall.sources.subscriptions.jobtypes import (
    CYCLE,
    CYCLE_INTERVAL,
    ENTRY_TITLE_MAX,
    ERROR_CODE_PATTERN,
    LIST_RESULT_MAX_BYTES,
    MONITOR,
    CyclePayload,
    EntryResult,
    ListResult,
    MonitorAction,
    MonitorPayload,
    ResolveFailure,
    ResolveResult,
)
from framehall.sources.subscriptions.model import URL_KINDS, SubscriptionKind
from framehall.sources.tables import SourceDownload
from framehall.sources.tasktypes import (
    LOOKUP,
    MAX_CHECKS,
    MAX_ITEMS,
    REFRESH,
    ItemResult,
    LookupPayload,
    LookupResult,
    RefreshPayload,
    SourceRefreshResult,
    SourceSelfTestCheck,
    SourceSelfTestResult,
    SourceTaskKind,
)

log = structlog.get_logger(__name__)

PROGRESS_INTERVAL: Final = 2.0
HOLD_AFTER_INTERRUPTION: Final = 120.0
"""Seconds an interrupted attempt keeps its work directory open (DJ-7d)."""
LINGER_POLL: Final = 1.0
# Downloads whose interrupted attempts still hold their work directory open,
# in this process (the ``downloader`` runs one worker process), with the
# number of such attempts. Changed from the event loop and from the timers
# that close the folders.
_lingering: Counter[uuid.UUID] = Counter()
_lingering_lock = threading.Lock()
INSUFFICIENT_SPACE: Final = DownloadFailure(
    code="storage_full", reason="insufficient_space", retryable=True
)

type Sessions = async_sessionmaker[AsyncSession]


async def build_registry(
    settings: Settings, config: SourcesSettings, sessions: Sessions
) -> ProviderRegistry:
    """The built-in providers with their stored settings.

    Built for every attempt: settings changed through the API apply at
    once, and the network facts (own addresses, attached networks) are
    detected again each time (review note R7).
    """
    return await load_registry(PostgresProviderStateStore(sessions), settings, config)


async def load_registry(
    store: ProviderStateStore, settings: Settings, config: SourcesSettings
) -> ProviderRegistry:
    """The built-in providers with the settings in ``store`` (the API passes
    one that works in the request's transaction)."""
    registry = ProviderRegistry(
        store,
        state_directory=config.state_directory(settings),
        protected_paths=settings.protected_dirs,
        tools=config.tools,
        egress_gateway=config.egress_gateway,
    )
    for provider_class in BUILTIN_PROVIDERS:
        registry.register(provider_class)
    await registry.load()
    return registry


@dataclass(frozen=True, slots=True)
class _Attempt:
    id: uuid.UUID
    job_id: uuid.UUID
    provider_id: str
    external_id: str
    root: Path
    library_id: uuid.UUID | None
    stem: PurePosixPath
    options: dict[str, str]
    rights_basis: RightsBasis | None
    expected_bytes: int | None
    bytes_done: int
    bytes_total: int | None
    deadline_at: datetime


class _AttemptFailedError(Exception):
    def __init__(self, failure: DownloadFailure) -> None:
        super().__init__(failure.code)
        self.failure = failure


class _Progress:
    """Latest progress of an attempt. Providers may report from a thread.

    ``stop`` makes the next report raise ``DownloadAbortedError``, which
    stops the provider (used when the disk fills up during the download).
    """

    def __init__(self, guard: AttemptGuard) -> None:
        self._guard = guard
        self._lock = threading.Lock()
        self._latest: tuple[int, int | None] | None = None
        self._stop_reason: str | None = None

    def __call__(self, bytes_done: int, bytes_total: int | None) -> None:
        with self._lock:
            self._latest = (bytes_done, bytes_total)
            reason = self._stop_reason
        if reason is not None:
            raise DownloadAbortedError(reason)
        self._guard.check(bytes_done)

    def take(self) -> tuple[int, int | None] | None:
        with self._lock:
            latest, self._latest = self._latest, None
        return latest

    def stop(self, reason: str) -> None:
        with self._lock:
            self._stop_reason = reason


async def _own_row(
    db: AsyncSession, download_id: uuid.UUID, job_id: uuid.UUID
) -> SourceDownload | None:
    """The download's row, locked, if this job still runs its attempt."""
    row = await db.get(SourceDownload, download_id, with_for_update=True, populate_existing=True)
    if row is None or row.state != DownloadState.RUNNING or row.job_id != job_id:
        return None
    return row


async def _claim(context: JobContext, download_id: uuid.UUID) -> _Attempt | None:
    async with context.sessions() as db:
        row = await _own_row(db, download_id, context.job_id)
        if row is None or row.deadline_at is None:
            return None
        options = row.options or {}
        return _Attempt(
            id=row.id,
            job_id=context.job_id,
            provider_id=row.provider_id,
            external_id=row.external_id,
            root=Path(row.destination_root),
            library_id=row.library_id,
            stem=PurePosixPath(row.target_stem),
            options={str(key): str(value) for key, value in options.items()},
            rights_basis=row.rights_basis,
            expected_bytes=row.expected_bytes,
            bytes_done=row.bytes_done,
            bytes_total=row.bytes_total,
            deadline_at=row.deadline_at,
        )


@dataclass(frozen=True, slots=True)
class _Fetched:
    path: Path
    identity: RootIdentity | None


async def _check_destination(
    context: JobContext, attempt: _Attempt, settings: Settings, config: SourcesSettings
) -> RootIdentity | None:
    """The destination is still allowed: the downloads folder, or a configured
    import root that passes the IR-1 checks for the same library. Returns
    the identity Core recorded for an import root (IR-10)."""
    roots = configured_roots(settings, config)
    if attempt.root not in roots:
        raise DestinationError("not_configured")
    if attempt.library_id is None:
        if attempt.root != roots[0]:
            raise DestinationError("no_library")
        return None
    async with context.sessions() as db:
        if await check_import_root(db, settings, config, attempt.root) != attempt.library_id:
            raise DestinationError("no_library")
        return await import_root_identity(db, attempt.root)


def _space_left(
    attempt: _Attempt, config: SourcesSettings, bytes_done: int, bytes_total: int | None = None
) -> bool:
    """Whether the rest of the download fits above the reserve (IR-7).

    The size the provider announced is an estimate (MediathekView's film
    list gives about half the size of some HD films): the transfer's own
    total (HTTP ``Content-Length``) wins once known. Past the total the
    rest is unknown and needs some room above the reserve, never none.
    """
    try:
        status = read_storage(attempt.root)
    except OSError:
        return True  # the fetch itself reports a missing or full volume
    total = bytes_total or attempt.bytes_total or attempt.expected_bytes
    remaining = None if total is None or bytes_done >= total else total - bytes_done
    return check_space(status, config.storage_policy, needed_bytes=remaining).ok


async def _flush_progress(
    context: JobContext, attempt: _Attempt, progress: _Progress, config: SourcesSettings
) -> None:
    while True:
        await asyncio.sleep(PROGRESS_INTERVAL)
        latest = progress.take()
        if latest is None:
            continue
        bytes_done, bytes_total = latest
        if not await asyncio.to_thread(_space_left, attempt, config, bytes_done, bytes_total):
            progress.stop(INSUFFICIENT_SPACE.reason or "insufficient_space")
        async with context.sessions() as db:
            await db.execute(
                update(SourceDownload)
                .where(
                    SourceDownload.id == attempt.id,
                    SourceDownload.state == DownloadState.RUNNING,
                    SourceDownload.job_id == attempt.job_id,
                )
                .values(bytes_done=bytes_done, bytes_total=bytes_total)
            )
            await db.commit()
        await context.report_progress(bytes_done, bytes_total or None)


async def _fetch(
    context: JobContext,
    attempt: _Attempt,
    registry: ProviderRegistry,
    config: SourcesSettings,
    workdir: Path,
) -> Path:
    """Run the provider in the held work directory; return the finished file."""
    finished = await asyncio.to_thread(finished_file, workdir)
    if finished is not None:
        return finished  # an earlier attempt did not place it
    if not await asyncio.to_thread(_space_left, attempt, config, attempt.bytes_done):
        raise _AttemptFailedError(INSUFFICIENT_SPACE)
    provider = registry.get(attempt.provider_id)
    async with context.sessions() as db:
        now = await database_now(db)
    time_left = (attempt.deadline_at - now).total_seconds()
    if time_left <= 0:
        raise DownloadAbortedError("time_limit")
    progress = _Progress(AttemptGuard(time_limit=time_left))
    flusher = asyncio.create_task(_flush_progress(context, attempt, progress, config))
    request = DownloadRequest(
        external_id=attempt.external_id,
        rights_basis=attempt.rights_basis,
        options=attempt.options,
    )
    limit = asyncio.timeout(time_left)
    try:
        async with limit:
            outcome = await provider.fetch(request, workdir, progress=progress)
    except TimeoutError:
        if limit.expired():
            raise DownloadAbortedError("time_limit") from None
        raise
    finally:
        flusher.cancel()
        await asyncio.gather(flusher, return_exceptions=True)
    finished = await asyncio.to_thread(finished_file, workdir)
    if finished is None or finished != outcome.path:
        raise DestinationError("unsafe_path")
    return finished


async def _record_failure(
    context: JobContext, attempt: _Attempt, failure: DownloadFailure, config: SourcesSettings
) -> None:
    async with context.sessions() as db:
        row = await _own_row(db, attempt.id, attempt.job_id)
        if row is None:
            return
        now = await database_now(db)
        apply(row, to_download(row).fail(failure, now=now, policy=config.retry_policy))
        await dispatch(db, config)
        await db.commit()
        state = row.state
    log.warning(
        "source_download_attempt_failed",
        download_id=str(attempt.id),
        provider=attempt.provider_id,
        code=failure.code,
        reason=failure.reason,
        state=state.value,
    )


# Container names of ``framehall.media`` and the extension an imported file gets.
CONTAINER_EXTENSIONS: Final = {
    "mp4": ".mp4",
    "m4v": ".m4v",
    "m4a": ".m4a",
    "mov": ".mov",
    "3gp": ".3gp",
    "matroska": ".mkv",
    "webm": ".webm",
    "mpegts": ".ts",
    "avi": ".avi",
    "mp3": ".mp3",
    "flac": ".flac",
    "ogg": ".ogg",
    "wav": ".wav",
    "aac": ".aac",
}


async def probe_extension(finished: Path) -> str:
    """The extension for the file's real container (security note IR-5).

    FFprobe reads it with the media engine's protocol and format allowlists;
    a file that is not media FRAMEHALL plays is refused, not imported.
    """
    try:
        analysis = await analyze_file(finished, allowed_roots=[finished.parent])
    except MediaToolError as error:
        raise _AttemptFailedError(DownloadFailure("probe_failed", error.code, True)) from None
    except MediaError as error:
        raise _AttemptFailedError(DownloadFailure("not_media", error.code, False)) from None
    extension = CONTAINER_EXTENSIONS.get(analysis.container)
    if extension is None:
        raise _AttemptFailedError(DownloadFailure("not_media", "unsupported_container", False))
    return extension


async def _record_success(
    context: JobContext,
    attempt: _Attempt,
    fetched: _Fetched,
    config: SourcesSettings,
    registry: ProviderRegistry,
) -> None:
    finished, identity = fetched.path, fetched.identity
    try:
        extension = await probe_extension(finished)
    except _AttemptFailedError as error:
        await _record_failure(context, attempt, error.failure, config)
        return
    async with context.sessions() as db:
        row = await _own_row(db, attempt.id, attempt.job_id)
        if row is None:
            return  # paused or cancelled meanwhile: the file stays in the work directory
        try:
            relative = await asyncio.to_thread(
                place, attempt.root, str(attempt.id), finished, attempt.stem, extension, identity
            )
        except (DestinationError, OSError) as error:
            failure = classify(error)
            now = await database_now(db)
            apply(row, to_download(row).fail(failure, now=now, policy=config.retry_policy))
            await dispatch(db, config)
            await db.commit()
            log.warning(
                "source_download_place_failed",
                download_id=str(attempt.id),
                code=failure.code,
                reason=failure.reason,
            )
            return
        size = (await asyncio.to_thread(attempt.root.joinpath(relative).stat)).st_size
        apply(row, to_download(row).succeed(now=await database_now(db), size_bytes=size))
        row.relative_path = str(relative)
        if row.library_id is not None:
            await request_scan(db, row.library_id)
        await dispatch(db, config)
        await db.commit()
    log.info(
        "source_download_succeeded",
        download_id=str(attempt.id),
        provider=attempt.provider_id,
        size_bytes=size,
        imported=attempt.library_id is not None,
    )
    if await join_language_versions(
        context.sessions, registry, config, attempt.id, finished.parent, identity
    ):
        return  # the work directory may hold a file that is not ours to delete
    try:
        await asyncio.to_thread(remove_work_directory, attempt.root, str(attempt.id), identity)
    except (DestinationError, OSError) as error:
        log.warning(
            "source_download_cleanup_failed",
            download_id=str(attempt.id),
            error=type(error).__name__,
        )


async def run_attempt(
    download_id: uuid.UUID,
    context: JobContext,
    *,
    registry: ProviderRegistry,
    settings: Settings,
    config: SourcesSettings,
) -> None:
    """Run one attempt of a download (module documentation, steps 1 to 4)."""
    attempt = await _claim(context, download_id)
    if attempt is None:
        return
    await _wait_while_lingering(attempt.id)
    # The work directory stays open until the file is placed (DJ-7c).
    held = ExitStack()
    holding = interrupted = False
    try:
        try:
            identity = await _check_destination(context, attempt, settings, config)
            workdir = await asyncio.to_thread(
                held.enter_context,
                hold_work_directory(attempt.root, str(attempt.id), identity),
            )
            holding = True
            finished = await _fetch(context, attempt, registry, config, workdir)
        except asyncio.CancelledError:
            interrupted = holding
            raise
        except _AttemptFailedError as error:
            await _record_failure(context, attempt, error.failure, config)
            return
        except Exception as error:  # every other failure is recorded on the download
            # The time limit cancels the provider; any other error reached us
            # after the provider's own awaits, threads included, had ended.
            interrupted = (
                holding and isinstance(error, DownloadAbortedError) and error.reason == "time_limit"
            )
            await _record_failure(context, attempt, classify(error), config)
            return
        await _record_success(context, attempt, _Fetched(finished, identity), config, registry)
    finally:
        if interrupted:
            _close_later(held, attempt.id)
        else:
            held.close()


def _close_later(held: ExitStack, download_id: uuid.UUID) -> None:
    """Close the work directory once the provider's threads have surely stopped.

    asyncio cannot stop a thread: after a cancellation or the time limit, a
    thread the provider started (yt-dlp, a file write) may still write
    through ``/proc/<pid>/fd/<n>`` for a while. Closing at once would let
    ``<n>`` name the next attempt's work directory (review note DJ-7d).
    """

    def close() -> None:
        try:
            held.close()
        finally:
            with _lingering_lock:
                _lingering[download_id] -= 1
                if _lingering[download_id] <= 0:
                    del _lingering[download_id]

    with _lingering_lock:
        _lingering[download_id] += 1
    timer = threading.Timer(HOLD_AFTER_INTERRUPTION, close)
    timer.daemon = True
    timer.start()


async def _wait_while_lingering(download_id: uuid.UUID) -> None:
    """Start only once an interrupted attempt of the same download has let go
    of its work directory, whose thread may still be writing (DJ-7e)."""
    waited = 0.0
    while waited < HOLD_AFTER_INTERRUPTION + LINGER_POLL:
        with _lingering_lock:
            if download_id not in _lingering:
                return
        await asyncio.sleep(LINGER_POLL)
        waited += LINGER_POLL


@DOWNLOAD.handler
async def run_download(payload: DownloadPayload, context: JobContext) -> None:
    settings = context.settings
    config = get_sources_settings()
    registry = await build_registry(settings, config, context.sessions)
    await run_attempt(
        payload.download_id, context, registry=registry, settings=settings, config=config
    )


@TICK.handler
async def run_tick(payload: TickPayload, context: JobContext) -> None:
    config = get_sources_settings()
    async with context.sessions() as db:
        await dispatch(db, config)
        await db.commit()


async def clean_up(
    download_id: uuid.UUID, context: JobContext, *, settings: Settings, config: SourcesSettings
) -> None:
    """Delete the work directory of a cancelled download once its attempt has stopped."""
    async with context.sessions() as db:
        row = await db.get(SourceDownload, download_id)
        if row is None or row.state != DownloadState.CANCELLED:
            return
        if row.job_id is not None:
            job = await db.get(Job, row.job_id)
            if job is not None and not job.state.is_final:
                raise JobError("The download's attempt is still stopping.", code="attempt_running")
        root = Path(row.destination_root)
        roots = configured_roots(settings, config)
        identity = None
        if root not in roots:
            log.warning("source_download_cleanup_skipped", download_id=str(download_id))
            return
        if root != roots[0]:  # an import root (IR-10)
            try:
                identity = await import_root_identity(db, root)
            except DestinationError:
                log.warning("source_download_cleanup_skipped", download_id=str(download_id))
                return
    await asyncio.to_thread(remove_work_directory, root, str(download_id), identity)


@CLEANUP.handler
async def run_cleanup(payload: DownloadPayload, context: JobContext) -> None:
    await clean_up(
        payload.download_id, context, settings=context.settings, config=get_sources_settings()
    )


# Tasks


async def lookup(
    payload: LookupPayload, registry: ProviderRegistry
) -> LookupResult | SourceSelfTestResult:
    """Run a lookup in the downloader; the URL and the provider are checked again."""
    if payload.kind is SourceTaskKind.URL and payload.url is not None:
        accepted = await registry.accept_url(payload.url)
        if accepted.provider.info.id != payload.provider_id:
            raise PermanentJobError(
                "Another provider handles this URL now.", code="provider_changed"
            )
        item = await accepted.provider.resolve_item(accepted.url)
        return LookupResult(items=[ItemResult.of(item)])
    if payload.kind is SourceTaskKind.SEARCH and payload.search is not None:
        provider = registry.get(payload.provider_id)
        page = await provider.search(payload.search.to_query(), cursor=payload.cursor)
        return LookupResult(
            items=[ItemResult.of(item) for item in page.items[:MAX_ITEMS]],
            next_cursor=page.next_cursor,
            total=page.total,
        )
    if payload.kind is SourceTaskKind.TEST:
        tested = await registry.test(payload.provider_id)
        return SourceSelfTestResult(
            passed=tested.passed,
            checks=[
                SourceSelfTestCheck(
                    name=check.name[:64], passed=check.passed, detail=check.detail[:200]
                )
                for check in tested.checks[:MAX_CHECKS]
            ],
        )
    raise PermanentJobError("The lookup is incomplete.", code="invalid_lookup")


@LOOKUP.handler
async def run_lookup(
    payload: LookupPayload, context: JobContext
) -> LookupResult | SourceSelfTestResult:
    config = get_sources_settings()
    registry = await build_registry(context.settings, config, context.sessions)
    return await lookup(payload, registry)


async def refresh(payload: RefreshPayload, registry: ProviderRegistry) -> SourceRefreshResult:
    provider = registry.get(payload.provider_id)
    if not isinstance(provider, MediathekViewProvider) or not provider.has_index:
        raise PermanentJobError(
            "This provider has no index to refresh.", code="refresh_not_offered"
        )
    result = await provider.refresh(force=True)
    return SourceRefreshResult(
        updated=result.updated,
        entries=None if result.info is None else result.info.entries,
        skipped_entries=result.skipped_entries,
    )


@REFRESH.handler
async def run_refresh(payload: RefreshPayload, context: JobContext) -> SourceRefreshResult:
    config = get_sources_settings()
    registry = await build_registry(context.settings, config, context.sessions)
    return await refresh(payload, registry)


# Subscriptions

_MAX_PAGES: Final = 200
_ENTRY_OVERHEAD: Final = 2  # the comma between entries in the result's JSON
_RESOLVE_ERROR: Final = re.compile(ERROR_CODE_PATTERN)


def _entry(
    external_id: str, url: str, title: str | None, published: datetime | None
) -> EntryResult:
    return EntryResult(
        external_id=external_id,
        url=url,
        title=None if title is None else title[:ENTRY_TITLE_MAX],
        published_at=published,
    )


def _of_reference(reference: ItemReference) -> EntryResult:
    return _entry(reference.external_id, reference.url, reference.title, reference.published_at)


def _of_item(item: RemoteItem) -> EntryResult:
    return _entry(item.external_id, item.url, item.title, item.published_at)


async def _listing_page(
    provider: Provider, registry: ProviderRegistry, payload: MonitorPayload, cursor: str | None
) -> tuple[str, list[EntryResult], str | None]:
    if payload.kind is SubscriptionKind.SEARCH:
        if payload.search is None:
            raise PermanentJobError("The subscription has no query.", code="invalid_monitor")
        page = await provider.search(payload.search.to_query(), cursor=cursor)
        return "", [_of_item(item) for item in page.items], page.next_cursor
    if payload.url is None:
        raise PermanentJobError("The subscription has no URL.", code="invalid_monitor")
    accepted = await registry.accept_url(payload.url)
    if accepted.provider.info.id != payload.provider_id:
        raise PermanentJobError("Another provider handles this URL now.", code="provider_changed")
    if payload.kind is SubscriptionKind.PLAYLIST:
        listing = await provider.list_playlist(accepted.url, cursor=cursor)
    else:
        listing = await provider.list_channel(accepted.url, cursor=cursor)
    return listing.title, [_of_reference(entry) for entry in listing.entries], listing.next_cursor


async def list_entries(payload: MonitorPayload, registry: ProviderRegistry) -> ListResult:
    """Read a listing page by page, up to ``max_entries`` entries and the
    result's size limit; ``truncated`` says that entries were left out."""
    provider = registry.get(payload.provider_id)
    title = ""
    entries: list[EntryResult] = []
    size = len(ListResult(title="", entries=[]).model_dump_json()) + 512
    cursor: str | None = None
    for page_number in range(_MAX_PAGES):
        page_title, page_entries, cursor = await _listing_page(provider, registry, payload, cursor)
        if page_number == 0:
            title = page_title
        for entry in page_entries:
            entry_size = len(entry.model_dump_json().encode("utf-8")) + _ENTRY_OVERHEAD
            if len(entries) >= payload.max_entries or size + entry_size > LIST_RESULT_MAX_BYTES:
                return ListResult(title=title[:500], entries=entries, truncated=True)
            entries.append(entry)
            size += entry_size
        if cursor is None or not page_entries:
            return ListResult(title=title[:500], entries=entries)
    return ListResult(title=title[:500], entries=entries, truncated=True)


def _failure_code(error: SourceError) -> str:
    code = getattr(error, "code", "")
    return code if isinstance(code, str) and _RESOLVE_ERROR.fullmatch(code) else "lookup_failed"


async def resolve_items(payload: MonitorPayload, registry: ProviderRegistry) -> ResolveResult:
    """The details of the items Core asked for; a provider error is that
    item's failure, not the job's."""
    provider = registry.get(payload.provider_id)
    items: list[ItemResult] = []
    failures: list[ResolveFailure] = []
    for request in payload.items:
        try:
            if payload.kind in URL_KINDS:
                if request.url is None:
                    raise PermanentJobError("An item has no URL.", code="invalid_monitor")
                accepted = await registry.accept_url(request.url)
                if accepted.provider.info.id != payload.provider_id:
                    failures.append(
                        ResolveFailure(external_id=request.external_id, code="provider_changed")
                    )
                    continue
                item = await accepted.provider.resolve_item(accepted.url)
            else:
                item = await provider.get_item(request.external_id)
        except SourceError as error:
            failures.append(
                ResolveFailure(external_id=request.external_id, code=_failure_code(error))
            )
            continue
        if item.external_id != request.external_id:
            failures.append(ResolveFailure(external_id=request.external_id, code="item_changed"))
            continue
        items.append(ItemResult.of(item))
    return ResolveResult(items=items, failures=failures)


async def monitor(
    payload: MonitorPayload, registry: ProviderRegistry
) -> ListResult | ResolveResult:
    if payload.action is MonitorAction.LIST:
        return await list_entries(payload, registry)
    return await resolve_items(payload, registry)


@MONITOR.handler
async def run_monitor(payload: MonitorPayload, context: JobContext) -> ListResult | ResolveResult:
    config = get_sources_settings()
    registry = await build_registry(context.settings, config, context.sessions)
    return await monitor(payload, registry)


@CYCLE.handler
async def run_subscriptions(payload: CyclePayload, context: JobContext) -> None:
    """The subscriptions' cycle; its successor is scheduled first, so a
    failing cycle does not stop the schedule."""
    async with context.sessions() as db:
        await subscriptions.schedule_cycle(db, delay=CYCLE_INTERVAL)
        await db.commit()
    config = get_sources_settings()
    registry = await build_registry(context.settings, config, context.sessions)
    async with context.sessions() as db:
        await subscriptions.run_cycle(db, registry, context.settings, config)
        await db.commit()
