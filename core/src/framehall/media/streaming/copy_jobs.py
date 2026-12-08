"""Download copies on the transcode worker (contract section 5).

Backend keeps the downloads (``offline_downloads``) and their API; Media makes
the files. When a download asks for a quality other than ``original``, Core
calls :func:`request_download_copy`: an existing copy is ready at once, else
the job ``media.download`` makes it. Copies have a queue of their own,
``copies``, which the transcode worker runs one job at a time, so they never
take the slots live streams need, and FFmpeg runs with a lower CPU priority.

The job tells Backend how it goes through the :class:`CopyReporter` that
Backend registers (:func:`set_copy_reporter`): progress about once a second,
the finished copy, or the failure. Every call names the copy key, which
several downloads may share; the job commits after each call. The reporter
also says whether any download still wants a copy: a copy nobody wants is not
started, or stops within :data:`COPY_CHECK_SECONDS`.

``media.download.sweep`` (hourly, transcode queue) removes copies no download
needs and work folders of jobs that cannot be running. It holds the lock
:func:`request_download_copy` takes while it reads the wanted keys and removes
copies, so a download created meanwhile never points at a removed copy.
"""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Protocol

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.config import Settings
from framehall.jobs.models import ACTIVE_STATES, Job, JobState
from framehall.jobs.service import enqueue
from framehall.jobs.types import JobContext, JobType, PermanentJobError
from framehall.library.models import AnalysisState, LibraryRoot, MediaVersion
from framehall.library.roots import is_within, media_roots
from framehall.media.analysis import analyze_file
from framehall.media.capabilities import ClientCapabilities
from framehall.media.commands import FfmpegCommand, FfmpegProgress, build_copy_command
from framehall.media.copies import (
    CopyCheckError,
    CopyNotPossibleError,
    CopyPlan,
    CopyQuality,
    copy_key,
    estimated_copy_bytes,
    plan_copy,
)
from framehall.media.errors import MediaError
from framehall.media.models import MediaAnalysis
from framehall.media.runner import stream_ffmpeg
from framehall.media.streaming.copy_cache import (
    COPY_FILE,
    copy_work_directory,
    discard_copy_work,
    find_copy,
    free_bytes,
    publish_copy,
    remove_stale_copies,
)
from framehall.media.streaming.streams import transcode_root
from framehall.media.tools import MediaTools

__all__ = [
    "COPIES_QUEUE",
    "COPY",
    "COPY_SWEEP",
    "CopiesBusyError",
    "CopyFailedError",
    "CopyPayload",
    "CopyReporter",
    "CopyRequest",
    "CopyResult",
    "CopySweepPayload",
    "CopySweepResult",
    "CopyTimeoutError",
    "request_download_copy",
    "set_copy_reporter",
]

log = structlog.get_logger(__name__)

COPIES_QUEUE = "copies"
# Copies queued or running at once. A copy takes an hour or more of CPU, so
# one account cannot fill the queue for everybody; joining the copy of the
# same file in the same quality is always possible.
COPY_JOBS_PER_ACCOUNT = 10
COPY_JOBS_PER_SERVER = 50
# A failed copy (a timeout, a missing file) is not tried again this soon.
COPY_FAILURE_PAUSE = timedelta(hours=1)
# How often a running copy checks that a download still wants it.
COPY_CHECK_SECONDS = 30.0
# Progress goes to Backend at most this often.
COPY_PROGRESS_SECONDS = 1.0
COPY_TIME_LIMIT = timedelta(hours=12)
# FFmpeg is stopped before the job's limit, so the downloads learn of it.
COPY_RUN_LIMIT = COPY_TIME_LIMIT - timedelta(minutes=30)
# Moving the index to the front (faststart) rewrites the file without progress.
COPY_STALL_SECONDS = 900.0
# Free space a copy needs: twice its expected size (faststart writes it twice)
# and a margin. FFmpeg stops a copy at three times its expected size.
COPY_SPACE_FACTOR = 2
COPY_SPACE_MARGIN = 1024**3
COPY_SIZE_LIMIT_FACTOR = 3
COPY_MIN_SIZE_LIMIT = 2 * 1024**3
COPY_MAX_SIZE_LIMIT = 200 * 1024**3
# A finished copy may be this much shorter than its file (whichever is more).
COPY_DURATION_TOLERANCE_SECONDS = 5.0
COPY_DURATION_TOLERANCE = 0.02
# Work folders outlive any job.
COPY_WORK_GRACE_SECONDS = COPY_TIME_LIMIT.total_seconds() + 3600.0
# pg_advisory_xact_lock key serialising requests for copies and the sweep ("FHMC").
COPIES_LOCK = 0x46484D43


class CopyReporter(Protocol):
    """Backend's side of a copy: the downloads that wait for it (all keyed by copy key)."""

    async def wanted(self, db: AsyncSession, key: str) -> bool:
        """Whether a download that is not deleted or expired waits for or uses the copy."""
        ...

    async def wanted_keys(self, db: AsyncSession) -> Collection[str]:
        """Keys of every copy a download that is not deleted or expired uses or waits for."""
        ...

    async def progress(self, db: AsyncSession, key: str, fraction: float) -> None: ...

    async def ready(self, db: AsyncSession, key: str, *, size_bytes: int, etag: str) -> None: ...

    async def failed(self, db: AsyncSession, key: str, code: str) -> None: ...


_reporter: CopyReporter | None = None


def set_copy_reporter(reporter: CopyReporter | None) -> None:
    """Register Backend's :class:`CopyReporter` (``None`` removes it).

    Without one, copies are still made and kept, and nothing is reported.
    """
    global _reporter
    _reporter = reporter


class CopyPayload(BaseModel):
    version_id: uuid.UUID
    key: str = Field(pattern=r"^[0-9a-f]{32}$")
    plan: CopyPlan


class CopyResult(BaseModel):
    size_bytes: int | None = None
    elapsed_seconds: float | None = None
    # Why nothing was made: file_changed, unwanted, published.
    skipped: str | None = None


COPY = JobType(
    "media.download",
    CopyPayload,
    queue=COPIES_QUEUE,
    max_attempts=2,
    timeout=COPY_TIME_LIMIT,
    # The jobs view must not tell who downloads what (Security DC-1).
    personal=True,
)


class CopySweepPayload(BaseModel):
    pass


class CopySweepResult(BaseModel):
    removed: int = 0


COPY_SWEEP = JobType(
    "media.download.sweep",
    CopySweepPayload,
    queue="transcode",
    priority=20,
    max_attempts=1,
    timeout=timedelta(minutes=10),
    every=timedelta(hours=1),
)


class CopyTimeoutError(MediaError):
    """FFmpeg did not finish the copy within :data:`COPY_RUN_LIMIT`."""

    code = "copy_timeout"


class CopiesBusyError(Exception):
    """The account or the server has as many copies queued as allowed: none is queued."""


class CopyFailedError(Exception):
    """This copy failed within :data:`COPY_FAILURE_PAUSE`."""


@dataclass(frozen=True, slots=True)
class CopyRequest:
    """What a new download of a transcoded quality starts with."""

    key: str
    ready: bool
    size_bytes: int | None
    etag: str | None
    omitted_subtitles: tuple[int, ...]
    job_id: uuid.UUID | None = None


# Core


async def request_download_copy(
    db: AsyncSession,
    settings: Settings,
    version: MediaVersion,
    quality: CopyQuality,
    capabilities: ClientCapabilities | None = None,
    *,
    account_id: uuid.UUID,
) -> CopyRequest:
    """Find or queue the copy of ``version`` in ``quality`` for an account (Core).

    A published copy is ready at once. Otherwise the copy that is queued or
    running is joined, or a new one is queued for the account: that raises
    :class:`CopyFailedError` within an hour of a failed one, and
    :class:`CopiesBusyError` when the account or the server has
    :data:`COPY_JOBS_PER_ACCOUNT` or :data:`COPY_JOBS_PER_SERVER` copies.
    Raises :class:`~framehall.media.copies.CopyNotPossibleError` for a file
    without analysed video, or a client that plays neither HEVC nor H.264.
    The caller commits and wakes the workers.
    """
    if version.analysis_state != AnalysisState.ANALYZED or version.analysis is None:
        msg = "the file is not analysed yet"
        raise CopyNotPossibleError(msg)
    analysis = MediaAnalysis.model_validate(version.analysis)
    plan = plan_copy(analysis, quality, capabilities)
    key = copy_key(version.id, version.fingerprint, plan)
    # One step for all of Core's processes and the sweep, until the caller
    # commits: counting and queueing, or finding the copy the new download uses.
    await db.execute(select(func.pg_advisory_xact_lock(COPIES_LOCK)))
    found = await asyncio.to_thread(find_copy, transcode_root(settings), key)
    if found is not None:
        return CopyRequest(
            key=key,
            ready=True,
            size_bytes=found.size_bytes,
            etag=found.etag,
            omitted_subtitles=plan.omitted_subtitles,
        )

    idempotency_key = f"download:{key}"
    ours = (Job.type == COPY.name) & (Job.idempotency_key == idempotency_key)
    active = Job.state.in_(ACTIVE_STATES)
    job_id = await db.scalar(select(Job.id).where(ours, active))
    if job_id is None:
        failed = exists().where(
            ours, Job.state == JobState.FAILED, Job.finished_at > func.now() - COPY_FAILURE_PAUSE
        )
        if await db.scalar(select(failed)):
            raise CopyFailedError
        server, account = (
            await db.execute(
                select(
                    func.count(), func.count().filter(Job.created_by_user_id == account_id)
                ).where(Job.type == COPY.name, active)
            )
        ).one()
        if server >= COPY_JOBS_PER_SERVER or account >= COPY_JOBS_PER_ACCOUNT:
            raise CopiesBusyError
        job = await enqueue(
            db,
            COPY,
            CopyPayload(version_id=version.id, key=key, plan=plan),
            idempotency_key=idempotency_key,
            created_by=account_id,
        )
        job_id = job.id
    return CopyRequest(
        key=key,
        ready=False,
        size_bytes=None,
        etag=None,
        omitted_subtitles=plan.omitted_subtitles,
        job_id=job_id,
    )


# Transcode worker: making a copy


class _UnwantedError(Exception):
    """No download wants the copy any more."""


@COPY.handler
async def make_download_copy(payload: CopyPayload, context: JobContext) -> CopyResult:
    settings = context.settings
    key = payload.key
    async with context.sessions() as db:
        version = await db.get(MediaVersion, payload.version_id)
        current = (
            version is not None
            and version.analysis_state == AnalysisState.ANALYZED
            and version.analysis is not None
            and copy_key(version.id, version.fingerprint, payload.plan) == key
        )
        if not current or version is None or version.analysis is None:
            await _report_failed(context, key, "file_changed")
            return CopyResult(skipped="file_changed")
        root = await db.get_one(LibraryRoot, version.root_id)
        root_path = Path(root.path)
        source = root_path / version.relative_path
        source_bytes = version.size_bytes
        analysis = MediaAnalysis.model_validate(version.analysis)
    if not await _wanted(context, key):
        return CopyResult(skipped="unwanted")

    cache = transcode_root(settings)
    published = await asyncio.to_thread(find_copy, cache, key)
    if published is not None:
        await _report_ready(context, key, published.size_bytes, published.etag)
        return CopyResult(size_bytes=published.size_bytes, skipped="published")
    allowed = await asyncio.to_thread(media_roots, settings)
    if not any(is_within(root_path, folder) for folder in allowed):
        await _report_failed(context, key, "media_root_unavailable")
        msg = "The library folder of this file is not available."
        raise PermanentJobError(msg, code="media_root_unavailable")
    expected = estimated_copy_bytes(analysis, payload.plan)
    if expected is None:  # bitrates unknown: a copy is rarely larger than its file
        expected = source_bytes
    needed = expected * COPY_SPACE_FACTOR + COPY_SPACE_MARGIN
    if await asyncio.to_thread(free_bytes, cache) < needed:
        await _report_failed(context, key, "copy_no_space")
        msg = "There is not enough free space for this download copy."
        raise PermanentJobError(msg, code="copy_no_space")

    started = time.monotonic()
    try:
        work = await asyncio.to_thread(copy_work_directory, cache, context.job_id)
        command = build_copy_command(
            source,
            analysis,
            payload.plan,
            work / COPY_FILE,
            allowed_roots=[root_path],
            max_file_bytes=_size_limit(expected),
            tools=MediaTools(),
        )
        await _run(context, key, command, analysis.duration_seconds)
        await _check_copy(work / COPY_FILE, cache, payload.plan, analysis.duration_seconds)
        finished = await asyncio.to_thread(
            publish_copy, cache, key, context.job_id, [s.forced for s in payload.plan.subtitles]
        )
    except _UnwantedError:
        await asyncio.to_thread(discard_copy_work, cache, context.job_id)
        log.info("media_copy_abandoned", key=key)
        return CopyResult(skipped="unwanted")
    except MediaError as exc:
        await asyncio.to_thread(discard_copy_work, cache, context.job_id)
        await _report_failed(context, key, exc.code)
        msg = "The download copy could not be made."
        raise PermanentJobError(msg, code=exc.code) from exc
    except Exception:
        # Tried again unless this was the last attempt: then the downloads
        # must not wait for it.
        await asyncio.to_thread(discard_copy_work, cache, context.job_id)
        if context.is_last_attempt:
            await _report_failed_quietly(context, key, "copy_failed")
        raise
    except BaseException:
        await asyncio.to_thread(discard_copy_work, cache, context.job_id)
        raise
    await _report_ready(context, key, finished.size_bytes, finished.etag)
    elapsed = round(time.monotonic() - started, 3)
    log.info("media_copy_made", key=key, size_bytes=finished.size_bytes, elapsed_seconds=elapsed)
    return CopyResult(size_bytes=finished.size_bytes, elapsed_seconds=elapsed)


async def _run(
    context: JobContext, key: str, command: FfmpegCommand, duration: float | None
) -> None:
    """Run FFmpeg, reporting progress; raises :class:`_UnwantedError` to stop it."""
    next_report = 0.0
    next_check = time.monotonic() + COPY_CHECK_SECONDS

    async def on_progress(block: FfmpegProgress) -> None:
        nonlocal next_report, next_check
        now = time.monotonic()
        if now >= next_check:
            next_check = now + COPY_CHECK_SECONDS
            if not await _wanted(context, key):
                raise _UnwantedError
        if duration and now >= next_report:
            next_report = now + COPY_PROGRESS_SECONDS
            done = min(max(block.out_time_seconds or 0.0, 0.0), duration)
            await context.report_progress(done, duration)
            # Finished only once published: the index is still to be written.
            await _report_progress(context, key, min(done / duration, 0.99))

    try:
        async with asyncio.timeout(COPY_RUN_LIMIT.total_seconds()):
            await stream_ffmpeg(command, on_progress=on_progress, stall_seconds=COPY_STALL_SECONDS)
    except TimeoutError as exc:
        msg = "the download copy took too long"
        raise CopyTimeoutError(msg) from exc


def _size_limit(expected: int) -> int:
    return min(max(expected * COPY_SIZE_LIMIT_FACTOR, COPY_MIN_SIZE_LIMIT), COPY_MAX_SIZE_LIMIT)


async def _check_copy(path: Path, cache: Path, plan: CopyPlan, duration: float | None) -> None:
    """FFprobe must find the planned tracks and the whole film in the copy.

    FFmpeg ends without an error when it stops at the size limit, so a copy
    much shorter than its source is refused.
    """
    found = await analyze_file(path, allowed_roots=[cache])
    tracks = (len(found.video_streams), len(found.audio_streams), len(found.subtitle_streams))
    if found.container != "mp4" or tracks != (1, len(plan.audio), len(plan.subtitles)):
        msg = "the download copy does not have the planned tracks"
        raise CopyCheckError(msg)
    if duration:
        missing = duration - (found.duration_seconds or 0.0)
        if missing > max(COPY_DURATION_TOLERANCE_SECONDS, duration * COPY_DURATION_TOLERANCE):
            msg = "the download copy is shorter than its file"
            raise CopyCheckError(msg)


async def _wanted(context: JobContext, key: str) -> bool:
    reporter = _reporter
    if reporter is None:
        return True
    async with context.sessions() as db:
        return await reporter.wanted(db, key)


async def _report_progress(context: JobContext, key: str, fraction: float) -> None:
    reporter = _reporter
    if reporter is None:
        return
    try:
        async with context.sessions() as db:
            await reporter.progress(db, key, fraction)
            await db.commit()
    except Exception as exc:  # progress is best effort: the copy goes on
        log.warning("media_copy_progress_not_reported", key=key, error=type(exc).__name__)


async def _report_ready(context: JobContext, key: str, size_bytes: int, etag: str) -> None:
    reporter = _reporter
    if reporter is None:
        return
    async with context.sessions() as db:
        await reporter.ready(db, key, size_bytes=size_bytes, etag=etag)
        await db.commit()


async def _report_failed_quietly(context: JobContext, key: str, code: str) -> None:
    try:
        await _report_failed(context, key, code)
    except Exception as exc:  # the job's own error is the one to raise
        log.warning("media_copy_failure_not_reported", key=key, error=type(exc).__name__)


async def _report_failed(context: JobContext, key: str, code: str) -> None:
    reporter = _reporter
    if reporter is None:
        return
    async with context.sessions() as db:
        await reporter.failed(db, key, code[:64])
        await db.commit()


# Transcode worker: the sweep


@COPY_SWEEP.handler
async def sweep_download_copies(payload: CopySweepPayload, context: JobContext) -> CopySweepResult:
    """Remove copies no download wants, and work folders of jobs that cannot be running."""
    reporter = _reporter
    cache = transcode_root(context.settings)
    if reporter is None:
        # Nothing says which copies are wanted: keep them all.
        removed = await asyncio.to_thread(
            remove_stale_copies, cache, (), grace=math.inf, work_grace=COPY_WORK_GRACE_SECONDS
        )
    else:
        async with context.sessions() as db:
            # No download is created while the wanted keys are read and copies go.
            await db.execute(select(func.pg_advisory_xact_lock(COPIES_LOCK)))
            keep = frozenset(await reporter.wanted_keys(db))
            removed = await asyncio.to_thread(
                remove_stale_copies, cache, keep, grace=0.0, work_grace=COPY_WORK_GRACE_SECONDS
            )
            await db.commit()
    if removed:
        log.info("media_copies_swept", removed=removed)
    return CopySweepResult(removed=removed)
