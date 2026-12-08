"""Source Manager tasks in Core: start lookups and refreshes, read their results.

A task is a ``source_tasks`` row, which Core alone writes, and a job on the
``sources`` queue, which the downloader runs (``tasktypes``). Following the
security notes on the WP-S9 design:

- S9-1: who started a task and when come from ``source_tasks``, never from
  the job, which the downloader's role may change. The limits on unfinished
  lookups (per user and in total), the minimum time between refreshes and
  the age of a lookup that a download is created from are counted there.
  A lookup counts as unfinished for at most :data:`OPEN_WINDOW`, whatever
  its job says.
- S9-2: a result is untrusted. Its size is checked in the database before
  Core reads it, it is parsed strictly, and every item is checked again as
  a ``RemoteItem``, with unsafe characters removed from its texts. A result
  that fails any check is not shown in part: the task reads as failed.
- S9-3: a task is visible to the user who started it and to
  administrators; to anyone else it does not exist (404).
- S9-6: neither URLs nor search texts are logged.
- S9-7: a failed task carries only its error code, never the message the
  downloader wrote.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final

import structlog
from pydantic import ValidationError
from sqlalchemy import Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.db.ids import uuid7
from framehall.jobs.models import Job, JobState
from framehall.jobs.service import database_now, enqueue
from framehall.metadata.text import strip_unsafe
from framehall.sources.capabilities import Capability
from framehall.sources.errors import (
    ITEM_UNAVAILABLE_REASONS,
    CapabilityNotSupportedError,
    ItemUnavailableError,
)
from framehall.sources.locks import TASK_LOCK
from framehall.sources.models import RemoteItem
from framehall.sources.providers.mediathekview.provider import MediathekViewProvider
from framehall.sources.registry import ProviderRegistry
from framehall.sources.tables import SourceTask
from framehall.sources.tasktypes import (
    ITEM_KINDS,
    LOOKUP,
    LOOKUP_KINDS,
    LOOKUP_TIMEOUT,
    REFRESH,
    ItemResult,
    LookupPayload,
    LookupResult,
    RefreshPayload,
    SourceRefreshResult,
    SourceSearchTerms,
    SourceSelfTestResult,
    SourceTaskKind,
    license_of,
    refresh_key,
)
from framehall.users.models import UserRole

log = structlog.get_logger(__name__)

MAX_OPEN_PER_USER: Final = 5
MAX_OPEN_TOTAL: Final = 20
OPEN_WINDOW: Final = LOOKUP_TIMEOUT + timedelta(minutes=1)
"""After this a lookup no longer counts as unfinished, whatever its job says."""
LOOKUP_MAX_AGE: Final = timedelta(hours=1)
"""Downloads are created from lookups at most this old."""
REFRESH_INTERVAL: Final = timedelta(minutes=10)
RESULT_MAX_BYTES: Final = 512 * 1024
_ERROR_CODE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")
UNKNOWN_FAILURE: Final = "lookup_failed"
_ADMINISTRATORS: Final = frozenset({UserRole.ADMIN, UserRole.SUPERADMIN})


class SourceTaskState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


_STATES: Final = {
    JobState.QUEUED: SourceTaskState.QUEUED,
    JobState.RETRY_SCHEDULED: SourceTaskState.QUEUED,
    JobState.PAUSED: SourceTaskState.QUEUED,
    JobState.RUNNING: SourceTaskState.RUNNING,
    JobState.SUCCEEDED: SourceTaskState.SUCCEEDED,
    JobState.FAILED: SourceTaskState.FAILED,
    JobState.CANCELLED: SourceTaskState.FAILED,
}
_OPEN_JOB_STATES: Final = (
    JobState.QUEUED,
    JobState.RETRY_SCHEDULED,
    JobState.PAUSED,
    JobState.RUNNING,
)


# Errors


class TooManyLookupsError(AppError):
    def __init__(self) -> None:
        super().__init__(
            429,
            "too_many_lookups",
            "Too many lookups are still running. Wait for one to finish.",
        )


class RefreshTooSoonError(AppError):
    def __init__(self, retry_after: int) -> None:
        super().__init__(
            409,
            "refresh_too_soon",
            "The index was refreshed a moment ago. Try again later.",
            headers={"Retry-After": str(retry_after)},
            extensions={"retry_after": retry_after},
        )


class RefreshNotOfferedError(AppError):
    def __init__(self) -> None:
        super().__init__(409, "refresh_not_offered", "This provider has no index to refresh.")


class TaskNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "task_not_found", "There is no task with this id.")


class LookupNotUsableError(AppError):
    """A download cannot be created from this lookup; ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(
            409,
            "lookup_not_usable",
            "Look the item up again, then download it from the new lookup.",
            extensions={"reason": reason},
        )
        self.reason = reason


# Who sees what


def sees_everything(principal: Principal) -> bool:
    """Administrators see every user's tasks and downloads; anyone else who
    holds the Source Manager permission sees only their own (DJ-4, B5-3)."""
    return principal.role in _ADMINISTRATORS


def visible_to(principal: Principal, owner_id: uuid.UUID | None) -> bool:
    return sees_everything(principal) or owner_id == principal.user_id


# Starting tasks


async def _count_open(db: AsyncSession, now: datetime, *, user_id: uuid.UUID | None = None) -> int:
    statement = (
        select(func.count())
        .select_from(SourceTask)
        .join(Job, Job.id == SourceTask.job_id)
        .where(
            SourceTask.kind.in_(sorted(LOOKUP_KINDS)),
            SourceTask.created_at > now - OPEN_WINDOW,
            Job.state.in_(_OPEN_JOB_STATES),
        )
    )
    if user_id is not None:
        statement = statement.where(SourceTask.user_id == user_id)
    return int(await db.scalar(statement) or 0)


async def _check_limits(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(select(func.pg_advisory_xact_lock(TASK_LOCK)))
    now = await database_now(db)
    if await _count_open(db, now, user_id=user_id) >= MAX_OPEN_PER_USER:
        raise TooManyLookupsError
    if await _count_open(db, now) >= MAX_OPEN_TOTAL:
        raise TooManyLookupsError


async def _add_task(
    db: AsyncSession, kind: SourceTaskKind, provider_id: str, user_id: uuid.UUID
) -> SourceTask:
    task = SourceTask(id=uuid7(), kind=kind, provider_id=provider_id, user_id=user_id)
    db.add(task)
    await db.flush()
    await db.refresh(task, ["created_at"])
    return task


async def start_url_lookup(
    db: AsyncSession, registry: ProviderRegistry, *, user_id: uuid.UUID, url: str
) -> SourceTask:
    """Look up the item behind ``url``. The URL is checked here first (syntax
    and the providers' URL rules, no DNS); the downloader checks it again."""
    provider, validated = registry.find_for_url(url)
    provider_id = provider.info.id
    if Capability.RESOLVE_ITEM not in provider.info.capabilities:
        raise CapabilityNotSupportedError(provider_id, Capability.RESOLVE_ITEM)
    await _check_limits(db, user_id)
    task = await _add_task(db, SourceTaskKind.URL, provider_id, user_id)
    payload = LookupPayload(
        task_id=task.id, kind=SourceTaskKind.URL, provider_id=provider_id, url=validated.url
    )
    await _enqueue_lookup(db, task, payload, user_id)
    return task


async def start_search(
    db: AsyncSession,
    registry: ProviderRegistry,
    *,
    user_id: uuid.UUID,
    provider_id: str,
    terms: SourceSearchTerms,
    cursor: str | None,
) -> SourceTask:
    provider = registry.get(provider_id)
    if Capability.SEARCH not in provider.info.capabilities:
        raise CapabilityNotSupportedError(provider_id, Capability.SEARCH)
    terms.to_query()  # the query's own checks (printable text, durations)
    await _check_limits(db, user_id)
    task = await _add_task(db, SourceTaskKind.SEARCH, provider_id, user_id)
    payload = LookupPayload(
        task_id=task.id,
        kind=SourceTaskKind.SEARCH,
        provider_id=provider_id,
        search=terms,
        cursor=cursor,
    )
    await _enqueue_lookup(db, task, payload, user_id)
    return task


async def start_self_test(
    db: AsyncSession, registry: ProviderRegistry, *, user_id: uuid.UUID, provider_id: str
) -> SourceTask:
    """Run a provider's self-test; disabled providers can be tested too."""
    registry.status(provider_id)  # unknown providers: 404
    await _check_limits(db, user_id)
    task = await _add_task(db, SourceTaskKind.TEST, provider_id, user_id)
    payload = LookupPayload(task_id=task.id, kind=SourceTaskKind.TEST, provider_id=provider_id)
    await _enqueue_lookup(db, task, payload, user_id)
    return task


async def _enqueue_lookup(
    db: AsyncSession, task: SourceTask, payload: LookupPayload, user_id: uuid.UUID
) -> None:
    job = await enqueue(db, LOOKUP, payload, created_by=user_id)
    task.job_id = job.id
    await db.flush()
    log.info("source_task_started", task_id=str(task.id), kind=task.kind, provider=task.provider_id)


async def start_refresh(
    db: AsyncSession, registry: ProviderRegistry, *, user_id: uuid.UUID, provider_id: str
) -> SourceTask:
    """Refresh a provider's index now (the MediathekView film list).

    One refresh job per provider at a time, and at most one start every
    :data:`REFRESH_INTERVAL` (security note S9-6).
    """
    provider = registry.get(provider_id)
    if not isinstance(provider, MediathekViewProvider) or not provider.has_index:
        raise RefreshNotOfferedError
    await db.execute(select(func.pg_advisory_xact_lock(TASK_LOCK)))
    now = await database_now(db)
    last: datetime | None = await db.scalar(
        select(func.max(SourceTask.created_at)).where(
            SourceTask.kind == SourceTaskKind.REFRESH, SourceTask.provider_id == provider_id
        )
    )
    if last is not None and now - last < REFRESH_INTERVAL:
        wait = REFRESH_INTERVAL - (now - last)
        raise RefreshTooSoonError(max(1, int(wait.total_seconds()) + 1))
    task = await _add_task(db, SourceTaskKind.REFRESH, provider_id, user_id)
    job = await enqueue(
        db,
        REFRESH,
        RefreshPayload(task_id=task.id, provider_id=provider_id),
        idempotency_key=refresh_key(provider_id),
        created_by=user_id,
    )
    task.job_id = job.id
    await db.flush()
    log.info("source_task_started", task_id=str(task.id), kind=task.kind, provider=provider_id)
    return task


# Reading tasks


@dataclass(frozen=True, slots=True)
class TaskView:
    """A task as the API shows it: Core's record plus the checked result."""

    id: uuid.UUID
    kind: SourceTaskKind
    provider_id: str
    user_id: uuid.UUID
    created_at: datetime
    state: SourceTaskState
    error_code: str | None = None
    error_reason: str | None = None
    items: tuple[RemoteItem, ...] = ()
    next_cursor: str | None = None
    total: int | None = None
    self_test: SourceSelfTestResult | None = None
    refresh: SourceRefreshResult | None = None
    finished: bool = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "finished", self.state in (SourceTaskState.SUCCEEDED, SourceTaskState.FAILED)
        )


def single_line(value: str) -> str:
    return " ".join(strip_unsafe(value).split())


def _optional_line(value: str | None) -> str | None:
    if value is None:
        return None
    return single_line(value) or None


def checked_item(provider_id: str, data: ItemResult) -> RemoteItem:
    """A result item as a ``RemoteItem``; raises ``ValueError`` if it is unsafe."""
    if strip_unsafe(data.external_id) != data.external_id:
        msg = "unsafe characters in an external id"
        raise ValueError(msg)
    license_info = license_of(data.license)
    if license_info is not None:
        license_info = type(license_info)(
            name=single_line(license_info.name),
            spdx_id=license_info.spdx_id,
            attribution=_optional_line(license_info.attribution),
        )
    description = None if data.description is None else strip_unsafe(data.description).strip()
    return RemoteItem(
        provider_id=provider_id,
        external_id=data.external_id,
        kind=data.kind,
        title=single_line(data.title),
        url=data.url,
        description=description or None,
        duration_seconds=data.duration_seconds,
        size_bytes=data.size_bytes,
        published_at=data.published_at,
        available_from=data.available_from,
        available_until=data.available_until,
        availability=data.availability,
        drm_protected=data.drm_protected,
        license=license_info,
        channel=_optional_line(data.channel),
        series=_optional_line(data.series),
        private_copy_eligible=data.private_copy_eligible,
    )


def error_code(error: object) -> str:
    """The code of a job's failure (``{"type": code, "message": text}``, as
    the worker records it); the message is never shown (S9-7)."""
    code = error.get("type") if isinstance(error, dict) else None
    if isinstance(code, str) and _ERROR_CODE.fullmatch(code):
        return code
    return UNKNOWN_FAILURE


def error_reason(code: str, error: object) -> str | None:
    """The reason of an ``item_unavailable`` failure, such as
    ``sign_in_required``; only the codes of :data:`ITEM_UNAVAILABLE_REASONS`
    are shown, anything else the downloader wrote is ``None`` (PJ-1)."""
    if code != ItemUnavailableError.code or not isinstance(error, dict):
        return None
    reason = error.get("reason")
    return reason if isinstance(reason, str) and reason in ITEM_UNAVAILABLE_REASONS else None


async def read_result(
    db: AsyncSession, job_id: uuid.UUID, *, max_bytes: int = RESULT_MAX_BYTES
) -> str | None:
    """The job's result as JSON text, or ``None`` when it is missing or larger
    than ``max_bytes``; the size is read in the database first (S9-2)."""
    size = await db.scalar(
        select(func.octet_length(cast(Job.result, Text))).where(Job.id == job_id)
    )
    if size is None or size > max_bytes:
        return None
    text_value: str | None = await db.scalar(select(cast(Job.result, Text)).where(Job.id == job_id))
    return text_value


async def view(db: AsyncSession, task: SourceTask) -> TaskView:
    """The task's state and checked result (S9-2, S9-3, S9-7)."""
    base = TaskView(
        id=task.id,
        kind=task.kind,
        provider_id=task.provider_id,
        user_id=task.user_id,
        created_at=task.created_at,
        state=SourceTaskState.QUEUED,
    )
    job_id = task.job_id
    row = None
    if job_id is not None:
        row = (await db.execute(select(Job.state, Job.error).where(Job.id == job_id))).one_or_none()
    if job_id is None or row is None:
        return replace(base, state=SourceTaskState.FAILED, error_code="task_lost")
    state = _STATES.get(row.state, SourceTaskState.FAILED)
    if state is SourceTaskState.FAILED:
        code = error_code(row.error)
        return replace(
            base, state=state, error_code=code, error_reason=error_reason(code, row.error)
        )
    if state is not SourceTaskState.SUCCEEDED:
        return replace(base, state=state)
    raw = await read_result(db, job_id)
    if raw is None:
        return replace(base, state=SourceTaskState.FAILED, error_code="result_too_large")
    try:
        return replace(base, state=state, **_parsed(task, raw))
    except (ValidationError, ValueError):
        log.warning("source_task_result_invalid", task_id=str(task.id), kind=task.kind)
        return replace(base, state=SourceTaskState.FAILED, error_code="result_invalid")


def _parsed(task: SourceTask, raw: str) -> dict[str, Any]:
    """The fields of a ``TaskView`` that a result fills; strict JSON parsing."""
    if task.kind in ITEM_KINDS:
        lookup = LookupResult.model_validate_json(raw, strict=True)
        return {
            "items": tuple(checked_item(task.provider_id, data) for data in lookup.items),
            "next_cursor": lookup.next_cursor if task.kind is SourceTaskKind.SEARCH else None,
            "total": lookup.total,
        }
    if task.kind is SourceTaskKind.TEST:
        test = SourceSelfTestResult.model_validate_json(raw, strict=True)
        return {"self_test": _clean_test(test)}
    return {"refresh": SourceRefreshResult.model_validate_json(raw, strict=True)}


def _clean_test(result: SourceSelfTestResult) -> SourceSelfTestResult:
    checks = [
        check.model_copy(
            update={"name": single_line(check.name), "detail": single_line(check.detail)}
        )
        for check in result.checks
    ]
    return result.model_copy(update={"checks": checks})


async def get_task(db: AsyncSession, principal: Principal, task_id: uuid.UUID) -> TaskView:
    task = await db.get(SourceTask, task_id)
    if task is None or not visible_to(principal, task.user_id):
        raise TaskNotFoundError
    return await view(db, task)


async def lookup_item(
    db: AsyncSession, principal: Principal, task_id: uuid.UUID, external_id: str
) -> RemoteItem:
    """The item ``external_id`` from a finished lookup the caller may use (S9-1).

    The lookup must be a URL lookup or a search, visible to the caller and
    at most :data:`LOOKUP_MAX_AGE` old by Core's own record; the item must
    be one of its results.
    """
    task = await db.get(SourceTask, task_id)
    if task is None or not visible_to(principal, task.user_id):
        raise TaskNotFoundError
    if task.kind not in ITEM_KINDS:
        raise LookupNotUsableError("not_an_item_lookup")
    if await database_now(db) - task.created_at > LOOKUP_MAX_AGE:
        raise LookupNotUsableError("expired")
    current = await view(db, task)
    if current.state is not SourceTaskState.SUCCEEDED:
        raise LookupNotUsableError("not_finished" if not current.finished else "failed")
    for item in current.items:
        if item.external_id == external_id:
            return item
    raise LookupNotUsableError("item_not_in_lookup")
