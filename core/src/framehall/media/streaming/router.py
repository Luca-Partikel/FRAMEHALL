"""``/api/v1/stream/{session_id}/{token}/...``: the media URLs of playback sessions (Core).

Players (AVPlayer, AirPlay receivers, hls.js, the browser's media element)
fetch these without FRAMEHALL's headers: the stream token in the path is
the only credential (Security ST-1 to ST-8). Paths:

- ``file.<ext>``: Direct Play, the version's file with ``Range``.
- ``master.m3u8``: HLS, one variant; its codecs come from the stream's init
  segment, so the answer waits until the first run published one.
- ``video.m3u8``: HLS, the full-length playlist of the session's frozen plan.
- ``init.mp4``: HLS, the stream's init segment.
- ``segment_NNNNN.m4s``: HLS, one segment of the plan, its pieces joined.
- ``audio/<index>.m3u8``, ``audio/<index>/init.mp4``,
  ``audio/<index>/segment_NNNNN.m4s``: HLS with audio renditions, one audio
  stream of the file. The run writes every track into the same pieces; each
  answer then holds one track only (video for ``init.mp4`` and the
  segments above), cut out with :mod:`framehall.media.demux`.

The token is checked before anything else, and every refusal (unknown or
ended session, wrong token, wrong kind of session, a number outside the
plan, a version no longer analysed, a changed file) is the same ``404``
(M7-5, M7-6). Only ``GET`` and ``HEAD`` are served. Core never writes the
transcode cache: a segment that no run has written yet asks the transcode
worker for a run (:func:`~framehall.media.streaming.jobs.request_run`) and
waits for its pieces, at most :data:`MAX_WAIT_SECONDS`.

Each session may have :data:`REQUESTS_PER_SESSION` requests open at once
(answers being sent and requests waiting for pieces alike). A request past
that ends the session's request that moved least recently (its answer sent
nothing for longest, or it waited longest) and takes its place: players
leave older range requests open and stalled behind HTTP/2 flow control, and
the newest request is the read the player needs now. An ended answer stops
short of its ``Content-Length``; an ended waiting request gets ``503`` with
``Retry-After``. While as many ended requests are still letting go of their
files, a new request gets that ``503`` itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import anyio.to_thread
import structlog
from fastapi import APIRouter, Request, Response
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.api.errors import AppError
from framehall.auth.dependencies import client_ip
from framehall.auth.rate_limit import RateLimiter
from framehall.auth.service import RequestOrigin
from framehall.config import Settings
from framehall.jobs.models import Job, JobState
from framehall.jobs.service import wake_workers
from framehall.library.models import AnalysisState, LibraryRoot, MediaVersion
from framehall.library.pins import pinned_roots
from framehall.media.capabilities import PlaybackRequest
from framehall.media.commands import hls_segment_name
from framehall.media.decision import Delivery, PlaybackDecision, SubtitleDelivery
from framehall.media.demux import Part, init_tracks, track_init, track_parts
from framehall.media.errors import MediaError, MediaProbeError
from framehall.media.files import MediaRoot, OpenMediaFile, open_media_file
from framehall.media.fmp4 import codec_strings
from framehall.media.languages import language_tag
from framehall.media.layout import MAX_PIECES_PER_SEGMENT, PieceKind, StreamLayout
from framehall.media.models import MediaAnalysis
from framehall.media.playlists import (
    HlsAudioRendition,
    HlsSubtitleRendition,
    HlsVariant,
    master_playlist,
    media_playlist,
    subtitle_playlist,
)
from framehall.media.serving import (
    AnswerWatch,
    CacheMode,
    JoinedFilesResponse,
    MediaFileResponse,
    media_content_type,
    media_read_limiter,
    plan_file_reply,
    stream_headers,
)
from framehall.media.streaming.jobs import (
    RunStoppingError,
    SubtitlesBusyError,
    SubtitlesFailedError,
    request_run,
    request_subtitles,
)
from framehall.media.streaming.streams import (
    SessionStream,
    session_stream,
    stream_layout,
    transcode_root,
)
from framehall.media.streaming.subtitles import (
    SubtitleState,
    open_subtitle,
    subtitle_key,
    subtitles_converted,
    text_subtitle_indexes,
)
from framehall.playback.ending import end_sessions
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from framehall.playback.tokens import resolve_stream_request

__all__ = ["MAX_WAIT_SECONDS", "REQUESTS_PER_SESSION", "router"]

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/stream", include_in_schema=False)

# Longest a request waits for a piece or the init segment (Security RC-2).
MAX_WAIT_SECONDS = 30.0
# Requests of one session open at once: answers being sent and waiting ones.
REQUESTS_PER_SESSION = 6
# last_request_at is written at most this often (the idle limit is 30 minutes).
TOUCH_SECONDS = 30
# A run this far ahead of the missing piece will reach it soon: wait for it
# instead of starting another one. Copying runs much faster than playback.
REACH_SECONDS = {PieceKind.GOP: 120.0, PieceKind.SEGMENT: 18.0}
# How often a waiting request looks at the session's run, and how often it
# may ask for a new one.
_CHECK_SECONDS = 1.0
_POLL_SECONDS = 0.1
_RUNS_PER_REQUEST = 2
_BUSY_RETRY_AFTER = 1
_NOT_READY_RETRY_AFTER = 2
_DEFAULT_BANDWIDTH = 8_000_000
# Rewritten boxes of one answer with one track of the pieces (audio renditions).
_MAX_SEGMENT_HEADER_BYTES = 8 * 1024 * 1024
_SEGMENT = re.compile(r"[0-9]{1,9}")
_SUBTITLE = re.compile(r"([0-9]{1,9})\.(vtt|m3u8)")
_SUBTITLE_POLL_SECONDS = 0.25
_PLAYLIST_TYPE = media_content_type("index.m3u8")
_SEGMENT_TYPE = media_content_type("segment.m4s")
_INIT_TYPE = media_content_type("init.mp4")
_VTT_TYPE = media_content_type("subtitles.vtt")
_ERROR_HEADERS = {
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
}
_NIL = uuid.UUID(int=0)


class StreamNotFoundError(AppError):
    """Every refusal of a stream URL: nothing tells which part was wrong."""

    def __init__(self) -> None:
        super().__init__(404, "stream_not_found", "Not found.", headers=_ERROR_HEADERS)


class StreamBusyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "stream_busy",
            "This playback session has too many requests open. Try again shortly.",
            headers={**_ERROR_HEADERS, "Retry-After": str(_BUSY_RETRY_AFTER)},
        )


class StreamNotReadyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "stream_not_ready",
            "This part of the stream is not ready yet. Try again shortly.",
            headers={**_ERROR_HEADERS, "Retry-After": str(_NOT_READY_RETRY_AFTER)},
        )


class _Slot:
    """One open request of a session: the watch of its answer, and its release."""

    def __init__(self, slots: _Slots, session_id: uuid.UUID) -> None:
        self.session_id = session_id
        self.watch = AnswerWatch()
        self._slots = slots
        self._released = False

    @property
    def ended(self) -> bool:
        return self.watch.ended

    def check(self) -> None:
        """Raise :class:`StreamBusyError` once a newer request of the session ended this one."""
        if self.watch.ended:
            raise StreamBusyError

    def release(self) -> None:
        """Give the slot back (idempotent)."""
        if not self._released:
            self._released = True
            self._slots.give_back(self)


class _Slots:
    """Requests open per session in this process (Security RC-2, M7 open-file cap).

    A session holds at most ``limit`` slots. A request past that ends the
    slot that moved least recently and takes its place; the ended slot still
    counts until its request lets go of its files, and while ``limit`` ended
    slots of the session are still letting go, :meth:`take` raises
    :class:`StreamBusyError`. A session never has more than twice ``limit``
    requests open.
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._held: dict[uuid.UUID, list[_Slot]] = {}
        self._ending: dict[uuid.UUID, set[_Slot]] = {}

    def take(self, session_id: uuid.UUID) -> _Slot:
        """A slot for a new request of the session (see the class)."""
        held = self._held.setdefault(session_id, [])
        if len(held) >= self.limit:
            ending = self._ending.setdefault(session_id, set())
            if len(ending) >= self.limit:
                log.warning("stream_session_busy", session_id=str(session_id))
                raise StreamBusyError
            idle = min(held, key=lambda slot: slot.watch.moved_at)
            held.remove(idle)
            ending.add(idle)
            idle.watch.end()
            log.info(
                "stream_request_ended",
                session_id=str(session_id),
                idle_seconds=round(time.monotonic() - idle.watch.moved_at, 1),
            )
        slot = _Slot(self, session_id)
        held.append(slot)
        return slot

    def give_back(self, slot: _Slot) -> None:
        held = self._held.get(slot.session_id, [])
        ending = self._ending.get(slot.session_id, set())
        if slot in held:
            held.remove(slot)
        ending.discard(slot)
        if not held:
            self._held.pop(slot.session_id, None)
        if not ending:
            self._ending.pop(slot.session_id, None)

    def open(self, session_id: uuid.UUID) -> int:
        """Requests of the session holding a slot, ended ones included."""
        return len(self._held.get(session_id, ())) + len(self._ending.get(session_id, ()))


SLOTS = _Slots(REQUESTS_PER_SESSION)


@dataclass(frozen=True, slots=True)
class _Stream:
    """A resolved stream request: the live session and what it plays."""

    session: PlaybackSession
    version: MediaVersion
    stream: SessionStream | None
    root: Path
    roots: list[MediaRoot]


def _sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    return sessionmaker


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def _resolve(
    request: Request, session_id: str, token: str, delivery: Delivery | None
) -> _Stream:
    """The live session the token opens, for ``delivery`` (``None``: either); ``404`` for
    every refusal."""
    limiter: RateLimiter = request.app.state.rate_limiter
    subject = RequestOrigin(ip_address=client_ip(request)).rate_limit_subject
    try:
        wanted = uuid.UUID(session_id)
    except ValueError:
        wanted = _NIL  # still counted as a miss
    async with _sessionmaker(request)() as db:
        session = await resolve_stream_request(db, limiter, subject, wanted, token)
        if session is None or (delivery is not None and session.delivery != delivery):
            raise StreamNotFoundError
        version = await db.get(MediaVersion, session.version_id)
        if version is None or version.analysis_state != AnalysisState.ANALYZED:
            raise StreamNotFoundError
        if version.fingerprint != session.file_fingerprint:
            await end_sessions(db, PlaybackSession.id == session.id, EndedReason.FILE_CHANGED)
            await db.commit()
            raise StreamNotFoundError
        stream = None
        roots: list[MediaRoot] = []
        if session.delivery == Delivery.HLS:
            stream = await session_stream(db, session, version)
            if stream is None:
                raise StreamNotFoundError
        elif delivery == Delivery.FILE:
            roots = await pinned_roots(db, _settings(request))
        root = await db.get_one(LibraryRoot, version.root_id)
        await _touch(db, session)
    return _Stream(
        session=session, version=version, stream=stream, root=Path(root.path), roots=roots
    )


async def _touch(db: AsyncSession, session: PlaybackSession) -> None:
    """Keep the session alive; written at most every :data:`TOUCH_SECONDS`."""
    now = datetime.now(UTC)
    if now - session.last_request_at < timedelta(seconds=TOUCH_SECONDS):
        return
    await db.execute(
        update(PlaybackSession)
        .where(PlaybackSession.id == session.id, PlaybackSession.state != PlaybackState.ENDED)
        .values(last_request_at=now)
    )
    await db.commit()


def _layout(request: Request, resolved: _Stream) -> tuple[SessionStream, StreamLayout]:
    stream = resolved.stream
    if stream is None:  # pragma: no cover - HLS sessions always have one
        raise StreamNotFoundError
    try:
        layout = stream_layout(_settings(request), resolved.session.output_dir, stream.kind)
    except MediaError:
        raise StreamNotFoundError from None
    return stream, layout


def _text_response(request: Request, text: str) -> Response:
    body = text.encode("utf-8")
    headers = stream_headers(_PLAYLIST_TYPE, cache=CacheMode.NO_STORE)
    headers["content-length"] = str(len(body))
    return Response(b"" if request.method == "HEAD" else body, headers=headers)


def _file_response(
    request: Request, file: OpenMediaFile, content_type: str, slot: _Slot
) -> MediaFileResponse:
    if slot.ended:
        file.close()
        raise StreamBusyError
    reply = plan_file_reply(
        method=request.method,
        size=file.size,
        etag=file.etag,
        last_modified=file.last_modified,
        content_type=content_type,
        range_header=request.headers.get("range"),
        if_range=request.headers.get("if-range"),
        if_none_match=request.headers.get("if-none-match"),
    )
    return MediaFileResponse(file, reply, on_close=slot.release, watch=slot.watch)


# Direct Play


@router.api_route("/{session_id}/{token}/file.{extension}", methods=["GET", "HEAD"])
async def stream_file(request: Request, session_id: str, token: str, extension: str) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.FILE)
    slot = SLOTS.take(resolved.session.id)
    try:
        path = resolved.root / resolved.version.relative_path
        try:
            file = await anyio.to_thread.run_sync(
                open_media_file, path, resolved.roots, limiter=media_read_limiter()
            )
        except MediaError:
            raise StreamNotFoundError from None
        if file.fingerprint != resolved.session.file_fingerprint:
            file.close()
            async with _sessionmaker(request)() as db:
                await end_sessions(
                    db, PlaybackSession.id == resolved.session.id, EndedReason.FILE_CHANGED
                )
                await db.commit()
            raise StreamNotFoundError
        content_type = media_content_type(resolved.version.file_name)
        return _file_response(request, file, content_type, slot)
    except BaseException:
        slot.release()
        raise


# HLS


@router.api_route("/{session_id}/{token}/video.m3u8", methods=["GET", "HEAD"])
async def stream_playlist(request: Request, session_id: str, token: str) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.HLS)
    stream, _ = _layout(request, resolved)
    return _text_response(request, media_playlist(stream.plan))


@router.api_route("/{session_id}/{token}/master.m3u8", methods=["GET", "HEAD"])
async def stream_master(request: Request, session_id: str, token: str) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.HLS)
    stream, layout = _layout(request, resolved)
    slot = SLOTS.take(resolved.session.id)
    try:
        data = await _read_init(_Waiter(request, resolved, stream, layout, slot))
    finally:
        slot.release()
    try:
        codecs = codec_strings(data)
    except MediaError:
        raise StreamNotReadyError from None
    analysis = MediaAnalysis.model_validate(resolved.version.analysis)
    audio: list[HlsAudioRendition] = []
    if stream.audio_streams:
        _track(data, stream, 0)  # the tracks the renditions are cut from
        audio = _audio_renditions(analysis, stream)
    video = stream.decision.video
    variant = HlsVariant(
        uri="video.m3u8",
        bandwidth=stream.decision.estimated_bitrate
        or resolved.version.bitrate
        or _DEFAULT_BANDWIDTH,
        # The video's codec and every audio codec of the group, once each.
        codecs=tuple(dict.fromkeys(codecs.codecs)),
        supplemental_codecs=codecs.supplemental,
        resolution=(video.width, video.height) if video and video.width and video.height else None,
        frame_rate=video.frame_rate if video else None,
        video_range=video.dynamic_range if video else None,
    )
    subtitles: list[HlsSubtitleRendition] = []
    if PlaybackRequest.model_validate(resolved.session.request or {}).subtitle_renditions:
        subtitles = _subtitle_renditions(analysis, stream.decision)
    return _text_response(request, master_playlist([variant], subtitles, audio))


def _audio_renditions(analysis: MediaAnalysis, stream: SessionStream) -> list[HlsAudioRendition]:
    """The session's audio streams as renditions; the one the player chose is the default."""
    decision = stream.decision
    plans = {
        plan.stream_index: plan for plan in (decision.audio, *decision.audio_renditions) if plan
    }
    sources = {source.index: source for source in analysis.audio_streams}
    renditions = []
    for position, index in enumerate(stream.audio_streams):
        source = sources.get(index)
        plan = plans[index]
        title = source.title if source else None
        language = source.language if source else None
        disposition = source.disposition if source else None
        renditions.append(
            HlsAudioRendition(
                uri=f"audio/{index}.m3u8",
                name=title or language_tag(language) or "",
                language=language,
                default=position == 0,
                channels=plan.channels or (source.channels if source else None),
                # Commentary is offered, never picked for the viewer.
                autoselect=not (disposition and disposition.commentary),
                describes_video=bool(disposition and disposition.visual_impaired),
            )
        )
    return renditions


def _subtitle_renditions(
    analysis: MediaAnalysis, decision: PlaybackDecision
) -> list[HlsSubtitleRendition]:
    """The file's text subtitles as WebVTT renditions; the one the player chose is the default."""
    chosen = decision.subtitle
    default = (
        chosen.stream_index
        if chosen is not None and chosen.delivery is SubtitleDelivery.EXTERNAL
        else None
    )
    renditions = []
    for subtitle in analysis.subtitle_streams:
        if not subtitle.text_based:
            continue
        forced = subtitle.disposition.forced
        name = subtitle.title or language_tag(subtitle.language) or "Subtitles"
        if forced and subtitle.title is None:
            name = f"{name} (forced)"
        renditions.append(
            HlsSubtitleRendition(
                uri=f"subtitles/{subtitle.index}.m3u8",
                name=name,
                language=subtitle.language,
                default=subtitle.index == default,
                forced=forced,
            )
        )
    return renditions


@router.api_route("/{session_id}/{token}/init.mp4", methods=["GET", "HEAD"])
async def stream_init(request: Request, session_id: str, token: str) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.HLS)
    stream, layout = _layout(request, resolved)
    if stream.audio_streams:
        return await _track_init(request, resolved, stream, layout, 0)
    slot = SLOTS.take(resolved.session.id)
    try:
        init = await _Waiter(request, resolved, stream, layout, slot).init()
        return _file_response(request, init, _INIT_TYPE, slot)
    except BaseException:
        slot.release()
        raise


@router.api_route("/{session_id}/{token}/segment_{number}.m4s", methods=["GET", "HEAD"])
async def stream_segment(request: Request, session_id: str, token: str, number: str) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.HLS)
    stream, layout = _layout(request, resolved)
    position = 0 if stream.audio_streams else None
    return await _segment(request, resolved, stream, layout, number, position)


@router.api_route("/{session_id}/{token}/audio/{index}.m3u8", methods=["GET", "HEAD"])
async def stream_audio_playlist(
    request: Request, session_id: str, token: str, index: str
) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.HLS)
    stream, _ = _layout(request, resolved)
    _audio_position(stream, index)
    folder = str(int(index))
    playlist = media_playlist(
        stream.plan,
        init_uri=f"{folder}/init.mp4",
        segment_uri=lambda number: f"{folder}/{hls_segment_name(number)}",
    )
    return _text_response(request, playlist)


@router.api_route("/{session_id}/{token}/audio/{index}/init.mp4", methods=["GET", "HEAD"])
async def stream_audio_init(request: Request, session_id: str, token: str, index: str) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.HLS)
    stream, layout = _layout(request, resolved)
    position = _audio_position(stream, index)
    return await _track_init(request, resolved, stream, layout, position)


@router.api_route(
    "/{session_id}/{token}/audio/{index}/segment_{number}.m4s", methods=["GET", "HEAD"]
)
async def stream_audio_segment(
    request: Request, session_id: str, token: str, index: str, number: str
) -> Response:
    resolved = await _resolve(request, session_id, token, Delivery.HLS)
    stream, layout = _layout(request, resolved)
    position = _audio_position(stream, index)
    return await _segment(request, resolved, stream, layout, number, position)


def _audio_position(stream: SessionStream, index: str) -> int:
    """Track position (1 for the first audio stream) of audio stream ``index`` of the session."""
    if not _SEGMENT.fullmatch(index) or int(index) not in stream.audio_streams:
        raise StreamNotFoundError
    return 1 + stream.audio_streams.index(int(index))


async def _read_init(waiter: _Waiter) -> bytes:
    init = await waiter.init()
    try:
        return await anyio.to_thread.run_sync(
            os.pread, init.fd, init.size, 0, limiter=media_read_limiter()
        )
    finally:
        init.close()


def _track(init: bytes, stream: SessionStream, position: int) -> int:
    """Track ID of the stream's track ``position``: 0 the video, then the audio streams."""
    try:
        tracks = init_tracks(init)
    except MediaError:
        log.warning("stream_init_unreadable")
        raise StreamNotFoundError from None
    expected = (b"vide",) + (b"soun",) * len(stream.audio_streams)
    if tuple(kind for _, kind in tracks) != expected:
        log.warning("stream_tracks_unexpected", tracks=len(tracks), expected=len(expected))
        raise StreamNotFoundError
    return tracks[position][0]


async def _track_init(
    request: Request, resolved: _Stream, stream: SessionStream, layout: StreamLayout, position: int
) -> Response:
    slot = SLOTS.take(resolved.session.id)
    try:
        init = await _read_init(_Waiter(request, resolved, stream, layout, slot))
    finally:
        slot.release()
    try:
        body = track_init(init, _track(init, stream, position))
    except MediaError:
        log.warning("stream_init_unreadable")
        raise StreamNotFoundError from None
    headers = stream_headers(_INIT_TYPE)
    headers["content-length"] = str(len(body))
    return Response(b"" if request.method == "HEAD" else body, headers=headers)


def _cut(files: list[OpenMediaFile], track: int) -> list[tuple[Part, ...]]:
    """Track ``track`` of every piece (worker thread: it reads the pieces' boxes).

    The rewritten boxes of one answer stay below :data:`_MAX_SEGMENT_HEADER_BYTES`.
    """

    def reader(file: OpenMediaFile) -> Callable[[int, int], bytes]:
        return lambda offset, length: os.pread(file.fd, length, offset)

    cut: list[tuple[Part, ...]] = []
    held = 0
    for file in files:
        parts = track_parts(reader(file), file.size, track)
        held += sum(len(part.data) for part in parts if part.data is not None)
        if held > _MAX_SEGMENT_HEADER_BYTES:
            msg = "a segment has too many fragment boxes"
            raise MediaProbeError(msg)
        cut.append(parts)
    return cut


async def _segment(
    request: Request,
    resolved: _Stream,
    stream: SessionStream,
    layout: StreamLayout,
    number: str,
    position: int | None,
) -> Response:
    """Segment ``number``: its pieces joined, or track ``position`` of them."""
    if not _SEGMENT.fullmatch(number) or int(number) >= stream.plan.count:
        raise StreamNotFoundError
    pieces = stream.segment_pieces(int(number))
    if len(pieces) > MAX_PIECES_PER_SEGMENT:
        # Planning sends such files to a transcode (``densest_segment``); this
        # keeps the open files of one answer bounded if one gets through.
        log.warning(
            "stream_segment_too_dense",
            session_id=str(resolved.session.id),
            segment=int(number),
            pieces=len(pieces),
        )
        raise StreamNotFoundError
    slot = SLOTS.take(resolved.session.id)
    try:
        waiter = _Waiter(request, resolved, stream, layout, slot)
        track = None
        if position is not None:
            track = _track(await _read_init(waiter), stream, position)
        files = await waiter.pieces(pieces)
        parts = None
        if track is not None:
            try:
                parts = await anyio.to_thread.run_sync(
                    _cut, files, track, limiter=media_read_limiter()
                )
            except BaseException as exc:
                for file in files:
                    file.close()
                if isinstance(exc, MediaError):
                    log.warning(
                        "stream_piece_unreadable",
                        session_id=str(resolved.session.id),
                        segment=int(number),
                    )
                    raise StreamNotFoundError from None
                raise
        if slot.ended:
            for file in files:
                file.close()
            raise StreamBusyError
        return JoinedFilesResponse(
            files,
            method=request.method,
            content_type=_SEGMENT_TYPE,
            parts=parts,
            on_close=slot.release,
            watch=slot.watch,
        )
    except BaseException:
        slot.release()
        raise


# Subtitles (both kinds of session)


@router.api_route("/{session_id}/{token}/subtitles/{name}", methods=["GET", "HEAD"])
async def stream_subtitles(request: Request, session_id: str, token: str, name: str) -> Response:
    """A text subtitle stream of the file as WebVTT, or (HLS) its one-file playlist."""
    resolved = await _resolve(request, session_id, token, None)
    found = _SUBTITLE.fullmatch(name)
    if found is None:
        raise StreamNotFoundError
    index = int(found[1])
    analysis = MediaAnalysis.model_validate(resolved.version.analysis)
    if index not in text_subtitle_indexes(analysis):
        raise StreamNotFoundError
    if found[2] == "m3u8":
        if resolved.stream is None:  # a file session has no playlists
            raise StreamNotFoundError
        # The player asks for the file next: start converting now.
        version = resolved.version
        converted = await anyio.to_thread.run_sync(
            subtitles_converted,
            transcode_root(_settings(request)),
            version.id,
            subtitle_key(version.fingerprint),
        )
        if not converted:
            # Past a limit or after a failure, the request for the file decides.
            with contextlib.suppress(SubtitlesBusyError, SubtitlesFailedError):
                await _queue_subtitles(request, resolved.session.account_id, version)
        duration = sum(resolved.stream.plan.durations)
        return _text_response(request, subtitle_playlist(duration, f"{index}.vtt"))
    slot = SLOTS.take(resolved.session.id)
    try:
        file = await _subtitle_file(
            request, resolved.session.account_id, resolved.version, index, slot
        )
        return _file_response(request, file, _VTT_TYPE, slot)
    except BaseException:
        slot.release()
        raise


async def _subtitle_file(
    request: Request, account_id: uuid.UUID, version: MediaVersion, index: int, slot: _Slot
) -> OpenMediaFile:
    """Wait at most :data:`MAX_WAIT_SECONDS` for the converted stream, queueing the conversion.

    While the server or the account has as many conversions as allowed, the
    request asks again at every check and answers ``503`` at the deadline. A
    recent failure is ``404`` at once.
    """
    cache = transcode_root(_settings(request))
    key = subtitle_key(version.fingerprint)
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    next_check = 0.0
    job_id: uuid.UUID | None = None
    finished = False
    while True:
        slot.check()
        try:
            found = await anyio.to_thread.run_sync(
                open_subtitle, cache, version.id, key, index, limiter=media_read_limiter()
            )
        except MediaError:
            raise StreamNotFoundError from None
        if isinstance(found, OpenMediaFile):
            return found
        if found is SubtitleState.UNAVAILABLE or finished:
            # Not convertible, or the conversion failed (a later request tries again).
            raise StreamNotFoundError
        now = time.monotonic()
        if now >= deadline:
            raise StreamNotReadyError
        if now >= next_check:
            next_check = now + _CHECK_SECONDS
            if job_id is None:
                try:
                    job_id = await _queue_subtitles(request, account_id, version)
                except SubtitlesFailedError:
                    raise StreamNotFoundError from None
                except SubtitlesBusyError:
                    pass  # other conversions go first: ask again at the next check
            else:
                finished = await _job_finished(request, job_id)
                if finished:
                    continue  # look once more: it may have just been published
        await asyncio.sleep(_SUBTITLE_POLL_SECONDS)


async def _queue_subtitles(
    request: Request, account_id: uuid.UUID, version: MediaVersion
) -> uuid.UUID:
    async with _sessionmaker(request)() as db:
        job_id = await request_subtitles(db, version, account_id=account_id)
        await db.commit()
        redis: Redis = request.app.state.redis
        await wake_workers(db, redis)
    return job_id


async def _job_finished(request: Request, job_id: uuid.UUID) -> bool:
    async with _sessionmaker(request)() as db:
        job = await db.get(Job, job_id)
        return job is None or job.state.is_final


@router.api_route("/{rest:path}", methods=["GET", "HEAD"])
async def stream_unknown(rest: str) -> Response:
    """Any other stream path: the same ``404`` as every refusal."""
    raise StreamNotFoundError


class _Waiter:
    """Waits for files a run writes, and asks for a run when none will write them."""

    def __init__(
        self,
        request: Request,
        resolved: _Stream,
        stream: SessionStream,
        layout: StreamLayout,
        slot: _Slot,
    ) -> None:
        self._request = request
        self._slot = slot
        self._session_id = resolved.session.id
        self._start = resolved.session.start_seconds
        self._stream = stream
        self._layout = layout
        self._watched: uuid.UUID | None = None
        self._requested = 0

    async def init(self) -> OpenMediaFile:
        def attempt() -> OpenMediaFile | None:
            try:
                return self._layout.open_init()
            except MediaError:
                return None

        return await self._wait(attempt, None)

    async def pieces(self, pieces: range) -> list[OpenMediaFile]:
        missing = pieces.start

        def attempt() -> list[OpenMediaFile] | None:
            nonlocal missing
            # Look from the piece missing last time; open only once all exist
            # (a segment of many keyframes is not opened on every poll).
            still = self._layout.first_missing(range(missing, pieces.stop))
            if still is not None:
                missing = still
                return None
            found = self._layout.open_pieces(pieces)
            if isinstance(found, int):  # removed meanwhile
                missing = found
                return None
            return found

        return await self._wait(attempt, lambda: missing)

    async def _wait[T](
        self, attempt: Callable[[], T | None], missing: Callable[[], int] | None
    ) -> T:
        deadline = time.monotonic() + MAX_WAIT_SECONDS
        next_check = 0.0
        while True:
            self._slot.check()
            found = attempt()
            if found is not None:
                return found
            now = time.monotonic()
            if now >= deadline:
                raise StreamNotReadyError
            if now >= next_check:
                next_check = now + _CHECK_SECONDS
                await self._check(missing() if missing is not None else None)
            await asyncio.sleep(_POLL_SECONDS)

    async def _check(self, missing: int | None) -> None:
        """Make sure a run will write ``missing`` (``None``: any run, for the init segment)."""
        async with _sessionmaker(self._request)() as db:
            session = await db.get(PlaybackSession, self._session_id, populate_existing=True)
            if session is None or session.state == PlaybackState.ENDED:
                raise StreamNotFoundError
            job = (
                await db.get(Job, session.transcode_job_id, populate_existing=True)
                if session.transcode_job_id is not None
                else None
            )
            if self._watched is not None and (job is None or job.id != self._watched):
                # Another request replaced the run this one waited for (a seek):
                # wait for the time left instead of starting runs against it.
                return
            if (
                job is not None
                and not job.state.is_final
                and (missing is None or await asyncio.to_thread(self._covers, job, missing))
            ):
                self._watched = job.id
                return
            if self._requested >= _RUNS_PER_REQUEST:
                return
            piece = missing if missing is not None else self._stream.first_piece(self._start)

            def keep(current: Job) -> bool:
                return missing is None or self._covers(current, missing)

            try:
                self._watched = await request_run(db, self._session_id, piece, keep=keep)
            except RunStoppingError:
                # The run replaced by the last seek has not stopped yet: ask again
                # at the next check (not counted), or answer stream_not_ready.
                await db.rollback()
                return
            self._requested += 1
            await db.commit()
            redis: Redis = self._request.app.state.redis
            await wake_workers(db, redis)

    def _covers(self, job: Job, missing: int) -> bool:
        """Whether ``job``'s run starts at or before ``missing`` and will reach it soon."""
        start = job.payload.get("piece")
        if not isinstance(start, int) or missing < start:
            return False
        progress = start
        if job.state == JobState.RUNNING:
            runs = [run for run in self._layout.runs() if run.valid_from == start]
            if runs:
                newest = max(runs, key=lambda run: run.number)
                written = self._layout.last_piece(newest, self._stream.piece_count)
                progress = written if written is not None else start
        reach = self._stream.pieces_within(progress, REACH_SECONDS[self._stream.kind])
        return missing <= reach
