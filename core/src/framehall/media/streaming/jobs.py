"""HLS runs of playback sessions and the sweep of ended streams (transcode worker).

Core only reads the transcode cache; the transcode worker alone writes it.
Both job types are on the ``transcode`` queue:

- ``media.stream`` runs FFmpeg for one session from one piece to the end of
  the file (:func:`~framehall.media.runner.run_stream`). Core queues the
  first run when a session starts (:func:`start_first_run`, registered with
  ``set_run_starter``) and another one after a seek (:func:`request_run`),
  which cancels the session's current run. A session has at most one run
  going; it ends with ``failed`` when FFmpeg fails.
- ``media.stream.sweep`` ends stale sessions (Backend's
  ``end_stale_sessions``) and deletes the stream folders of ended sessions
  and the subtitles of files that are gone or changed. It queues itself
  again while sessions are live or folders are left.
- ``media.subtitles`` converts the text subtitles of one file to WebVTT
  (:mod:`framehall.media.streaming.subtitles`). Core queues it when a player
  asks for subtitles that are not converted yet (:func:`request_subtitles`),
  and a little after an HLS session starts on a file that has some. Each
  conversion reads a whole file, so few run at once, none starts or goes on
  while no live session plays the file, and a failed one is not repeated
  for an hour (Security SB-1).
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import os
import re
import shutil
import stat
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.jobs.models import ACTIVE_STATES, Job, JobInterruption, JobState
from framehall.jobs.service import database_now, enqueue, transition
from framehall.jobs.types import JobContext, JobType, PermanentJobError
from framehall.library.models import AnalysisState, LibraryRoot, MediaVersion
from framehall.library.roots import is_within, media_roots
from framehall.media.commands import (
    FfmpegCommand,
    FfmpegProgress,
    build_subtitles_command,
    run_ffmpeg,
)
from framehall.media.decision import StreamAction
from framehall.media.errors import MediaCommandError, MediaError, TranscodeError
from framehall.media.hwaccel import VideoEncoder
from framehall.media.layout import MAX_RUNS, PieceKind, StreamLayout
from framehall.media.models import MediaAnalysis
from framehall.media.runner import run_stream
from framehall.media.streaming.streams import (
    SessionStream,
    session_stream,
    stream_layout,
    transcode_root,
)
from framehall.media.streaming.subtitles import (
    MAX_SUBTITLE_BYTES,
    discard_work,
    publish_subtitles,
    remove_stale_subtitles,
    subtitle_key,
    subtitle_versions,
    subtitles_converted,
    text_subtitle_indexes,
    work_directory,
)
from framehall.media.tools import MediaTools
from framehall.playback.ending import end_sessions, end_stale_sessions
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from framehall.playback.service import set_run_starter
from framehall.playback.tokens import IDLE_TIMEOUT

__all__ = [
    "STREAM",
    "SUBTITLES",
    "SWEEP",
    "SWEEP_SECONDS",
    "RunStoppingError",
    "StreamPayload",
    "StreamResult",
    "SubtitlesBusyError",
    "SubtitlesFailedError",
    "SubtitlesPayload",
    "SubtitlesResult",
    "SweepPayload",
    "SweepResult",
    "remove_ended_streams",
    "request_run",
    "request_subtitles",
    "schedule_sweep",
    "start_first_run",
]

log = structlog.get_logger(__name__)

SWEEP_SECONDS = 60
# A stream folder younger than this is never swept: its session may have
# started after the sweep read the live sessions.
SWEEP_GRACE_SECONDS = 120
# Copied video is cut quickly; a waiting copy run goes before transcodes.
COPY_PRIORITY = 10
# How often a run checks that its session still wants it. A replaced run
# stops at the next check: it holds a worker slot until then (Security SR-1).
# Ending a session cancels its run, but a deleted account or profile removes
# the row without that (Security PB-5).
SESSION_CHECK_SECONDS = 2.0
# Subtitles are read once per file; a session starting on a file with some
# queues them this much later, so its first run gets the disk first.
SUBTITLE_PREFETCH_SECONDS = 5.0
SUBTITLE_TIME_LIMIT = 55 * 60.0
# A work folder older than this belongs to a conversion that cannot be running.
SUBTITLE_WORK_GRACE_SECONDS = 2 * 3600.0
# Conversions queued or running at once (Security SB-1). Joining the one of
# the same file is always possible; a new one past a limit is not queued.
SUBTITLE_JOBS_PER_SERVER = 2
SUBTITLE_JOBS_PER_ACCOUNT = 1
# A failed conversion (a timeout, a missing file) is not repeated this soon.
SUBTITLE_FAILURE_PAUSE = timedelta(hours=1)
# How often a conversion checks that a live session still plays its file.
SUBTITLE_CHECK_SECONDS = 10.0
# Below the stream runs: a player waits for a run, it retries subtitles.
SUBTITLE_PRIORITY = -10
# pg_advisory_xact_lock key serialising the queueing of conversions ("FHMS").
SUBTITLES_LOCK = 0x46484D53
_STREAM_NAME = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class StreamPayload(BaseModel):
    session_id: uuid.UUID
    # The piece the run must make servable (keyframe ordinal or segment number).
    piece: int = Field(ge=0)


class StreamResult(BaseModel):
    run: int | None = None
    first: int | None = None
    elapsed_seconds: float | None = None
    # Why nothing ran: session_ended, superseded, file_changed.
    skipped: str | None = None


# One FFmpeg run of an HLS session, to the end of the file. Not retried: after
# a failure the session ends; after a crash the player's next request starts
# a new run.
STREAM = JobType(
    "media.stream",
    StreamPayload,
    queue="transcode",
    max_attempts=1,
    timeout=timedelta(hours=12),
    personal=True,
)


class SweepPayload(BaseModel):
    pass


class SweepResult(BaseModel):
    ended: int = 0
    removed: int = 0
    live: int = 0


SWEEP = JobType(
    "media.stream.sweep",
    SweepPayload,
    queue="transcode",
    priority=20,
    max_attempts=1,
    timeout=timedelta(minutes=10),
)


class SubtitlesPayload(BaseModel):
    version_id: uuid.UUID
    # Names the state of the file the subtitles are converted from.
    key: str = Field(pattern=r"^[0-9a-f]{32}$")


class SubtitlesResult(BaseModel):
    streams: list[int] = Field(default_factory=list)
    # Why nothing ran: file_changed, no_text_subtitles, converted, no_session.
    skipped: str | None = None


# All text subtitles of one file to WebVTT, in one pass over the file. The
# job's creator is the account it was queued for (the per-account limit).
SUBTITLES = JobType(
    "media.subtitles",
    SubtitlesPayload,
    queue="transcode",
    priority=SUBTITLE_PRIORITY,
    max_attempts=2,
    timeout=timedelta(hours=1),
    personal=True,
)


class SubtitlesBusyError(Exception):
    """The server or the account has as many conversions as allowed: none is queued."""


class SubtitlesFailedError(Exception):
    """This state of the file failed to convert within :data:`SUBTITLE_FAILURE_PAUSE`."""


# Core: queueing runs


class RunStoppingError(Exception):
    """A run the session replaced is still stopping: no further run starts yet.

    Each session then holds at most two worker slots, its run and one that is
    stopping, however fast the player seeks (Security SR-1).
    """


async def _version_and_stream(
    db: AsyncSession, session: PlaybackSession
) -> tuple[MediaVersion, SessionStream] | None:
    version = await db.get(MediaVersion, session.version_id)
    if version is None or version.fingerprint != session.file_fingerprint:
        return None
    stream = await session_stream(db, session, version)
    return None if stream is None else (version, stream)


async def _enqueue_run(
    db: AsyncSession, session: PlaybackSession, piece: int, kind: PieceKind
) -> Job:
    return await enqueue(
        db,
        STREAM,
        StreamPayload(session_id=session.id, piece=piece),
        priority=COPY_PRIORITY if kind is PieceKind.GOP else None,
    )


async def start_first_run(db: AsyncSession, session: PlaybackSession) -> uuid.UUID | None:
    """Run starter for ``framehall.playback.service.set_run_starter`` (Core, before commit).

    Queues the run that starts at the session's start position, and the sweep.
    """
    found = await _version_and_stream(db, session)
    if found is None:
        log.warning("media_stream_not_started", session_id=str(session.id))
        return None
    version, stream = found
    job = await _enqueue_run(db, session, stream.first_piece(session.start_seconds), stream.kind)
    await schedule_sweep(db)
    await _prefetch_subtitles(db, session, version)
    return job.id


async def request_subtitles(
    db: AsyncSession, version: MediaVersion, *, account_id: uuid.UUID, delay: float = 0.0
) -> uuid.UUID:
    """Queue the conversion of the file's text subtitles for an account (Core).

    One conversion per state of the file: one that is queued or running is
    returned. A new one raises :class:`SubtitlesFailedError` while a failed
    one is recent, and :class:`SubtitlesBusyError` when the server or the
    account has :data:`SUBTITLE_JOBS_PER_SERVER` or
    :data:`SUBTITLE_JOBS_PER_ACCOUNT` conversions (Security SB-1). The caller
    commits and wakes the workers.
    """
    key = subtitle_key(version.fingerprint)
    idempotency_key = f"subtitles:{version.id}:{key}"
    # Counting and queueing are one step for all of Core's processes.
    await db.execute(select(func.pg_advisory_xact_lock(SUBTITLES_LOCK)))
    ours = (Job.type == SUBTITLES.name) & (Job.idempotency_key == idempotency_key)
    active = Job.state.in_(ACTIVE_STATES)
    current = await db.scalar(select(Job.id).where(ours, active))
    if current is not None:
        return current
    failed = exists().where(
        ours,
        Job.state == JobState.FAILED,
        Job.finished_at > func.now() - SUBTITLE_FAILURE_PAUSE,
    )
    if await db.scalar(select(failed)):
        raise SubtitlesFailedError
    server, account = (
        await db.execute(
            select(func.count(), func.count().filter(Job.created_by_user_id == account_id)).where(
                Job.type == SUBTITLES.name, active
            )
        )
    ).one()
    if server >= SUBTITLE_JOBS_PER_SERVER or account >= SUBTITLE_JOBS_PER_ACCOUNT:
        raise SubtitlesBusyError
    job = await enqueue(
        db,
        SUBTITLES,
        SubtitlesPayload(version_id=version.id, key=key),
        delay=timedelta(seconds=delay) if delay > 0 else None,
        idempotency_key=idempotency_key,
        created_by=account_id,
    )
    return job.id


async def _prefetch_subtitles(
    db: AsyncSession, session: PlaybackSession, version: MediaVersion
) -> None:
    """Convert the subtitles of a file a session plays, before a player asks for them.

    A file whose subtitles are converted already makes a job that only checks
    that and ends. Past a limit, or after a failure, nothing is queued: the
    player's request for the subtitles asks again.
    """
    if version.analysis is None:
        return
    if not text_subtitle_indexes(MediaAnalysis.model_validate(version.analysis)):
        return
    try:
        await request_subtitles(
            db, version, account_id=session.account_id, delay=SUBTITLE_PREFETCH_SECONDS
        )
    except (SubtitlesBusyError, SubtitlesFailedError) as exc:
        log.info(
            "media_subtitles_not_prefetched",
            version_id=str(version.id),
            reason="failed" if isinstance(exc, SubtitlesFailedError) else "busy",
        )


async def request_run(
    db: AsyncSession,
    session_id: uuid.UUID,
    piece: int,
    *,
    keep: Callable[[Job], bool] | None = None,
) -> uuid.UUID | None:
    """Replace the session's current run with one that makes ``piece`` servable (Core).

    Locks the session row; the caller commits and wakes the workers. The
    current run stays when it starts at ``piece`` or ``keep`` accepts it
    (decided again under the lock: two requests of one seek must not replace
    each other's runs). Returns the session's run, or ``None`` when the
    session ended.
    """
    session = await db.get(
        PlaybackSession, session_id, with_for_update=True, populate_existing=True
    )
    if session is None or session.state == PlaybackState.ENDED:
        return None
    found = await _version_and_stream(db, session)
    if found is None:
        return None
    _, stream = found
    if session.transcode_job_id is not None:
        current = await db.get(
            Job, session.transcode_job_id, with_for_update=True, populate_existing=True
        )
        if current is not None and not current.state.is_final:
            if current.payload.get("piece") == piece or (keep is not None and keep(current)):
                return current.id
            if current.state == JobState.RUNNING:
                if await _stopping_run(db, session.id, current.id):
                    raise RunStoppingError
                current.interruption = JobInterruption.CANCEL
            else:
                transition(db, current, JobState.CANCELLED, now=await database_now(db))
    job = await _enqueue_run(db, session, piece, stream.kind)
    session.transcode_job_id = job.id
    log.info("media_stream_run_requested", session_id=str(session.id), piece=piece)
    return job.id


async def _stopping_run(db: AsyncSession, session_id: uuid.UUID, current: uuid.UUID) -> bool:
    """Whether another run of the session is still running: one it replaced."""
    found = await db.scalar(
        select(
            exists().where(
                Job.type == STREAM.name,
                Job.state == JobState.RUNNING,
                Job.id != current,
                Job.payload["session_id"].astext == str(session_id),
            )
        )
    )
    return bool(found)


async def schedule_sweep(db: AsyncSession, *, delay: float = SWEEP_SECONDS) -> None:
    """Queue a sweep in about ``delay`` seconds, at most one per minute (the caller commits)."""
    slot = math.floor((time.time() + delay) / SWEEP_SECONDS)
    await enqueue(
        db,
        SWEEP,
        SweepPayload(),
        delay=timedelta(seconds=delay),
        idempotency_key=f"stream-sweep:{slot}",
    )


# Transcode worker: one run


def _open_root(root: Path) -> int:
    root.mkdir(parents=True, exist_ok=True)
    return os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)


def prepare_stream_directory(layout: StreamLayout) -> None:
    """Create the stream folder in the transcode cache; never through a link."""
    if layout.root is None:
        msg = "stream layouts of sessions name the transcode cache"
        raise ValueError(msg)
    root_fd = _open_root(layout.root)
    try:
        name = layout.directory.relative_to(layout.root).as_posix()
        with contextlib.suppress(FileExistsError):
            os.mkdir(name, dir_fd=root_fd)
        info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode):
            msg = f"stream folder {name} is not a directory"
            raise MediaError(msg)
    finally:
        os.close(root_fd)


def make_room(layout: StreamLayout, piece: int) -> None:
    """Remove runs until another one fits, those farthest from ``piece`` first."""
    runs = layout.runs()
    while len(runs) >= MAX_RUNS:
        farthest = max(runs, key=lambda run: (abs(run.first - piece), -run.number))
        layout.remove_run(farthest)
        runs.remove(farthest)


class _SessionGoneError(Exception):
    """The session of a running stream ended, was deleted or got another run."""


async def _still_wanted(context: JobContext, session_id: uuid.UUID) -> bool:
    async with context.sessions() as db:
        session = await db.get(PlaybackSession, session_id)
        return (
            session is not None
            and session.state != PlaybackState.ENDED
            and session.transcode_job_id == context.job_id
        )


def _has_init(layout: StreamLayout) -> bool:
    try:
        with layout.open_init():
            return True
    except MediaError:
        return False


async def _end_failed(context: JobContext, session_id: uuid.UUID, code: str) -> None:
    """End the session as failed, unless another run replaced this one meanwhile."""
    async with context.sessions() as db:
        ended = await end_sessions(
            db,
            (PlaybackSession.id == session_id)
            & (PlaybackSession.transcode_job_id == context.job_id),
            EndedReason.FAILED,
        )
        if ended:
            await db.execute(
                update(PlaybackSession)
                .where(PlaybackSession.id == session_id)
                .values(error_code=code[:64])
            )
        await db.commit()


@STREAM.handler
async def run_session_stream(payload: StreamPayload, context: JobContext) -> StreamResult:
    settings = context.settings
    async with context.sessions() as db:
        session = await db.get(PlaybackSession, payload.session_id)
        if session is None or session.state == PlaybackState.ENDED:
            return StreamResult(skipped="session_ended")
        if session.transcode_job_id != context.job_id:
            return StreamResult(skipped="superseded")
        found = await _version_and_stream(db, session)
        if found is None:
            await end_sessions(db, PlaybackSession.id == session.id, EndedReason.FILE_CHANGED)
            await db.commit()
            return StreamResult(skipped="file_changed")
        version, stream = found
        root = await db.get_one(LibraryRoot, version.root_id)
        root_path = Path(root.path)
        source = root_path / version.relative_path
        analysis = MediaAnalysis.model_validate(version.analysis)
        output_dir = session.output_dir

    # No database connection is held while FFmpeg runs.
    allowed = await asyncio.to_thread(media_roots, settings)
    if not any(is_within(root_path, folder) for folder in allowed):
        await _end_failed(context, payload.session_id, "media_root_unavailable")
        msg = "The library folder of this file is not available."
        raise PermanentJobError(msg, code="media_root_unavailable")
    layout = stream_layout(settings, output_dir, stream.kind)
    await asyncio.to_thread(prepare_stream_directory, layout)
    await asyncio.to_thread(make_room, layout, payload.piece)

    video = stream.decision.video
    encoder = (
        VideoEncoder(codec=video.codec)
        if video is not None and video.action is StreamAction.TRANSCODE
        else None
    )
    end = stream.plan.end
    active = False
    next_check = time.monotonic() + SESSION_CHECK_SECONDS

    async def on_progress(block: FfmpegProgress) -> None:
        nonlocal active, next_check
        if time.monotonic() >= next_check:
            next_check = time.monotonic() + SESSION_CHECK_SECONDS
            if not await _still_wanted(context, payload.session_id):
                raise _SessionGoneError
        if not active and await asyncio.to_thread(_has_init, layout):
            active = True
            async with context.sessions() as db:
                await db.execute(
                    update(PlaybackSession)
                    .where(
                        PlaybackSession.id == payload.session_id,
                        PlaybackSession.state == PlaybackState.STARTING,
                    )
                    .values(
                        state=PlaybackState.ACTIVE,
                        video_encoder=encoder.model_dump(mode="json") if encoder else None,
                    )
                )
                await db.commit()
        done = min(max(block.out_time_seconds or 0.0, 0.0), end)
        await context.report_progress(done, end)

    try:
        result = await run_stream(
            layout,
            payload.piece,
            source=source,
            analysis=analysis,
            decision=stream.decision,
            allowed_roots=[root_path],
            tools=MediaTools(),
            segment_seconds=stream.plan.segment_seconds,
            keyframes=stream.keyframes,
            video_encoder=encoder,
            on_progress=on_progress,
        )
    except _SessionGoneError:
        log.info("media_stream_run_abandoned", session_id=str(payload.session_id))
        return StreamResult(skipped="session_ended")
    except MediaError as exc:
        await _end_failed(context, payload.session_id, exc.code)
        msg = "The stream could not be converted."
        raise PermanentJobError(msg, code=exc.code) from exc
    return StreamResult(
        run=result.run.number,
        first=result.run.first,
        elapsed_seconds=round(result.elapsed_seconds, 3),
    )


# Transcode worker: subtitles


@SUBTITLES.handler
async def convert_subtitles(payload: SubtitlesPayload, context: JobContext) -> SubtitlesResult:
    settings = context.settings
    async with context.sessions() as db:
        version = await db.get(MediaVersion, payload.version_id)
        if (
            version is None
            or version.analysis_state != AnalysisState.ANALYZED
            or version.analysis is None
            or subtitle_key(version.fingerprint) != payload.key
        ):
            return SubtitlesResult(skipped="file_changed")
        root = await db.get_one(LibraryRoot, version.root_id)
        root_path = Path(root.path)
        source = root_path / version.relative_path
        analysis = MediaAnalysis.model_validate(version.analysis)

    indexes = text_subtitle_indexes(analysis)
    if not indexes:
        return SubtitlesResult(skipped="no_text_subtitles")
    cache = transcode_root(settings)
    if await asyncio.to_thread(subtitles_converted, cache, payload.version_id, payload.key):
        return SubtitlesResult(skipped="converted")
    if not await _version_played(context, payload.version_id):
        return SubtitlesResult(skipped="no_session")
    allowed = await asyncio.to_thread(media_roots, settings)
    if not any(is_within(root_path, folder) for folder in allowed):
        msg = "The library folder of this file is not available."
        raise PermanentJobError(msg, code="media_root_unavailable")

    work = await asyncio.to_thread(work_directory, cache, payload.version_id, context.job_id)
    try:
        command = build_subtitles_command(
            source,
            analysis,
            indexes,
            work,
            allowed_roots=[root_path],
            # Larger than the published limit: an oversized file is left out.
            max_file_bytes=MAX_SUBTITLE_BYTES + 1,
            tools=MediaTools(),
        )
        played = await _convert_while_played(context, payload.version_id, command)
    except (TranscodeError, MediaCommandError) as exc:
        # The file's subtitles cannot be read: none is offered until it changes.
        await asyncio.to_thread(
            publish_subtitles, cache, payload.version_id, payload.key, context.job_id, ()
        )
        msg = "The subtitles of this file could not be converted."
        raise PermanentJobError(msg, code=exc.code) from exc
    except MediaError as exc:
        # A missing file or a timeout: a later request tries again.
        await asyncio.to_thread(discard_work, cache, payload.version_id, context.job_id)
        msg = "The subtitles of this file could not be read."
        raise PermanentJobError(msg, code=exc.code) from exc
    except BaseException:
        await asyncio.to_thread(discard_work, cache, payload.version_id, context.job_id)
        raise
    if not played:
        await asyncio.to_thread(discard_work, cache, payload.version_id, context.job_id)
        log.info("media_subtitles_abandoned", version_id=str(payload.version_id))
        return SubtitlesResult(skipped="no_session")
    published = await asyncio.to_thread(
        publish_subtitles, cache, payload.version_id, payload.key, context.job_id, indexes
    )
    log.info(
        "media_subtitles_converted",
        version_id=str(payload.version_id),
        streams=published,
        left_out=sorted(set(indexes) - set(published)),
    )
    return SubtitlesResult(streams=published)


async def _version_played(context: JobContext, version_id: uuid.UUID) -> bool:
    """Whether a live playback session plays the version."""
    now = datetime.now(UTC)
    async with context.sessions() as db:
        played = await db.scalar(
            select(
                exists().where(
                    PlaybackSession.version_id == version_id,
                    PlaybackSession.state != PlaybackState.ENDED,
                    PlaybackSession.expires_at > now,
                    PlaybackSession.last_request_at > now - IDLE_TIMEOUT,
                )
            )
        )
    return bool(played)


async def _convert_while_played(
    context: JobContext, version_id: uuid.UUID, command: FfmpegCommand
) -> bool:
    """Run the conversion; stop FFmpeg and return ``False`` once no live session plays the file."""
    conversion = asyncio.ensure_future(run_ffmpeg(command, time_limit=SUBTITLE_TIME_LIMIT))
    try:
        while True:
            done, _ = await asyncio.wait({conversion}, timeout=SUBTITLE_CHECK_SECONDS)
            if done:
                conversion.result()
                return True
            if not await _version_played(context, version_id):
                return False
    finally:
        if not conversion.done():
            conversion.cancel()  # run_tool stops FFmpeg
            await asyncio.wait({conversion})
        if not conversion.cancelled():
            conversion.exception()  # an outcome after the decision is dropped, not reported


# Transcode worker: the sweep


def remove_ended_streams(root: Path, keep: set[str], *, grace: float) -> tuple[int, int]:
    """Delete stream folders of the transcode cache except ``keep``.

    Only folders named like a session id are touched, and only once they are
    ``grace`` seconds old. A link is removed itself, never followed; folders
    are deleted through descriptors (Security RC-6). Returns how many were
    removed and how many are left for a later sweep.
    """
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except FileNotFoundError:
        return 0, 0
    removed = left = 0
    now = time.time()
    try:
        with os.scandir(root_fd) as entries:
            names = [entry.name for entry in entries if _STREAM_NAME.fullmatch(entry.name)]
        for name in names:
            if name in keep:
                continue
            try:
                info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
                if now - info.st_mtime < grace:
                    left += 1
                    continue
                if stat.S_ISDIR(info.st_mode):
                    shutil.rmtree(name, dir_fd=root_fd)
                else:
                    os.unlink(name, dir_fd=root_fd)
                removed += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                log.warning("media_stream_not_removed", stream=name, error=type(exc).__name__)
                left += 1
    finally:
        os.close(root_fd)
    return removed, left


async def _sweep_subtitles(context: JobContext, cache: Path) -> int:
    """Remove subtitles of files that were deleted or changed."""
    versions = await asyncio.to_thread(subtitle_versions, cache)
    if not versions:
        return 0
    async with context.sessions() as db:
        found = await db.scalars(select(MediaVersion).where(MediaVersion.id.in_(versions)))
        keys = {version.id: subtitle_key(version.fingerprint) for version in found}
    return await asyncio.to_thread(
        remove_stale_subtitles,
        cache,
        keys,
        grace=SWEEP_GRACE_SECONDS,
        work_grace=SUBTITLE_WORK_GRACE_SECONDS,
    )


@SWEEP.handler
async def sweep_streams(payload: SweepPayload, context: JobContext) -> SweepResult:
    async with context.sessions() as db:
        ended = await end_stale_sessions(db)
        await db.commit()
        live = {
            name
            for name in await db.scalars(
                select(PlaybackSession.output_dir).where(
                    PlaybackSession.state != PlaybackState.ENDED,
                    PlaybackSession.output_dir.is_not(None),
                )
            )
            if name is not None
        }
        any_live = bool(
            await db.scalar(select(exists().where(PlaybackSession.state != PlaybackState.ENDED)))
        )
    cache = transcode_root(context.settings)
    removed, left = await asyncio.to_thread(
        remove_ended_streams, cache, live, grace=SWEEP_GRACE_SECONDS
    )
    removed += await _sweep_subtitles(context, cache)
    if any_live or left:
        async with context.sessions() as db:
            await schedule_sweep(db)
            await db.commit()
    if ended or removed:
        log.info("media_streams_swept", ended=len(ended), removed=removed, left=left)
    return SweepResult(ended=len(ended), removed=removed, live=len(live))


# Core starts the first run of every HLS session it creates. The API imports
# this module through the stream router, workers through JOB_MODULES.
set_run_starter(start_first_run)
