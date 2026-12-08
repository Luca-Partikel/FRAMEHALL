"""Download copies: MP4 files for watching without the server (contract section 5).

A copy is planned from the file's analysis and a quality (:func:`plan_copy`)
and written by FFmpeg in one pass (:func:`~framehall.media.commands.build_copy_command`).
The format was agreed with the Apple apps:

- MP4 with the ``moov`` box at the front (faststart).
- ``high``, ``medium`` and ``low`` (1080, 720 and 480 lines): HEVC tagged
  ``hvc1``. Main 10 keeps HDR10 or HLG; everything else is SDR 8-bit (Dolby
  Vision without an HDR10 or HLG base layer is tone mapped).
- ``compatible``: H.264 High, 8-bit SDR, at most 1080 lines and 30 frames per
  second, for older devices and AirPlay targets.
- Video that already fits the quality is copied instead of encoded again.
- Every audio track becomes AAC-LC in stereo or 5.1 with its language, all in
  one alternate group; the file's default track is the one enabled. AAC-LC
  in stereo or 5.1 is copied.
- Text subtitles become ``mov_text`` (tx3g) with their language, in their own
  alternate group. None is enabled, so players show subtitles only when
  chosen, and forced ones are marked "all samples forced"
  (:func:`mark_subtitle_tracks`). Picture subtitles are left out
  (:attr:`CopyPlan.omitted_subtitles`).

Copies with the same plan of the same state of a file are the same file, so
:func:`copy_key` names them by both.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import uuid
from collections.abc import Iterator, Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from framehall.media.capabilities import (
    AudioCodecSupport,
    ClientCapabilities,
    VideoCodecSupport,
)
from framehall.media.decision import (
    AudioPlan,
    StreamAction,
    VideoPlan,
    _Box,
    _capped_frame_rate,
    _even,
    _ladder_bitrate,
    _quality_height,
    _scaled,
    _transcode_source_range,
    _video_reasons,
    audio_bitrate,
)
from framehall.media.errors import MediaError
from framehall.media.models import AudioStream, HdrFormat, MediaAnalysis, VideoStream

__all__ = [
    "COPY_TARGET",
    "CopyAudio",
    "CopyCheckError",
    "CopyNotPossibleError",
    "CopyPlan",
    "CopyQuality",
    "CopySubtitle",
    "copy_key",
    "estimated_copy_bytes",
    "mark_subtitle_tracks",
    "plan_copy",
]


class CopyQuality(StrEnum):
    """The qualities of transcoded download copies (``original`` is the file itself)."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    COMPATIBLE = "compatible"


_HEIGHTS = {
    CopyQuality.HIGH: 1080,
    CopyQuality.MEDIUM: 720,
    CopyQuality.LOW: 480,
    CopyQuality.COMPATIBLE: 1080,
}
_MAX_FRAME_RATE = {CopyQuality.COMPATIBLE: 30.0}
_DEFAULT_MAX_FRAME_RATE = 60.0
# Copied video may use this much more than the quality's target bitrate.
_COPY_BITRATE_ALLOWANCE = 1.5
_COPY_PIXEL_FORMATS = frozenset({"yuv420p", "yuvj420p", "yuv420p10le"})
_COPY_RANGES = frozenset({HdrFormat.SDR, HdrFormat.HDR10, HdrFormat.HDR10_PLUS, HdrFormat.HLG})
_SAMPLE_ENTRIES = {"h264": "avc1", "hevc": "hvc1"}
_AAC_CHANNELS = (2, 6)
_MAX_SAMPLE_RATE = 48_000

# What a copy is made for when the client sends no capabilities: the Apple
# apps' download format.
COPY_TARGET = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(
        VideoCodecSupport(
            codec="hevc",
            profiles=("main", "main 10"),
            max_level=153,
            max_bit_depth=10,
            max_frame_rate=_DEFAULT_MAX_FRAME_RATE,
            dynamic_ranges=(HdrFormat.HDR10, HdrFormat.HLG),
            interlaced=False,
        ),
        VideoCodecSupport(
            codec="h264",
            profiles=("constrained baseline", "baseline", "main", "high"),
            max_level=42,
            max_bit_depth=8,
            max_frame_rate=_DEFAULT_MAX_FRAME_RATE,
            interlaced=False,
        ),
    ),
    audio_codecs=(AudioCodecSupport(codec="aac", max_channels=6, max_sample_rate=48_000),),
)


class CopyNotPossibleError(MediaError):
    """The file has no video, or the client plays no video codec a copy can have."""

    code = "copy_not_possible"


class CopyCheckError(MediaError):
    """The finished copy does not have the planned tracks (FFmpeg stopped early)."""

    code = "copy_invalid"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CopyAudio(_Model):
    plan: AudioPlan
    language: str | None = None
    default: bool = False


class CopySubtitle(_Model):
    stream_index: int
    language: str | None = None
    forced: bool = False


class CopyPlan(_Model):
    """Everything FFmpeg needs to make one copy; part of its :func:`copy_key`."""

    quality: CopyQuality
    video: VideoPlan
    audio: tuple[CopyAudio, ...] = ()
    subtitles: tuple[CopySubtitle, ...] = ()
    omitted_subtitles: tuple[int, ...] = Field(
        default=(), description="Picture subtitles, which MP4 copies cannot carry"
    )


def plan_copy(
    analysis: MediaAnalysis,
    quality: CopyQuality,
    capabilities: ClientCapabilities | None = None,
) -> CopyPlan:
    """The copy of ``analysis``'s file in ``quality`` for a client.

    Without ``capabilities`` the copy is made for :data:`COPY_TARGET`. Raises
    :class:`CopyNotPossibleError` for a file without video or a known
    duration (a finished copy is checked against it), and for a client that
    plays neither HEVC nor H.264.
    """
    video = analysis.primary_video
    if video is None:
        msg = "a download copy needs a video stream"
        raise CopyNotPossibleError(msg)
    if not analysis.duration_seconds or analysis.duration_seconds <= 0:
        msg = "a download copy needs a file with a known duration"
        raise CopyNotPossibleError(msg)
    client = capabilities or COPY_TARGET
    codec, support = _video_codec(quality, client)
    audio_support = client.audio_support("aac")
    max_channels = audio_support.max_channels if audio_support else 2
    default_audio = analysis.primary_audio
    audio = tuple(
        CopyAudio(
            plan=_audio_plan(stream, max_channels),
            language=stream.language,
            default=default_audio is not None and stream.index == default_audio.index,
        )
        for stream in analysis.audio_streams
    )
    subtitles = tuple(
        CopySubtitle(
            stream_index=stream.index,
            language=stream.language,
            forced=stream.disposition.forced,
        )
        for stream in analysis.subtitle_streams
        if stream.text_based
    )
    omitted = tuple(stream.index for stream in analysis.subtitle_streams if not stream.text_based)
    return CopyPlan(
        quality=quality,
        video=_video_plan(analysis, video, quality, codec, support, client),
        audio=audio,
        subtitles=subtitles,
        omitted_subtitles=omitted,
    )


def copy_key(version_id: uuid.UUID, fingerprint: str, plan: CopyPlan) -> str:
    """Name of the copy of one state of a file: 32 hex digits."""
    described = json.dumps(
        {"version": str(version_id), "file": fingerprint, "plan": plan.model_dump(mode="json")},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(described.encode()).hexdigest()[:32]


def estimated_copy_bytes(analysis: MediaAnalysis, plan: CopyPlan) -> int | None:
    """Expected size of the copy, from its bitrates and the duration; ``None`` if unknown."""
    duration = analysis.duration_seconds
    if duration is None or plan.video.bitrate is None:
        return None
    rate = plan.video.bitrate + sum(entry.plan.bitrate or 0 for entry in plan.audio)
    return int(rate * duration / 8)


def _video_codec(quality: CopyQuality, client: ClientCapabilities) -> tuple[str, VideoCodecSupport]:
    preferred = ("h264",) if quality is CopyQuality.COMPATIBLE else ("hevc", "h264")
    for codec in preferred:
        support = client.video_support(codec)
        if support is not None:
            return codec, support
    msg = "the client plays no video codec a download copy can have"
    raise CopyNotPossibleError(msg)


def _video_plan(
    analysis: MediaAnalysis,
    video: VideoStream,
    quality: CopyQuality,
    codec: str,
    support: VideoCodecSupport,
    client: ClientCapabilities,
) -> VideoPlan:
    box = _Box(support.max_width, support.max_height).limit_quality(_HEIGHTS[quality])
    target_height = box.quality_height(video)
    bitrate = _ladder_bitrate(codec, target_height)
    max_frame_rate = min(
        _MAX_FRAME_RATE.get(quality, _DEFAULT_MAX_FRAME_RATE),
        support.max_frame_rate or _DEFAULT_MAX_FRAME_RATE,
    )
    if _copyable(analysis, video, codec, client, box, bitrate, max_frame_rate):
        return VideoPlan(
            stream_index=video.index,
            action=StreamAction.COPY,
            codec=codec,
            codec_tag=_SAMPLE_ENTRIES[codec],
            width=video.width,
            height=video.height,
            bitrate=video.bitrate or analysis.bitrate,
            frame_rate=video.frame_rate,
            bit_depth=video.bit_depth,
            dynamic_range=_transcode_source_range(video),
        )

    source_range = _transcode_source_range(video)
    keeps_hdr = (
        codec == "hevc"
        and source_range in (HdrFormat.HDR10, HdrFormat.HLG)
        and source_range in support.dynamic_ranges
        and support.max_bit_depth >= 10
    )
    if analysis.bitrate is not None:
        bitrate = max(min(bitrate, analysis.bitrate), 200_000)
    width, height = _even(*_scaled(video, box.width, box.height))
    return VideoPlan(
        stream_index=video.index,
        action=StreamAction.TRANSCODE,
        codec=codec,
        codec_tag=_SAMPLE_ENTRIES[codec],
        width=width,
        height=height,
        bitrate=bitrate,
        frame_rate=_capped_frame_rate(video.frame_rate, max_frame_rate),
        bit_depth=10 if keeps_hdr else 8,
        dynamic_range=source_range if keeps_hdr else HdrFormat.SDR,
        tone_map=video.hdr_format is not HdrFormat.SDR and not keeps_hdr,
        deinterlace=bool(video.interlaced),
    )


def _copyable(
    analysis: MediaAnalysis,
    video: VideoStream,
    codec: str,
    client: ClientCapabilities,
    box: _Box,
    bitrate: int,
    max_frame_rate: float,
) -> bool:
    """Whether the video stream can go into the copy unchanged."""
    if video.codec != codec or video.interlaced or video.hdr_format not in _COPY_RANGES:
        return False
    if video.pixel_format not in _COPY_PIXEL_FORMATS or video.rotation:
        return False
    if codec == "h264" and (video.bit_depth or 8) > 8:
        return False
    if video.width is None or video.height is None:
        return False
    if _scaled(video, box.width, box.height) != (video.width, video.height):
        return False  # larger than the quality
    if box.height is not None and _quality_height(video) > box.height:
        return False  # wide frames count by their 16:9 height (1920x800 is 1080p)
    frame_rate = video.frame_rate.value if video.frame_rate else None
    if frame_rate is None or frame_rate > max_frame_rate + 0.01:
        return False
    source_bitrate = video.bitrate or analysis.bitrate
    if source_bitrate is None or source_bitrate > bitrate * _COPY_BITRATE_ALLOWANCE:
        return False
    return not _video_reasons(video, client)


def _audio_plan(stream: AudioStream, max_channels: int) -> AudioPlan:
    channels = 6 if (stream.channels or 2) > 2 and max_channels >= 6 else 2
    sample_rate = min(stream.sample_rate or _MAX_SAMPLE_RATE, _MAX_SAMPLE_RATE)
    profile = (stream.profile or "").lower()
    if (
        stream.codec == "aac"
        and profile == "lc"
        and stream.channels in _AAC_CHANNELS
        and stream.channels == channels
        and (stream.sample_rate or 0) <= _MAX_SAMPLE_RATE
    ):
        return AudioPlan(
            stream_index=stream.index,
            action=StreamAction.COPY,
            codec="aac",
            channels=stream.channels,
            sample_rate=stream.sample_rate,
            bitrate=stream.bitrate,
        )
    return AudioPlan(
        stream_index=stream.index,
        action=StreamAction.TRANSCODE,
        codec="aac",
        channels=channels,
        sample_rate=sample_rate,
        bitrate=audio_bitrate("aac", channels),
    )


# --------------------------------------------------------------------------
# subtitle track flags

# tkhd flag of an enabled track; tx3g display flag "all samples are forced".
_TRACK_ENABLED = 0x000001
_ALL_SAMPLES_FORCED = 0x40000000
_MAX_MOOV_BYTES = 64 * 1024 * 1024


def mark_subtitle_tracks(fd: int, forced: Sequence[bool]) -> None:
    """Disable every tx3g track of the MP4 open as ``fd``, and mark the forced ones.

    ``forced`` lists the subtitle tracks in their order in the file. FFmpeg
    enables the first track of each kind when none is the default, so a
    player would show the first subtitles without being asked; and it writes
    forcedness only into boxes Apple's players do not read. Both flags are
    fixed-size fields, changed in place. Raises :class:`MediaError` when the
    file does not have the expected boxes.
    """
    size = os.fstat(fd).st_size
    moov = _top_level_box(fd, size, b"moov")
    data = os.pread(fd, moov[1] - moov[0], moov[0])
    tracks = [
        (tkhd, stsd)
        for tkhd, stsd in _tracks(data, 8, len(data))
        if data[stsd + 20 : stsd + 24] == b"tx3g"  # the first sample entry's type
    ]
    if len(tracks) != len(forced):
        msg = f"the copy has {len(tracks)} subtitle tracks, {len(forced)} were planned"
        raise MediaError(msg)
    for (tkhd, stsd), is_forced in zip(tracks, forced, strict=True):
        flags = int.from_bytes(data[tkhd + 9 : tkhd + 12], "big") & ~_TRACK_ENABLED
        os.pwrite(fd, flags.to_bytes(3, "big"), moov[0] + tkhd + 9)
        # stsd: header 8, version/flags 4, entry count 4; tx3g entry: size 4,
        # type 4, reserved 6, data reference index 2, then display flags.
        offset = stsd + 16 + 8 + 8
        display = struct.unpack(">I", data[offset : offset + 4])[0]
        if is_forced:
            display |= _ALL_SAMPLES_FORCED
        os.pwrite(fd, struct.pack(">I", display), moov[0] + offset)


def _top_level_box(fd: int, size: int, wanted: bytes) -> tuple[int, int]:
    offset = 0
    while offset + 8 <= size:
        header = os.pread(fd, 16, offset)
        length, kind = struct.unpack(">I4s", header[:8])
        if length == 1:
            length = struct.unpack(">Q", header[8:16])[0]
        elif length == 0:
            length = size - offset
        if length < 8 or offset + length > size:
            break
        if kind == wanted:
            if length > _MAX_MOOV_BYTES:
                break
            return offset, offset + length
        offset += length
    msg = f"the copy has no {wanted.decode()} box"
    raise MediaError(msg)


def _children(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """``(type, start, end)`` of the boxes between ``start`` and ``end``."""
    offset = start
    while offset + 8 <= end:
        length, kind = struct.unpack(">I4s", data[offset : offset + 8])
        if length < 8 or offset + length > end:
            msg = "the copy has a malformed box"
            raise MediaError(msg)
        yield kind, offset, offset + length
        offset += length


def _child(data: bytes, start: int, end: int, path: Sequence[bytes]) -> int:
    """Start of the box at ``path`` below the box spanning ``start``..``end``."""
    for kind, child_start, child_end in _children(data, start, end):
        if kind == path[0]:
            if len(path) == 1:
                return child_start
            return _child(data, child_start + 8, child_end, path[1:])
    msg = f"the copy has no {b'/'.join(path).decode()} box"
    raise MediaError(msg)


def _tracks(data: bytes, start: int, end: int) -> Iterator[tuple[int, int]]:
    """``(tkhd, stsd)`` box offsets of every track in ``moov``'s contents."""
    for kind, track_start, track_end in _children(data, start, end):
        if kind != b"trak":
            continue
        tkhd = _child(data, track_start + 8, track_end, [b"tkhd"])
        stsd = _child(data, track_start + 8, track_end, [b"mdia", b"minf", b"stbl", b"stsd"])
        if stsd + 24 + 12 > track_end:
            msg = "the copy has a malformed sample description"
            raise MediaError(msg)
        yield tkhd, stsd
