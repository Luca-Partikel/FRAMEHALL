"""``/api/v1/jobs``: background jobs for administrators (WP-B5).

Administrators see what the workers do and cancel jobs whose type allows it
(``JobType.cancellable``). Modules that keep their own state for their jobs
(playback, the Source Manager) control them through their own API instead.

Payloads, results and the text of progress messages stay on the server:
payloads can hold what a user typed (a Source Manager URL or search), results
are each module's business. A job shows only the ids, flags and numbers of
its payload (``references``), for example the library a scan walks.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError, ProblemDetails
from framehall.api.pagination import (
    DEFAULT_LIMIT,
    CursorParam,
    LimitParam,
    Page,
    decode_cursor,
    encode_cursor,
)
from framehall.auth.dependencies import client_ip, request_id
from framehall.auth.permissions import JobsManager
from framehall.db.session import get_session
from framehall.jobs import service as job_service
from framehall.jobs.models import (
    JOB_TYPE_MAX_LENGTH,
    JOB_TYPE_PATTERN,
    QUEUE_PATTERN,
    Job,
    JobEvent,
    JobInterruption,
    JobState,
)
from framehall.jobs.registry import load_job_types
from framehall.jobs.types import JobType
from framehall.server.audit import record_audit_event

router = APIRouter(prefix="/jobs", tags=["jobs"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
# The newest transitions shown with a job; a job that retried or was paused
# many times keeps more in ``job_events``.
EVENTS_SHOWN = 50


class JobProgressOut(BaseModel):
    current: float
    total: float | None


class JobErrorOut(BaseModel):
    code: str
    message: str


class JobOut(BaseModel):
    id: uuid.UUID
    type: str
    queue: str
    state: JobState
    priority: int
    attempts: int
    max_attempts: int
    references: dict[str, uuid.UUID | bool | int] = Field(
        description="The payload's ids, flags and whole numbers, such as `library_id`; no text."
    )
    progress: JobProgressOut | None
    error: JobErrorOut | None = Field(description="The last failure, also after a retry.")
    cancellable: bool = Field(description="Administrators may cancel jobs of this type here.")
    periodic: bool = Field(description="Workers keep one job of this type waiting.")
    cancel_requested: bool = Field(description="Running, and its worker stops it soon.")
    pause_requested: bool
    worker: str | None = Field(description="The worker running it.")
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    run_after: datetime = Field(description="When a waiting job may start.")
    started_at: datetime | None
    finished_at: datetime | None


class JobEventOut(BaseModel):
    id: uuid.UUID
    from_state: JobState | None
    to_state: JobState
    attempt: int
    worker: str | None
    details: dict[str, Any]
    created_at: datetime


class JobDetailOut(JobOut):
    events: list[JobEventOut] = Field(
        description=f"State changes, oldest first; the newest {EVENTS_SHOWN}."
    )


class JobNotCancellableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "job_not_cancellable",
            "Jobs of this type are not cancelled here: use the feature that started it.",
        )


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


def _references(payload: dict[str, Any]) -> dict[str, uuid.UUID | bool | int]:
    found: dict[str, uuid.UUID | bool | int] = {}
    for key, value in payload.items():
        if isinstance(value, bool | int):
            found[key] = value
        elif isinstance(value, str):
            try:
                found[key] = uuid.UUID(value)
            except ValueError:
                continue
    return found


def _progress(progress: dict[str, Any] | None) -> JobProgressOut | None:
    if not progress:
        return None
    return JobProgressOut(current=progress.get("current", 0), total=progress.get("total"))


def _error(error: dict[str, Any] | None) -> JobErrorOut | None:
    if not error:
        return None
    return JobErrorOut(code=str(error.get("type", "")), message=str(error.get("message", "")))


def _job_out(job: Job, job_type: JobType[Any] | None) -> dict[str, Any]:
    return {
        "id": job.id,
        "type": job.type,
        "queue": job.queue,
        "state": job.state,
        "priority": job.priority,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "references": _references(job.payload),
        "progress": _progress(job.progress),
        "error": _error(job.error),
        "cancellable": job_type is not None and job_type.cancellable,
        "periodic": job_type is not None and job_type.every is not None,
        "cancel_requested": job.interruption == JobInterruption.CANCEL,
        "pause_requested": job.interruption == JobInterruption.PAUSE,
        "worker": job.lease_owner,
        "created_by_user_id": job.created_by_user_id,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "run_after": job.run_after,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


async def _detail(db: AsyncSession, job: Job) -> JobDetailOut:
    events = list(
        await db.scalars(
            select(JobEvent)
            .where(JobEvent.job_id == job.id)
            .order_by(JobEvent.id.desc())
            .limit(EVENTS_SHOWN)
        )
    )
    return JobDetailOut(
        **_job_out(job, load_job_types().get(job.type)),
        events=[
            JobEventOut(
                id=event.id,
                from_state=event.from_state,
                to_state=event.to_state,
                attempt=event.attempt,
                worker=event.worker,
                details=event.details,
                created_at=event.created_at,
            )
            for event in reversed(events)
        ],
    )


@router.get(
    "",
    summary="Background jobs",
    description="Newest first. Filters: `state` (repeat it for several), `queue`, `type`. "
    "ADMIN and SUPERADMIN.",
    responses=_problems(400, 401, 403, 422),
)
async def list_jobs(
    principal: JobsManager,
    db: DbSession,
    state: Annotated[list[JobState] | None, Query()] = None,
    queue: Annotated[str | None, Query(pattern=QUEUE_PATTERN)] = None,
    job_type: Annotated[
        str | None,
        Query(alias="type", max_length=JOB_TYPE_MAX_LENGTH, pattern=JOB_TYPE_PATTERN),
    ] = None,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[JobOut]:
    query = select(Job).order_by(Job.id.desc()).limit(limit + 1)
    if state:
        query = query.where(Job.state.in_(state))
    if queue is not None:
        query = query.where(Job.queue == queue)
    if job_type is not None:
        query = query.where(Job.type == job_type)
    after = decode_cursor(cursor)
    if after is not None:
        query = query.where(Job.id < after)
    jobs = list(await db.scalars(query))
    more = len(jobs) > limit
    jobs = jobs[:limit]
    registry = load_job_types()
    return Page[JobOut](
        items=[JobOut(**_job_out(job, registry.get(job.type))) for job in jobs],
        next_cursor=encode_cursor(jobs[-1].id) if more and jobs else None,
    )


@router.get(
    "/{job_id}",
    summary="A background job and its state changes",
    description="ADMIN and SUPERADMIN.",
    responses=_problems(401, 403, 404),
)
async def get_job(job_id: uuid.UUID, principal: JobsManager, db: DbSession) -> JobDetailOut:
    return await _detail(db, await job_service.get_job(db, job_id))


@router.post(
    "/{job_id}/cancel",
    summary="Cancel a background job",
    description="A waiting or paused job is `cancelled` at once; a running one keeps "
    "running with `cancel_requested` until its worker stops it, within seconds. "
    "`409 job_not_cancellable` for types that are not cancelled here (`cancellable`), "
    "`409 job_state_conflict` for a finished job. Audited as `job.cancelled`. "
    "ADMIN and SUPERADMIN.",
    responses=_problems(401, 403, 404, 409),
)
async def cancel_job(
    job_id: uuid.UUID, principal: JobsManager, db: DbSession, request: Request
) -> JobDetailOut:
    job = await job_service.get_job(db, job_id, for_update=True)
    job_type = load_job_types().get(job.type)
    if job_type is None or not job_type.cancellable:
        raise JobNotCancellableError
    before = job.state
    if job.interruption != JobInterruption.CANCEL:
        job = await job_service.cancel_job(db, job_id)
        record_audit_event(
            db,
            "job.cancelled",
            actor_user_id=principal.user_id,
            target_type="job",
            target_id=job.id,
            ip_address=client_ip(request),
            request_id=request_id(request),
            details={"type": job.type, "queue": job.queue, "state": before.value},
        )
    await db.commit()
    await db.refresh(job)
    return await _detail(db, job)
