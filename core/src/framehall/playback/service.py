"""Starting, reporting and stopping playback sessions.

Starting decides how a version plays with the Media Engine's
``decide_playback``, freezes the HLS segment plan, checks the limits under
transaction-scoped advisory locks and stores the session with the hash of a
new stream token. The Media Engine's stream router serves the media URLs;
for HLS a run starter it registers queues the first FFmpeg run.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.db.ids import uuid7
from framehall.library.item_schemas import ProgressUpdate
from framehall.library.items import (
    ItemNotFoundError,
    NotPlayableError,
    require_profile,
    set_progress,
    visible_item,
)
from framehall.library.keyframes import keyframes_failed, schedule_keyframes, stored_keyframes
from framehall.library.models import PLAYABLE_KINDS, AnalysisState, MediaItem, MediaVersion
from framehall.media import (
    BASELINE_CAPABILITIES,
    MAX_PIECES_PER_SEGMENT,
    ClientCapabilities,
    Delivery,
    MediaAnalysis,
    PlaybackDecision,
    PlaybackMode,
    PlaybackNotPossibleError,
    PlaybackRequest,
    PlaybackStreamNotFoundError,
    SegmentPlan,
    StreamAction,
    decide_playback,
    densest_segment,
    fixed_segment_plan,
    keyframe_segment_plan,
)
from framehall.playback.ending import end_sessions
from framehall.playback.models import (
    EndedReason,
    PlaybackSession,
    PlaybackState,
)
from framehall.playback.schemas import PlaybackProgress, PlaybackSessionCreate, SubtitleOut
from framehall.playback.tokens import IDLE_TIMEOUT, new_stream_token
from framehall.profiles.restrictions import ContentRestriction

STREAM_PREFIX = "/api/v1/stream"
# Track titles come from the file's tags (untrusted, up to 1000 characters):
# shown without control, format (bidi), separator, private-use or surrogate
# characters, on one line, like the Media Engine's HLS rendition names.
TRACK_NAME_MAX_LENGTH = 128
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cs"})
SEGMENT_SECONDS = 6
# Limits (Media Engine's numbers; server settings later, B7). Direct Play
# counts only against the account limit.
MAX_SESSIONS_PER_ACCOUNT = 5
MAX_TRANSCODES = 2
MAX_COPY_SESSIONS = 10
CAPACITY_RETRY_AFTER = 30
KEYFRAMES_RETRY_AFTER = 5
# Absolute lifetime: the duration plus this, at most MAX_LIFETIME (ST-4).
LIFETIME_MARGIN = timedelta(hours=4)
MAX_LIFETIME = timedelta(hours=24)
# pg_advisory_xact_lock keys: per account ("FHPA", with the account's hash)
# and for the server's transcode and copy slots ("FHPS").
ACCOUNT_LOCK = 0x46485041
SERVER_LOCK = 0x46485053

_MODE_ORDER = {
    PlaybackMode.DIRECT_PLAY: 0,
    PlaybackMode.REMUX: 1,
    PlaybackMode.DIRECT_STREAM: 2,
    PlaybackMode.TRANSCODE: 3,
}
_COPY_MODES = (PlaybackMode.REMUX, PlaybackMode.DIRECT_STREAM)
_EXTENSION = re.compile(r"[a-z0-9]{1,8}")
_CONTAINER_EXTENSIONS = {"matroska": "mkv", "mpegts": "ts", "quicktime": "mov"}

# Queues the first FFmpeg run of an HLS session and returns its job id. The
# Media Engine registers it; the caller commits.
type RunStarter = Callable[[AsyncSession, PlaybackSession], Awaitable[uuid.UUID | None]]
_run_starter: RunStarter | None = None


def set_run_starter(starter: RunStarter | None) -> None:
    global _run_starter
    _run_starter = starter


class PlaybackSessionNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "playback_session_not_found", "There is no such playback session.")


class PlaybackSessionEndedError(AppError):
    def __init__(self, reason: EndedReason) -> None:
        super().__init__(
            410,
            "playback_session_ended",
            "This playback session has ended. Start a new one to keep playing.",
            extensions={"reason": reason.value},
        )


class VersionNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "version_not_found", "The item has no version with this id.")


class MediaNotReadyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409, "media_not_ready", "No file of this item has been analysed yet. Try again later."
        )


class PlaybackImpossibleError(AppError):
    def __init__(self, error: PlaybackNotPossibleError) -> None:
        super().__init__(
            422,
            "playback_not_possible",
            "This player cannot play the item, and no conversion is possible.",
            extensions={"reasons": [reason.model_dump(mode="json") for reason in error.reasons]},
        )


class PlaybackTrackNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422, "playback_stream_not_found", "The chosen audio or subtitle track does not exist."
        )


class PlaybackSessionLimitError(AppError):
    def __init__(self) -> None:
        super().__init__(
            429,
            "playback_session_limit",
            f"This account already plays on {MAX_SESSIONS_PER_ACCOUNT} devices. Stop one first.",
        )


class TranscodeCapacityError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "transcode_capacity",
            "The server is converting as many streams as it can. Try again shortly.",
            headers={"Retry-After": str(CAPACITY_RETRY_AFTER)},
        )


class PlaybackPreparingError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "playback_preparing",
            "The server is preparing this file for streaming. Try again in a few seconds.",
            headers={"Retry-After": str(KEYFRAMES_RETRY_AFTER)},
        )


class KeyframesUnavailableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "keyframes_unavailable",
            "This file cannot be streamed without converting it: its keyframes could not be "
            "read. Replacing the file or scanning the library again tries once more.",
        )


@dataclass(frozen=True, slots=True)
class StartedSession:
    session: PlaybackSession
    url: str
    subtitles: list[SubtitleOut]
    decision: PlaybackDecision
    duration_seconds: float | None


@dataclass(frozen=True, slots=True)
class _Candidate:
    version: MediaVersion
    analysis: MediaAnalysis
    decision: PlaybackDecision


def _now() -> datetime:
    return datetime.now(UTC)


def _live(now: datetime) -> list[ColumnElement[bool]]:
    return [
        PlaybackSession.state != PlaybackState.ENDED,
        PlaybackSession.expires_at > now,
        PlaybackSession.last_request_at > now - IDLE_TIMEOUT,
    ]


def _rank(candidate: _Candidate) -> tuple[int, int, int]:
    return (
        _MODE_ORDER[candidate.decision.mode],
        -(candidate.version.height or 0),
        -(candidate.version.bitrate or 0),
    )


def _decide(
    versions: list[MediaVersion],
    capabilities: ClientCapabilities,
    request: PlaybackRequest,
) -> _Candidate:
    """The version that plays with the least work, and how."""
    candidates: list[_Candidate] = []
    first_error: PlaybackNotPossibleError | PlaybackStreamNotFoundError | None = None
    for version in versions:
        analysis = MediaAnalysis.model_validate(version.analysis)
        try:
            decision = decide_playback(analysis, capabilities, request)
        except (PlaybackNotPossibleError, PlaybackStreamNotFoundError) as exc:
            first_error = first_error or exc
            continue
        candidates.append(_Candidate(version, analysis, decision))
    if candidates:
        return min(candidates, key=_rank)
    if isinstance(first_error, PlaybackNotPossibleError):
        raise PlaybackImpossibleError(first_error)
    raise PlaybackTrackNotFoundError


async def _versions(
    db: AsyncSession, item: MediaItem, version_id: uuid.UUID | None
) -> list[MediaVersion]:
    if version_id is not None:
        version = await db.get(MediaVersion, version_id)
        if version is None or version.item_id != item.id:
            raise VersionNotFoundError
        versions = [version]
    else:
        versions = list(
            await db.scalars(
                select(MediaVersion)
                .where(MediaVersion.item_id == item.id)
                .order_by(MediaVersion.part.nulls_first(), MediaVersion.id)
            )
        )
    analysed = [version for version in versions if version.analysis_state == AnalysisState.ANALYZED]
    if not analysed:
        raise MediaNotReadyError
    return analysed


async def _plan(
    db: AsyncSession,
    candidate: _Candidate,
    duration: float | None,
    capabilities: ClientCapabilities,
    request: PlaybackRequest,
) -> tuple[_Candidate, SegmentPlan | None]:
    """The frozen segment plan of an HLS session (``None`` for a file), and the
    candidate it plays: copied video whose keyframes are too dense is planned
    as a transcode of the same version instead (Security RN-1)."""
    decision = candidate.decision
    if decision.delivery != Delivery.HLS:
        return candidate, None
    if duration is None or duration <= 0:
        raise PlaybackImpossibleError(PlaybackNotPossibleError("unknown duration", reasons=()))
    if decision.video is None or decision.video.action != StreamAction.COPY:
        return candidate, fixed_segment_plan(duration, SEGMENT_SECONDS)
    keyframes = await stored_keyframes(db, candidate.version)
    if keyframes is None:
        # Copied video is cut at keyframes; never fall back to a silent transcode.
        if await keyframes_failed(db, candidate.version):
            raise KeyframesUnavailableError
        await schedule_keyframes(db, candidate.version)
        await db.commit()
        raise PlaybackPreparingError
    start = candidate.analysis.start_time_seconds or 0.0
    plan = keyframe_segment_plan(keyframes, end=start + duration, segment_seconds=SEGMENT_SECONDS)
    if densest_segment(plan, keyframes.times) <= MAX_PIECES_PER_SEGMENT:
        return candidate, plan
    # A copied segment is served as one open file per keyframe piece; past the
    # cap the stream refuses the segment, so convert the video instead.
    try:
        transcoded = decide_playback(candidate.analysis, capabilities, request, copy_video=False)
    except PlaybackNotPossibleError as exc:  # transcoding turned off
        raise PlaybackImpossibleError(exc) from exc
    except PlaybackStreamNotFoundError as exc:  # same request as before: not expected
        raise PlaybackTrackNotFoundError from exc
    return replace(candidate, decision=transcoded), fixed_segment_plan(duration, SEGMENT_SECONDS)


def _extension(version: MediaVersion, analysis: MediaAnalysis) -> str:
    suffix = PurePosixPath(version.file_name).suffix.lstrip(".").lower()
    if _EXTENSION.fullmatch(suffix):
        return suffix
    container = _CONTAINER_EXTENSIONS.get(analysis.container, analysis.container)
    return container if _EXTENSION.fullmatch(container) else "bin"


def track_name(value: str | None) -> str | None:
    """A track title from the file as clients may show it, or None."""
    if value is None:
        return None
    kept = "".join(
        char
        for char in value
        if char.isspace() or unicodedata.category(char) not in _HIDDEN_CATEGORIES
    )
    name = " ".join(kept.split())[:TRACK_NAME_MAX_LENGTH].rstrip()
    return name or None


def _subtitles(base: str, analysis: MediaAnalysis) -> list[SubtitleOut]:
    """Text subtitles of the file, as WebVTT (in HLS they are renditions too)."""
    return [
        SubtitleOut(
            index=stream.index,
            language=stream.language,
            name=track_name(stream.title),
            forced=stream.disposition.forced,
            format="webvtt",
            url=f"{base}/subtitles/{stream.index}.vtt",
        )
        for stream in analysis.subtitle_streams
        if stream.text_based
    ]


async def _check_limits(
    db: AsyncSession, principal: Principal, mode: PlaybackMode, replaces: uuid.UUID | None
) -> None:
    """Account and server limits; the locks hold until the caller commits."""
    account_id = principal.user_id
    await db.execute(
        select(func.pg_advisory_xact_lock(ACCOUNT_LOCK, func.hashtext(str(account_id))))
    )
    if replaces is not None:
        await end_sessions(
            db,
            (PlaybackSession.id == replaces) & (PlaybackSession.account_id == account_id),
            EndedReason.REPLACED,
        )
    now = _now()
    running = await db.scalar(
        select(func.count())
        .select_from(PlaybackSession)
        .where(PlaybackSession.account_id == account_id, *_live(now))
    )
    if (running or 0) >= MAX_SESSIONS_PER_ACCOUNT:
        raise PlaybackSessionLimitError
    if mode == PlaybackMode.DIRECT_PLAY:
        return
    await db.execute(select(func.pg_advisory_xact_lock(SERVER_LOCK)))
    modes = [PlaybackMode.TRANSCODE] if mode == PlaybackMode.TRANSCODE else list(_COPY_MODES)
    busy = await db.scalar(
        select(func.count())
        .select_from(PlaybackSession)
        .where(PlaybackSession.mode.in_(modes), *_live(now))
    )
    limit = MAX_TRANSCODES if mode == PlaybackMode.TRANSCODE else MAX_COPY_SESSIONS
    if (busy or 0) >= limit:
        raise TranscodeCapacityError


async def start_session(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    body: PlaybackSessionCreate,
) -> StartedSession:
    """Decide, check the limits and store a new session. The caller commits."""
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, body.item_id)
    if item.kind not in PLAYABLE_KINDS:
        raise NotPlayableError
    versions = await _versions(db, item, body.version_id)
    request = body.request or PlaybackRequest()
    capabilities = body.capabilities or BASELINE_CAPABILITIES
    candidate = _decide(versions, capabilities, request)
    duration = candidate.analysis.duration_seconds or candidate.version.duration_seconds
    candidate, plan = await _plan(db, candidate, duration, capabilities, request)
    version, analysis, decision = candidate.version, candidate.analysis, candidate.decision
    await _check_limits(db, principal, decision.mode, body.replaces)

    token, token_hash = new_stream_token()
    now = _now()
    lifetime = min((timedelta(seconds=duration or 0)) + LIFETIME_MARGIN, MAX_LIFETIME)
    hls = decision.delivery == Delivery.HLS
    session_id = uuid7()
    session = PlaybackSession(
        id=session_id,
        account_id=principal.user_id,
        profile_id=profile_id,
        auth_session_id=principal.session.id,
        item_id=item.id,
        version_id=version.id,
        file_fingerprint=version.fingerprint,
        token_hash=token_hash,
        mode=decision.mode,
        delivery=decision.delivery,
        start_seconds=min(body.start_seconds, duration or body.start_seconds),
        request=request.model_dump(mode="json"),
        decision=decision.model_dump(mode="json"),
        plan=plan.model_dump(mode="json") if plan is not None else None,
        output_dir=str(session_id) if hls else None,
        state=PlaybackState.STARTING if hls else PlaybackState.ACTIVE,
        last_request_at=now,
        expires_at=now + lifetime,
    )
    db.add(session)
    await db.flush()
    if hls and _run_starter is not None:
        session.transcode_job_id = await _run_starter(db, session)

    base = f"{STREAM_PREFIX}/{session_id}/{token}"
    url = f"{base}/master.m3u8" if hls else f"{base}/file.{_extension(version, analysis)}"
    return StartedSession(session, url, _subtitles(base, analysis), decision, duration)


async def _own_session(
    db: AsyncSession, principal: Principal, session_id: uuid.UUID
) -> PlaybackSession:
    session = await db.get(PlaybackSession, session_id, with_for_update=True)
    if session is None or session.account_id != principal.user_id:
        raise PlaybackSessionNotFoundError
    return session


async def report_progress(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    session_id: uuid.UUID,
    body: PlaybackProgress,
) -> None:
    """Keep the session alive and save the position as watch progress. Commits."""
    session = await _own_session(db, principal, session_id)
    if session.auth_session_id != principal.session.id:
        raise PlaybackSessionNotFoundError
    now = _now()
    if session.state != PlaybackState.ENDED:
        reason = None
        if session.expires_at <= now:
            reason = EndedReason.EXPIRED
        elif session.last_request_at <= now - IDLE_TIMEOUT:
            reason = EndedReason.IDLE
        elif principal.session.profile_id != session.profile_id:
            reason = EndedReason.PROFILE_CHANGED
        if reason is not None:
            await end_sessions(db, PlaybackSession.id == session.id, reason, notify=False)
            await db.commit()
            raise PlaybackSessionEndedError(reason)
    if session.state == PlaybackState.ENDED:
        raise PlaybackSessionEndedError(session.ended_reason or EndedReason.STOPPED)
    session.position_seconds = body.position_seconds
    session.player_state = body.state
    session.last_request_at = now
    try:
        await set_progress(
            db,
            principal,
            restriction,
            session.item_id,
            ProgressUpdate(position_seconds=body.position_seconds, played_at=now),
        )
    except ItemNotFoundError:
        # No longer visible to this profile (its rating changed): the session ends.
        await end_sessions(db, PlaybackSession.id == session_id, EndedReason.PROFILE_CHANGED)
        await db.commit()
        raise PlaybackSessionEndedError(EndedReason.PROFILE_CHANGED) from None


async def stop_session(db: AsyncSession, principal: Principal, session_id: uuid.UUID) -> None:
    """End a session of the caller's account (from any of its devices). Commits."""
    session = await _own_session(db, principal, session_id)
    if session.state != PlaybackState.ENDED:
        await end_sessions(
            db,
            PlaybackSession.id == session.id,
            EndedReason.STOPPED,
            notify=session.auth_session_id != principal.session.id,
        )
    await db.commit()
