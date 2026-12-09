"""FFmpeg command lines for streaming and subtitles (work package M4).

:func:`build_hls_command` turns a :class:`PlaybackDecision` into one FFmpeg
invocation that writes an HLS playlist with fMP4 segments: streams are copied
(remux), audio is re-encoded (direct stream) or video is re-encoded
(transcode, with deinterlacing, HDR tone mapping, scaling, frame rate limits
and burned-in subtitles). :func:`build_copy_command` writes a download copy
(:mod:`framehall.media.copies`). :func:`build_subtitle_command` converts a text
subtitle stream, or a separate subtitle file, into WebVTT, ASS or SRT;
:func:`build_subtitles_command` converts several streams to WebVTT in one pass.

Commands are argument lists for :func:`run_ffmpeg` or :func:`run_tool`, never
shell strings. Inputs are validated against the library roots and opened only
as local files of an accepted format; outputs must lie outside the library,
so originals are never written to.
"""

from __future__ import annotations

import math
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from framehall.media.copies import CopyAudio, CopyPlan
from framehall.media.decision import (
    AudioPlan,
    Delivery,
    PlaybackDecision,
    StreamAction,
    SubtitleDelivery,
    VideoPlan,
)
from framehall.media.errors import MediaCommandError, MediaPathError, TranscodeError
from framehall.media.hwaccel import (
    HardwareAccel,
    VideoEncoder,
    hardware_device_args,
    profile_args,
    upload_filters,
)
from framehall.media.languages import normalize_language
from framehall.media.models import (
    ContentLightLevel,
    HdrFormat,
    MasteringDisplay,
    MediaAnalysis,
    SubtitleStream,
    VideoStream,
)
from framehall.media.paths import resolve_media_file
from framehall.media.tools import (
    MediaTools,
    ToolResult,
    clean_stderr,
    file_url,
    input_options,
    run_tool,
)

HLS_PLAYLIST = "index.m3u8"
HLS_INIT_SEGMENT = "init.mp4"
HLS_SEGMENT_PATTERN = "segment_%05d.m4s"
HLS_GOP_PATTERN = "gop_%06d.m4s"
"""Fragments of copied video, one per keyframe, numbered by keyframe (see :class:`GopStart`)."""
HLS_TIMELINE_OFFSET = 1
"""Seconds added to every output timestamp.

Fragments carry absolute decoding times (``frag_discont``), so segments from
a run restarted after a seek fit the init segment and the segments of the
first run. Without the offset, B-frames give the first run negative decoding
times, which FFmpeg shifts away in that run only.
"""
# Seek this far before a keyframe: FFprobe rounds times to microseconds, and a
# seek point after the keyframe would drop it.
_GOP_SEEK_MARGIN = 0.0005

AUDIO_ENCODERS = {
    "aac": "aac",
    "opus": "libopus",
    "mp3": "libmp3lame",
    "ac3": "ac3",
    "eac3": "eac3",
    "flac": "flac",
    "alac": "alac",
}
# Explicit layouts: FFmpeg's default 4-channel layout (4.0) is rejected by the
# Opus encoder, and AC-3 sources are often 5.1(side), which Opus also rejects.
CHANNEL_LAYOUTS = {
    1: "mono",
    2: "stereo",
    3: "3.0",
    4: "quad",
    5: "5.0",
    6: "5.1",
    7: "6.1",
    8: "7.1",
}
# Subtitle output format: (FFmpeg encoder, FFmpeg muxer).
SUBTITLE_FORMATS = {
    "webvtt": ("webvtt", "webvtt"),
    "ass": ("ass", "ass"),
    "srt": ("srt", "srt"),
}


class EncoderPreset(StrEnum):
    """Trade-off between encoding speed and quality per bit."""

    SPEED = "speed"
    BALANCED = "balanced"
    QUALITY = "quality"


_PRESETS: dict[str, dict[EncoderPreset, str]] = {
    "libx264": {
        EncoderPreset.SPEED: "superfast",
        EncoderPreset.BALANCED: "veryfast",
        EncoderPreset.QUALITY: "medium",
    },
    "libx265": {
        EncoderPreset.SPEED: "ultrafast",
        EncoderPreset.BALANCED: "superfast",
        EncoderPreset.QUALITY: "fast",
    },
    "libsvtav1": {
        EncoderPreset.SPEED: "12",
        EncoderPreset.BALANCED: "10",
        EncoderPreset.QUALITY: "8",
    },
    # libvpx-vp9 -cpu-used in real-time mode
    "libvpx-vp9": {
        EncoderPreset.SPEED: "8",
        EncoderPreset.BALANCED: "7",
        EncoderPreset.QUALITY: "5",
    },
}
_HARDWARE_PRESETS: dict[HardwareAccel, dict[EncoderPreset, str]] = {
    HardwareAccel.QSV: {
        EncoderPreset.SPEED: "veryfast",
        EncoderPreset.BALANCED: "faster",
        EncoderPreset.QUALITY: "medium",
    },
    HardwareAccel.NVENC: {
        EncoderPreset.SPEED: "p2",
        EncoderPreset.BALANCED: "p4",
        EncoderPreset.QUALITY: "p6",
    },
}

# Software tone mapping (zscale + tonemap), see the README for its limits.
_TONE_MAP_TAIL = (
    "t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
    "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv"
)
_PQ = "smpte2084"
_HLG = "arib-std-b67"
_FILTERGRAPH_SPECIAL = re.compile(r"([\\'\[\],;])")


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GopStart(_Model):
    """Where a run that cuts copied video at every keyframe starts.

    Copied video can only be cut at keyframes, and a run restarted after a
    seek must cut exactly where the first run cut. Such runs write one
    fragment per keyframe (``gop_NNNNNN.m4s``, numbered by keyframe) and keep
    the source timestamps, so fragments of different runs are
    interchangeable; a planned segment is served as its fragments joined.
    """

    ordinal: int = Field(ge=0, description="Number of the first keyframe (0 = first of the file)")
    seconds: float = Field(
        ge=0,
        allow_inf_nan=False,
        description="Presentation time of that keyframe on the file's timeline (FFprobe's value)",
    )


class HlsOptions(_Model):
    """Segmenting of one HLS output."""

    segment_seconds: int = Field(default=6, ge=1, le=30)
    start_segment: int = Field(
        default=0, ge=0, description="First segment to write; playback starts at its start time"
    )
    gop_start: GopStart | None = Field(
        default=None,
        description="Copied video only: cut at every keyframe, starting at this one",
    )
    progress: bool = Field(
        default=False, description="Write FFmpeg progress blocks (key=value lines) to stdout"
    )

    @model_validator(mode="after")
    def _one_start(self) -> HlsOptions:
        if self.gop_start is not None and self.start_segment:
            msg = "start_segment and gop_start exclude each other"
            raise ValueError(msg)
        return self

    @property
    def start_seconds(self) -> int:
        return self.start_segment * self.segment_seconds


class EncodingOptions(_Model):
    """Server settings for re-encoding."""

    preset: EncoderPreset = EncoderPreset.BALANCED
    threads: int = Field(default=0, ge=0, le=128, description="0 lets FFmpeg decide")


@dataclass(frozen=True, slots=True)
class FfmpegCommand:
    """One FFmpeg run: its arguments, extra environment and main output file."""

    argv: tuple[str, ...]
    source: Path
    output: Path
    env: Mapping[str, str] = field(default_factory=dict)
    video_size: tuple[int, int] | None = None
    """Displayed width and height of the output video, after rotation."""
    pass_fds: tuple[int, ...] = ()
    """Descriptors FFmpeg inherits: the command names them as ``/proc/self/fd/<n>``."""


@dataclass(frozen=True, slots=True)
class FfmpegProgress:
    """One block of FFmpeg ``-progress`` output."""

    out_time_seconds: float | None
    frame: int | None
    speed: float | None
    total_size: int | None
    finished: bool


class ProgressParser:
    """Collects FFmpeg ``-progress`` lines into :class:`FfmpegProgress` snapshots."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def feed(self, line: str) -> FfmpegProgress | None:
        """Add one line; returns a snapshot when the line ends a block."""
        key, separator, value = line.strip().partition("=")
        if not separator:
            return None
        self._values[key.strip()] = value.strip()
        if key.strip() != "progress":
            return None
        values, self._values = self._values, {}
        out_time_us = _number(values.get("out_time_us"))
        speed = values.get("speed", "").removesuffix("x")
        return FfmpegProgress(
            out_time_seconds=None if out_time_us is None else max(out_time_us, 0) / 1_000_000,
            frame=_number(values.get("frame")),
            speed=_decimal(speed),
            total_size=_number(values.get("total_size")),
            finished=values["progress"] == "end",
        )


# --------------------------------------------------------------------------
# HLS


def build_hls_command(
    source: str | Path,
    analysis: MediaAnalysis,
    decision: PlaybackDecision,
    output_dir: str | Path,
    *,
    allowed_roots: Sequence[Path],
    tools: MediaTools | None = None,
    hls: HlsOptions | None = None,
    encoding: EncodingOptions | None = None,
    video_encoder: VideoEncoder | None = None,
) -> FfmpegCommand:
    """FFmpeg command that writes ``decision``'s HLS stream into ``output_dir``.

    ``analysis`` must describe ``source``. ``output_dir`` must exist and lie
    outside every library root; FFmpeg writes ``index.m3u8``, ``init.mp4``
    and ``segment_NNNNN.m4s`` there (segments appear under a ``.tmp`` name
    first). A video transcode uses ``video_encoder`` (see
    :func:`choose_video_encoder`) or, without one, the CPU encoder for the
    planned codec. Raises :class:`MediaCommandError` when the decision does
    not fit the file or asks for an encoder FRAMEHALL does not drive, and
    :class:`MediaPathError` for invalid paths.
    """
    tools = tools or MediaTools()
    hls = hls or HlsOptions()
    encoding = encoding or EncodingOptions()
    if decision.delivery is not Delivery.HLS:
        msg = "direct play serves the original file; there is no FFmpeg command"
        raise MediaCommandError(msg)
    if decision.video is None and decision.audio is None:
        msg = "the decision selects no stream"
        raise MediaCommandError(msg)

    gop = hls.gop_start
    if gop is not None and (
        decision.video is None or decision.video.action is StreamAction.TRANSCODE
    ):
        msg = "keyframe fragments are for copied video; transcodes force their own keyframes"
        raise MediaCommandError(msg)

    path = resolve_media_file(source, allowed_roots)
    directory = output_directory(output_dir, allowed_roots)
    start = hls.start_seconds
    if start and analysis.duration_seconds is not None and start >= analysis.duration_seconds:
        msg = f"segment {hls.start_segment} starts after the end of the file"
        raise MediaCommandError(msg)
    if gop is not None and analysis.duration_seconds is not None:
        end = (analysis.start_time_seconds or 0.0) + analysis.duration_seconds
        if gop.seconds >= end:
            msg = f"keyframe {gop.ordinal} lies after the end of the file"
            raise MediaCommandError(msg)

    video = _video_stream(analysis, decision.video) if decision.video else None
    subtitle_plan = decision.subtitle
    burn_in = None
    if subtitle_plan is not None and subtitle_plan.delivery is SubtitleDelivery.BURN_IN:
        burn_in = _subtitle_stream(analysis, subtitle_plan.stream_index)

    encoder = None
    if decision.video is not None and decision.video.action is StreamAction.TRANSCODE:
        encoder = _transcode_encoder(decision.video, video_encoder)

    argv = [tools.ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "error", "-y"]
    if hls.progress:
        argv += ["-progress", "pipe:1", "-stats_period", "1"]
    if encoder is not None:
        argv += hardware_device_args(encoder)
    argv += input_options()
    if gop is not None:
        # Keep the source timestamps (made to start at 0), seek to the
        # keyframe by its own timestamp and drop what lies before it.
        argv += ["-copyts", "-start_at_zero"]
        if gop.ordinal > 0:
            seek = max(gop.seconds - _GOP_SEEK_MARGIN, 0.0)
            argv += ["-seek_timestamp", "1", "-ss", f"{seek:.6f}"]
    elif start:
        argv += ["-ss", str(start)]
    argv += ["-i", file_url(path)]

    env: dict[str, str] = {}
    video_size = None
    if decision.video is not None and video is not None:
        video_args, video_size = _video_args(
            path,
            analysis,
            video,
            decision.video,
            encoder,
            burn_in,
            hls.start_seconds,
            hls.segment_seconds,
            encoding,
            env,
        )
        argv += video_args
    if decision.audio is not None:
        # The chosen audio stream, then the renditions: output audio stream n
        # is track n + 2 when there is video (see framehall.media.demux).
        audio_plans = (decision.audio, *decision.audio_renditions)
        for number, plan in enumerate(audio_plans):
            argv += _audio_args(analysis, plan, number)
    if encoding.threads:
        argv += ["-threads", str(encoding.threads)]
    if gop is not None:
        argv += ["-copypriorss", "0"]

    playlist = directory / HLS_PLAYLIST
    argv += [
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-f",
        "hls",
        # One fragment per keyframe for copied video (see GopStart).
        "-hls_time",
        "0.001" if gop is not None else str(hls.segment_seconds),
        "-hls_list_size",
        "0",
        "-hls_playlist_type",
        "event",
        "-hls_segment_type",
        "fmp4",
        "-hls_fmp4_init_filename",
        HLS_INIT_SEGMENT,
        "-hls_segment_filename",
        str(directory / (HLS_GOP_PATTERN if gop is not None else HLS_SEGMENT_PATTERN)),
        # Absolute decoding times in every fragment, not times since the run began.
        "-hls_segment_options",
        "movflags=+frag_discont",
        "-hls_flags",
        "independent_segments+temp_file",
        "-start_number",
        str(gop.ordinal if gop is not None else hls.start_segment),
        "-output_ts_offset",
        str(HLS_TIMELINE_OFFSET + (0 if gop is not None else start)),
    ]
    argv.append(str(playlist))
    return FfmpegCommand(
        argv=tuple(argv), source=path, output=playlist, env=env, video_size=video_size
    )


# Keyframes of download copies: often enough for quick seeks, rarely enough
# to cost little.
COPY_KEYFRAME_SECONDS = 4
# Download copies yield the CPU to live streams (nice value of FFmpeg).
COPY_NICENESS = 10


def build_copy_command(
    source: str | Path,
    analysis: MediaAnalysis,
    plan: CopyPlan,
    output: str | Path,
    *,
    allowed_roots: Sequence[Path],
    max_file_bytes: int,
    tools: MediaTools | None = None,
    encoding: EncodingOptions | None = None,
    video_encoder: VideoEncoder | None = None,
) -> FfmpegCommand:
    """FFmpeg command that writes the download copy ``plan`` to the MP4 file ``output``.

    ``output``'s folder must exist outside every library root. FFmpeg runs
    with a lower CPU priority (:data:`COPY_NICENESS`) through ``nice``,
    writes progress blocks to stdout and stops at ``max_file_bytes``. A video
    transcode uses ``video_encoder`` or the CPU encoder for the planned codec.
    Raises :class:`MediaCommandError` when the plan does not fit the file.
    """
    tools = tools or MediaTools()
    encoding = encoding or EncodingOptions()
    if max_file_bytes <= 0:
        msg = "the size limit of a copy must be positive"
        raise MediaCommandError(msg)
    path = resolve_media_file(source, allowed_roots)
    target = Path(output)
    directory = output_directory(target.parent, allowed_roots)
    target = directory / target.name
    if target.suffix != ".mp4":
        msg = "a download copy is an .mp4 file"
        raise MediaCommandError(msg)
    video = _video_stream(analysis, plan.video)
    encoder = None
    if plan.video.action is StreamAction.TRANSCODE:
        encoder = _transcode_encoder(plan.video, video_encoder)

    argv = [tools.nice, "-n", str(COPY_NICENESS), tools.ffmpeg]
    argv += ["-nostdin", "-hide_banner", "-nostats", "-loglevel", "error", "-y"]
    argv += ["-progress", "pipe:1", "-stats_period", "1"]
    if encoder is not None:
        argv += hardware_device_args(encoder)
    argv += [*input_options(), "-i", file_url(path)]

    env: dict[str, str] = {}
    video_args, video_size = _video_args(
        path,
        analysis,
        video,
        plan.video,
        encoder,
        None,
        0,
        COPY_KEYFRAME_SECONDS,
        encoding,
        env,
    )
    argv += [*video_args, "-disposition:v:0", "default"]
    for number, audio in enumerate(plan.audio):
        argv += _copy_audio_args(analysis, audio, number)
    for number, subtitle in enumerate(plan.subtitles):
        stream = _subtitle_stream(analysis, subtitle.stream_index)
        if not stream.text_based:
            msg = f"{stream.codec} subtitles are pictures; a copy carries text subtitles only"
            raise MediaCommandError(msg)
        argv += [
            "-map",
            f"0:{stream.index}",
            f"-c:s:{number}",
            "mov_text",
            f"-metadata:s:s:{number}",
            f"language={_mp4_language(subtitle.language)}",
            # Players find forced tracks by the flag mark_subtitle_tracks sets.
            f"-disposition:s:{number}",
            "forced" if subtitle.forced else "0",
        ]
    if encoding.threads:
        argv += ["-threads", str(encoding.threads)]
    argv += [
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        "-fs",
        str(max_file_bytes),
        "-f",
        "mp4",
        file_url(target),
    ]
    return FfmpegCommand(
        argv=tuple(argv), source=path, output=target, env=env, video_size=video_size
    )


def _copy_audio_args(analysis: MediaAnalysis, audio: CopyAudio, number: int) -> list[str]:
    plan = audio.plan
    if not any(stream.index == plan.stream_index for stream in analysis.audio_streams):
        msg = f"stream {plan.stream_index} is not an audio stream of this file"
        raise MediaCommandError(msg)
    args = ["-map", f"0:{plan.stream_index}"]
    if plan.action is StreamAction.COPY:
        args += [f"-c:a:{number}", "copy", f"-bsf:a:{number}", "aac_adtstoasc"]
    else:
        if plan.codec != "aac" or plan.channels not in (2, 6):
            msg = "download copies carry AAC audio in stereo or 5.1"
            raise MediaCommandError(msg)
        args += [
            f"-c:a:{number}",
            "aac",
            f"-profile:a:{number}",
            "aac_low",
            f"-ch_layout:a:{number}",
            CHANNEL_LAYOUTS[plan.channels],
        ]
        if plan.sample_rate is not None:
            args += [f"-ar:a:{number}", str(plan.sample_rate)]
        if plan.bitrate is not None:
            args += [f"-b:a:{number}", str(plan.bitrate)]
    return [
        *args,
        f"-metadata:s:a:{number}",
        f"language={_mp4_language(audio.language)}",
        f"-disposition:a:{number}",
        "default" if audio.default else "0",
    ]


def _mp4_language(language: str | None) -> str:
    """ISO 639-2 code for the MP4 track header; ``und`` when unknown."""
    if language is None or not re.fullmatch(r"[a-z]{3}", language):
        return "und"
    return language


# Joining language versions (Source Manager)

# Codecs a joined MP4 file takes as they are (stream copy).
MERGE_VIDEO_CODECS = frozenset({"h264", "hevc", "av1"})
MERGE_AUDIO_CODECS = frozenset({"aac", "ac3", "eac3", "mp3", "alac"})
MAX_MERGE_AUDIO = 8
_SHA256_LINE = re.compile(r"SHA256=([0-9a-f]{64})")
# A name FFmpeg writes as given: one path component, no control characters.
_PLAIN_MP4_NAME = re.compile(r"[^/\x00-\x1f\x7f%]{1,200}\.mp4")


@dataclass(frozen=True, slots=True)
class MergeAudio:
    """One audio stream of a joined file: stream ``stream_index`` of the file open as ``fd``.

    ``analysis`` is :func:`~framehall.media.analysis.analyze_file`'s result for
    that file, and ``stream_index`` the index it reports for the stream.
    """

    fd: int
    analysis: MediaAnalysis
    stream_index: int
    language: str | None


def build_audio_merge_command(
    video_fd: int,
    video_analysis: MediaAnalysis,
    audio: Sequence[MergeAudio],
    output_fd: int,
    *,
    max_file_bytes: int,
    tools: MediaTools | None = None,
) -> FfmpegCommand:
    """FFmpeg command that joins language versions of one film into an MP4 file.

    The first video stream of the file open as ``video_fd`` and the
    ``audio`` streams, in that order, are copied without decoding: the first
    audio stream is the default one, the others are not, so players enable
    only it. Tracks carry their language (ISO 639-2/T, else ``und``) and
    nothing else of the files: no titles, tags or chapters. The index goes
    to the front (faststart) and FFmpeg stops at ``max_file_bytes``.

    FFmpeg reads the files and writes the joined file only through the
    caller's descriptors (``/proc/self/fd/<n>``, passed to FFmpeg with
    :attr:`FfmpegCommand.pass_fds`): it never opens a file by a name that
    could have been swapped or replaced by a link since the caller checked
    it. ``output_fd`` is the empty file :func:`create_joined_file` made. Run
    the command with :func:`run_ffmpeg`, keeping the descriptors open, and
    check the joined file with :func:`~framehall.media.analysis.analyze_file`
    before using it: FFmpeg stops at the size limit with status 0. Raises
    :class:`MediaPathError` for descriptors and :class:`MediaCommandError`
    for streams or codecs that cannot be joined.
    """
    tools = tools or MediaTools()
    if max_file_bytes <= 0:
        msg = "the size limit of a joined file must be positive"
        raise MediaCommandError(msg)
    if not 1 <= len(audio) <= MAX_MERGE_AUDIO:
        msg = f"a joined file has 1 to {MAX_MERGE_AUDIO} audio streams"
        raise MediaCommandError(msg)
    video = video_analysis.video_streams[0] if video_analysis.video_streams else None
    if video is None:
        msg = "the video file has no video stream"
        raise MediaCommandError(msg)
    if video.codec not in MERGE_VIDEO_CODECS:
        msg = f"{video.codec} video cannot be joined into MP4"
        raise MediaCommandError(msg)

    inputs: list[int] = []

    def input_number(fd: int) -> int:
        if fd not in inputs:
            _check_open_file(fd)
            inputs.append(fd)
        return inputs.index(fd)

    maps = ["-map", f"{input_number(video_fd)}:{video.index}"]
    stream_args: list[str] = []
    for number, entry in enumerate(audio):
        stream = next(
            (found for found in entry.analysis.audio_streams if found.index == entry.stream_index),
            None,
        )
        if stream is None:
            msg = f"stream {entry.stream_index} is not an audio stream of its file"
            raise MediaCommandError(msg)
        if stream.codec not in MERGE_AUDIO_CODECS:
            msg = f"{stream.codec} audio cannot be joined into MP4"
            raise MediaCommandError(msg)
        maps += ["-map", f"{input_number(entry.fd)}:{stream.index}"]
        if stream.codec == "aac":
            # AAC from MPEG-TS has ADTS headers, which MP4 does not take.
            stream_args += [f"-bsf:a:{number}", "aac_adtstoasc"]
        stream_args += [
            f"-metadata:s:a:{number}",
            f"language={_mp4_language(normalize_language(entry.language))}",
            f"-disposition:a:{number}",
            "default" if number == 0 else "0",
        ]

    _check_empty_file(output_fd, inputs)
    target = _fd_path(output_fd)

    argv = [tools.nice, "-n", str(COPY_NICENESS), tools.ffmpeg]
    # -y: the output is the caller's own new, empty file, opened by descriptor.
    argv += ["-nostdin", "-hide_banner", "-nostats", "-loglevel", "error", "-y"]
    for fd in inputs:
        argv += [*input_options(), "-i", file_url(_fd_path(fd))]
    argv += [*maps, "-c", "copy", "-disposition:v:0", "default"]
    dolby_vision = video.dolby_vision
    if video.codec == "hevc":
        # Apple's players need hvc1, not hev1. Dolby Vision profile 5 has no
        # HDR10 base layer and must be signalled as dvh1, as in stream runs.
        profile_5 = dolby_vision is not None and dolby_vision.profile == 5
        argv += ["-tag:v", "dvh1" if profile_5 else "hvc1"]
    if dolby_vision is not None:
        argv += ["-strict", "unofficial"]  # FFmpeg writes dvcC only when asked
    argv += [
        *stream_args,
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        "-fs",
        str(max_file_bytes),
        "-f",
        "mp4",
        file_url(target),
    ]
    return FfmpegCommand(
        argv=tuple(argv),
        source=_fd_path(video_fd),
        output=target,
        pass_fds=(*inputs, output_fd),
    )


def create_joined_file(dir_fd: int, name: str) -> int:
    """Create the empty file ``name`` in the folder open as ``dir_fd`` for a join.

    The name is one plain ``.mp4`` component that must not exist yet, not even
    as a link: the file is created with ``O_CREAT | O_EXCL | O_NOFOLLOW``
    relative to ``dir_fd``, readable and writable by the owner only. Returns
    the descriptor (close-on-exec) for :func:`build_audio_merge_command`; the
    caller closes it, and removes the file when the join fails. Raises
    :class:`MediaPathError`.
    """
    try:
        info = os.fstat(dir_fd)
    except OSError as exc:
        msg = "the output folder descriptor is not open"
        raise MediaPathError(msg) from exc
    if not stat.S_ISDIR(info.st_mode):
        msg = "the output folder descriptor is not a folder"
        raise MediaPathError(msg)
    if not _PLAIN_MP4_NAME.fullmatch(name) or name.startswith("."):
        msg = "a joined file is a plain .mp4 file name"
        raise MediaPathError(msg)
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        return os.open(name, flags, stat.S_IRUSR | stat.S_IWUSR, dir_fd=dir_fd)
    except FileExistsError as exc:
        msg = "the joined file must not exist yet"
        raise MediaPathError(msg, detail=name) from exc
    except OSError as exc:
        msg = "the joined file cannot be created"
        raise MediaPathError(msg, detail=name) from exc


async def stream_hash(
    fd: int,
    *,
    time_limit: float,
    stream_index: int | None = None,
    tools: MediaTools | None = None,
) -> str:
    """SHA-256 (hex) over the packets of one stream of the file open as ``fd``.

    The stream is ``stream_index`` as :func:`~framehall.media.analysis.analyze_file`
    reports it, by default the first video stream. FFmpeg reads the file
    through the caller's descriptor (``/proc/self/fd/<n>``), never by name.
    Two files with bit-identical streams have the same hash, whatever else
    they hold. Packets are hashed as the container stores them, so the same
    video in MP4 and in MPEG-TS hashes differently; timestamps are not part
    of the hash. Raises :class:`MediaPathError` when ``fd`` is not a regular
    file and :class:`TranscodeError` when FFmpeg fails or the stream does not
    exist.
    """
    tools = tools or MediaTools()
    if stream_index is not None and stream_index < 0:
        msg = "stream indexes are not negative"
        raise MediaCommandError(msg)
    _check_open_file(fd)
    path = _fd_path(fd)
    stream = "0:v:0" if stream_index is None else f"0:{stream_index}"
    argv = [tools.nice, "-n", str(COPY_NICENESS), tools.ffmpeg]
    argv += ["-nostdin", "-hide_banner", "-nostats", "-loglevel", "error"]
    argv += [*input_options(), "-i", file_url(path)]
    argv += ["-map", stream, "-c", "copy", "-f", "hash", "-hash", "sha256", "pipe:1"]
    result = await run_tool(argv, time_limit=time_limit, max_stdout_bytes=4096, pass_fds=(fd,))
    if result.returncode != 0:
        lines = clean_stderr(result.stderr_text(), path)
        msg = f"FFmpeg failed with exit status {result.returncode}"
        raise TranscodeError(msg, detail="\n".join(lines[-20:]) or None)
    found = _SHA256_LINE.fullmatch(result.stdout.decode("ascii", "replace").strip())
    if found is None:
        msg = "FFmpeg wrote no hash"
        raise TranscodeError(msg)
    return found.group(1)


def _fd_path(fd: int) -> Path:
    return Path(f"/proc/self/fd/{fd}")


def _check_open_file(fd: int) -> None:
    try:
        info = os.fstat(fd)
    except OSError as exc:
        msg = "the file descriptor is not open"
        raise MediaPathError(msg) from exc
    if fd < 0 or not stat.S_ISREG(info.st_mode):
        msg = "the file descriptor is not a regular file"
        raise MediaPathError(msg)


def _check_empty_file(fd: int, inputs: Sequence[int]) -> None:
    """``fd`` is a new file: regular, empty, one name, and none of the inputs."""
    try:
        info = os.fstat(fd)
    except OSError as exc:
        msg = "the joined file descriptor is not open"
        raise MediaPathError(msg) from exc
    if fd < 0 or not stat.S_ISREG(info.st_mode):
        msg = "the joined file descriptor is not a regular file"
        raise MediaPathError(msg)
    if info.st_size != 0 or info.st_nlink != 1:
        # FFmpeg truncates it: only an empty file with one name loses nothing.
        msg = "the joined file must be new and empty"
        raise MediaPathError(msg)
    for source in inputs:
        found = os.fstat(source)
        if (found.st_dev, found.st_ino) == (info.st_dev, info.st_ino):
            msg = "the joined file must not be one of the inputs"
            raise MediaPathError(msg)


def hls_segment_name(number: int) -> str:
    """File name of segment ``number`` as FFmpeg writes it."""
    return HLS_SEGMENT_PATTERN % number


def hls_gop_name(ordinal: int) -> str:
    """File name of the fragment that starts at keyframe ``ordinal`` (see :class:`GopStart`)."""
    return HLS_GOP_PATTERN % ordinal


def output_directory(path: str | Path, library_roots: Sequence[Path]) -> Path:
    """Resolve an existing output directory that lies outside every library root."""
    directory = Path(path)
    if not directory.is_absolute():
        msg = "the output directory must be an absolute path"
        raise MediaPathError(msg)
    if "%" in str(directory):
        # FFmpeg's HLS muxer expands %d anywhere in segment paths, with no escape.
        msg = "the output directory must not contain '%'"
        raise MediaPathError(msg, detail=str(directory))
    try:
        resolved = directory.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        msg = "the output directory does not exist"
        raise MediaPathError(msg, detail=str(directory)) from exc
    if not resolved.is_dir():
        msg = "the output path is not a directory"
        raise MediaPathError(msg, detail=str(directory))
    for root in library_roots:
        try:
            library = root.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if resolved == library or resolved.is_relative_to(library):
            msg = "FFmpeg output must not be written into a media library"
            raise MediaPathError(msg, detail=str(directory))
    return resolved


def _video_stream(analysis: MediaAnalysis, plan: VideoPlan) -> VideoStream:
    for stream in analysis.video_streams:
        if stream.index == plan.stream_index:
            return stream
    msg = f"stream {plan.stream_index} is not a video stream of this file"
    raise MediaCommandError(msg)


def _subtitle_stream(analysis: MediaAnalysis, index: int) -> SubtitleStream:
    for stream in analysis.subtitle_streams:
        if stream.index == index:
            return stream
    msg = f"stream {index} is not a subtitle stream of this file"
    raise MediaCommandError(msg)


def _rotated(video: VideoStream, width: int, height: int) -> tuple[int, int]:
    """FFmpeg turns rotated video upright when it decodes it."""
    return (height, width) if video.rotation in (90, 270) else (width, height)


def _transcode_encoder(plan: VideoPlan, chosen: VideoEncoder | None) -> VideoEncoder:
    encoder = chosen or VideoEncoder(codec=plan.codec)
    if encoder.codec != plan.codec:
        msg = f"the {encoder.codec} encoder cannot produce the planned {plan.codec} video"
        raise MediaCommandError(msg)
    if encoder.name is None:
        where = "" if not encoder.hardware else f" with {encoder.acceleration.value}"
        msg = f"FRAMEHALL cannot encode {plan.codec} video{where}"
        raise MediaCommandError(msg)
    return encoder


def _video_args(
    source: Path,
    analysis: MediaAnalysis,
    video: VideoStream,
    plan: VideoPlan,
    encoder: VideoEncoder | None,
    burn_in: SubtitleStream | None,
    start: int,
    keyframe_seconds: int,
    encoding: EncodingOptions,
    env: dict[str, str],
) -> tuple[list[str], tuple[int, int] | None]:
    if plan.action is StreamAction.COPY or encoder is None:
        if burn_in is not None:
            msg = "subtitles can only be burned in while the video is transcoded"
            raise MediaCommandError(msg)
        args = ["-map", f"0:{video.index}", "-c:v", "copy"]
        tag = plan.codec_tag
        dolby_vision = video.dolby_vision
        if plan.dynamic_range is HdrFormat.DOLBY_VISION:
            # FFmpeg writes the Dolby Vision configuration box only when told
            # that this unofficial extension is wanted. Profile 5 has no
            # HDR10 base layer and must be signalled as dvh1.
            args += ["-strict", "unofficial"]
            if dolby_vision is not None and dolby_vision.profile == 5:
                tag = "dvh1"
        if tag:
            args += ["-tag:v", tag]
        size = None
        if video.width and video.height:
            size = _rotated(video, video.width, video.height)
        return args, size

    if plan.width is None or plan.height is None:
        msg = "a video transcode needs the output size"
        raise MediaCommandError(msg)

    width, height = _rotated(video, plan.width, plan.height)
    graph = _filter_graph(source, analysis, video, plan, encoder, burn_in, start, width, height)
    args = ["-filter_complex", graph, "-map", "[vout]", "-c:v", str(encoder.name)]
    args += _encoder_args(encoder, video, plan, keyframe_seconds, encoding, env)
    return args, (width, height)


def _filter_graph(
    source: Path,
    analysis: MediaAnalysis,
    video: VideoStream,
    plan: VideoPlan,
    encoder: VideoEncoder,
    burn_in: SubtitleStream | None,
    start: int,
    width: int,
    height: int,
) -> str:
    source_size = None
    if video.width and video.height:
        source_size = _rotated(video, video.width, video.height)
    resize = (width, height) != source_size
    picture_burn_in = burn_in is not None and not burn_in.text_based

    chain: list[str] = []
    if plan.deinterlace:
        chain.append("bwdif=mode=send_frame")
    if plan.tone_map:
        # Tone mapping works on float RGB: resizing in its first step makes a
        # 2160p source to 1080p about four times cheaper. Picture subtitles
        # are drawn on the source-size frame, so they keep the later scale.
        tone_map_size = (width, height) if resize and not picture_burn_in else None
        chain.append(_tone_map_filter(video, tone_map_size))
        if tone_map_size is not None:
            resize = False

    graph: list[str] = []
    if burn_in is not None and picture_burn_in:
        # Picture subtitles are drawn on the source frame (their canvas is the
        # source size), horizontally centred and aligned to the bottom edge.
        graph.append(f"[0:{video.index}]{','.join(chain) or 'null'}[base]")
        graph.append(f"[base][0:{burn_in.index}]overlay=x=(W-w)/2:y=H-h:eof_action=pass[sub]")
        chain = []
        label = "[sub]"
    else:
        label = f"[0:{video.index}]"

    if resize:
        chain.append(f"scale=w={width}:h={height}")
    if burn_in is not None and burn_in.text_based:
        chain += _text_subtitle_filters(source, analysis, burn_in, start)
    if plan.frame_rate is not None and plan.frame_rate != video.frame_rate:
        chain.append(f"fps={plan.frame_rate}")
    chain += upload_filters(encoder, ten_bit=plan.bit_depth == 10)
    graph.append(f"{label}{','.join(chain)}[vout]")
    return ";".join(graph)


def _tone_map_filter(video: VideoStream, size: tuple[int, int] | None) -> str:
    transfer = video.color_transfer
    if transfer not in (_PQ, _HLG):
        transfer = _HLG if video.hdr_format is HdrFormat.HLG else _PQ
    input_range = "full" if video.color_range == "pc" else "tv"
    resize = f"w={size[0]}:h={size[1]}:f=spline36:" if size is not None else ""
    return (
        f"zscale={resize}tin={transfer}:pin=bt2020:min=bt2020nc:rin={input_range}:{_TONE_MAP_TAIL}"
    )


def _text_subtitle_filters(
    source: Path, analysis: MediaAnalysis, subtitle: SubtitleStream, start: int
) -> list[str]:
    position = [stream.index for stream in analysis.subtitle_streams].index(subtitle.index)
    render = f"subtitles=filename={_option_value(str(source))}:si={position}"
    if not start:
        return [_graph_escape(render)]
    # After an input seek frames start at 0; the renderer needs file time.
    return [f"setpts=PTS+{start}/TB", _graph_escape(render), f"setpts=PTS-{start}/TB"]


def _option_value(value: str) -> str:
    """Quote a filter option value (first level of FFmpeg filtergraph escaping)."""
    return "'" + value.replace("'", "'\\''") + "'"


def _graph_escape(description: str) -> str:
    """Escape one filter description for a filtergraph (second level)."""
    return _FILTERGRAPH_SPECIAL.sub(r"\\\1", description)


def _encoder_args(
    encoder: VideoEncoder,
    video: VideoStream,
    plan: VideoPlan,
    keyframe_seconds: int,
    encoding: EncodingOptions,
    env: dict[str, str],
) -> list[str]:
    bitrate = plan.bitrate
    if bitrate is None:
        msg = "a video transcode needs a target bitrate"
        raise MediaCommandError(msg)
    frame_rate = plan.frame_rate.value if plan.frame_rate else 25.0
    gop = max(1, math.ceil(frame_rate * keyframe_seconds))
    ten_bit = plan.bit_depth == 10
    hdr = plan.dynamic_range in (HdrFormat.HDR10, HdrFormat.HLG) and ten_bit
    name = str(encoder.name)

    args = ["-b:v", str(bitrate)]
    if name != "libsvtav1":
        # SVT-AV1 rejects a peak rate with its default prediction structure.
        args += ["-maxrate", str(bitrate), "-bufsize", str(2 * bitrate)]
    args += [
        "-g",
        str(gop),
        "-force_key_frames",
        f"expr:gte(t,n_forced*{keyframe_seconds})",
    ]
    if encoder.hardware:
        args += _hardware_encoder_args(encoder, ten_bit=ten_bit, preset=encoding.preset)
    elif name == "libx264":
        args += ["-preset", _PRESETS[name][encoding.preset], "-profile:v", "high"]
    elif name == "libx265":
        params = ["log-level=error", "open-gop=0"]
        if hdr:
            params += _x265_hdr_params(video, plan.dynamic_range)
        args += [
            "-preset",
            _PRESETS[name][encoding.preset],
            *profile_args(encoder, ten_bit=ten_bit),
            "-x265-params",
            ":".join(params),
        ]
    elif name == "libsvtav1":
        args += ["-preset", _PRESETS[name][encoding.preset]]
        env["SVT_LOG"] = "1"  # errors only; SVT-AV1 prints its configuration otherwise
    else:  # libvpx-vp9
        cpu_used = _PRESETS[name][encoding.preset]
        args += ["-deadline", "realtime", "-cpu-used", cpu_used, "-row-mt", "1"]
    if plan.codec_tag:
        args += ["-tag:v", plan.codec_tag]
    if hdr:
        transfer = _HLG if plan.dynamic_range is HdrFormat.HLG else _PQ
        args += [
            "-color_primaries",
            "bt2020",
            "-color_trc",
            transfer,
            "-colorspace",
            "bt2020nc",
            "-color_range",
            "tv",
        ]
    # Otherwise the encoder takes the colour properties of the filtered frames
    # (BT.709 after tone mapping, the source's own values without it).
    return args


def _hardware_encoder_args(
    encoder: VideoEncoder, *, ten_bit: bool, preset: EncoderPreset
) -> list[str]:
    args = profile_args(encoder, ten_bit=ten_bit)
    if encoder.acceleration is HardwareAccel.QSV:
        # Forced keyframes must be IDR frames so every segment starts cleanly.
        args += ["-preset", _HARDWARE_PRESETS[HardwareAccel.QSV][preset], "-forced_idr", "1"]
    elif encoder.acceleration is HardwareAccel.NVENC:
        args += [
            "-preset",
            _HARDWARE_PRESETS[HardwareAccel.NVENC][preset],
            "-rc",
            "vbr",
            "-forced-idr",
            "1",
        ]
        if encoder.device is not None:
            args += ["-gpu", encoder.device]
    # VAAPI turns forced keyframes into IDR frames on its own and has no presets.
    return args


def _x265_hdr_params(video: VideoStream, dynamic_range: HdrFormat) -> list[str]:
    if dynamic_range is HdrFormat.HLG:
        return [
            "colorprim=bt2020",
            f"transfer={_HLG}",
            "colormatrix=bt2020nc",
            "range=limited",
            "repeat-headers=1",
        ]
    params = [
        "hdr10=1",
        "hdr10-opt=1",
        "repeat-headers=1",
        "colorprim=bt2020",
        f"transfer={_PQ}",
        "colormatrix=bt2020nc",
        "range=limited",
    ]
    if (master := _master_display(video.mastering_display)) is not None:
        params.append(f"master-display={master}")
    if (light := _light_level(video.content_light_level)) is not None:
        params.append(f"max-cll={light}")
    return params


def _master_display(display: MasteringDisplay | None) -> str | None:
    """x265 notation: chromaticity in 0.00002 units, luminance in 0.0001 cd/m²."""
    if display is None:
        return None
    values = (
        display.green_x,
        display.green_y,
        display.blue_x,
        display.blue_y,
        display.red_x,
        display.red_y,
        display.white_point_x,
        display.white_point_y,
    )
    if any(value is None for value in values):
        return None
    if display.max_luminance is None or display.min_luminance is None:
        return None
    gx, gy, bx, by, rx, ry, wx, wy = (round((value or 0.0) * 50000) for value in values)
    high = round(display.max_luminance * 10000)
    low = round(display.min_luminance * 10000)
    return f"G({gx},{gy})B({bx},{by})R({rx},{ry})WP({wx},{wy})L({high},{low})"


def _light_level(level: ContentLightLevel | None) -> str | None:
    if level is None or level.max_content is None or level.max_average is None:
        return None
    return f"{level.max_content},{level.max_average}"


def _audio_args(analysis: MediaAnalysis, plan: AudioPlan, number: int = 0) -> list[str]:
    """Map and encode one audio stream as output audio stream ``number``."""
    if not any(stream.index == plan.stream_index for stream in analysis.audio_streams):
        msg = f"stream {plan.stream_index} is not an audio stream of this file"
        raise MediaCommandError(msg)
    out = f"a:{number}"
    args = ["-map", f"0:{plan.stream_index}"]
    if plan.action is StreamAction.COPY:
        args += [f"-c:{out}", "copy"]
        if plan.codec == "aac":
            # MPEG-TS and raw AAC carry ADTS headers, which MP4 does not allow.
            # The filter passes MP4-style AAC through unchanged.
            args += [f"-bsf:{out}", "aac_adtstoasc"]
        return args

    encoder = AUDIO_ENCODERS.get(plan.codec)
    if encoder is None:
        msg = f"FRAMEHALL cannot encode {plan.codec} audio"
        raise MediaCommandError(msg)
    args += [f"-c:{out}", encoder]
    if plan.channels is not None:
        layout = CHANNEL_LAYOUTS.get(plan.channels)
        if layout is None:
            msg = f"no channel layout for {plan.channels} channels"
            raise MediaCommandError(msg)
        args += [f"-ch_layout:{out}", layout]
        if encoder == "libopus" and plan.channels > 2:
            args += [f"-mapping_family:{out}", "1"]
    if plan.sample_rate is not None:
        args += [f"-ar:{out}", str(plan.sample_rate)]
    if plan.bitrate is not None:
        args += [f"-b:{out}", str(plan.bitrate)]
    return args


# --------------------------------------------------------------------------
# subtitles


def build_subtitle_command(
    source: str | Path,
    analysis: MediaAnalysis,
    stream_index: int,
    output: str | Path,
    *,
    allowed_roots: Sequence[Path],
    output_format: str = "webvtt",
    tools: MediaTools | None = None,
) -> FfmpegCommand:
    """FFmpeg command that converts one text subtitle stream into a separate file.

    ``source`` may be a video with embedded subtitles or a subtitle file
    (``.srt``, ``.vtt``, ``.ass``). ``output`` is overwritten; its directory
    must exist outside the library roots. Picture subtitles (PGS, VobSub,
    DVB) cannot be converted to text and raise :class:`MediaCommandError`.
    """
    tools = tools or MediaTools()
    formats = SUBTITLE_FORMATS.get(output_format)
    if formats is None:
        msg = f"unknown subtitle format {output_format!r}"
        raise MediaCommandError(msg)
    subtitle = _subtitle_stream(analysis, stream_index)
    if not subtitle.text_based:
        msg = f"{subtitle.codec} subtitles are pictures and cannot be converted to text"
        raise MediaCommandError(msg)

    path = resolve_media_file(source, allowed_roots)
    target = Path(output)
    if not target.is_absolute() or not target.name:
        msg = "the subtitle output must be an absolute file path"
        raise MediaPathError(msg)
    if target.is_symlink() or target.is_dir():
        msg = "the subtitle output must be a regular file name"
        raise MediaPathError(msg, detail=str(target))
    target = output_directory(target.parent, allowed_roots) / target.name

    encoder, muxer = formats
    argv = [
        tools.ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-y",
        *input_options(),
        "-i",
        file_url(path),
        "-map",
        f"0:{stream_index}",
        "-c:s",
        encoder,
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-f",
        muxer,
        file_url(target),
    ]
    return FfmpegCommand(argv=tuple(argv), source=path, output=target)


def build_subtitles_command(
    source: str | Path,
    analysis: MediaAnalysis,
    stream_indexes: Sequence[int],
    output_dir: str | Path,
    *,
    allowed_roots: Sequence[Path],
    max_file_bytes: int,
    tools: MediaTools | None = None,
) -> FfmpegCommand:
    """FFmpeg command that converts several text subtitle streams to WebVTT in one pass.

    Reading a file for its subtitles means reading all of it, so every
    stream is converted at once: ``output_dir/<index>.vtt`` per stream,
    with times on the file's own timeline made to start at 0 (as the HLS
    runs see it). ``output_dir`` must exist outside the library roots.
    FFmpeg stops writing an output once it has ``max_file_bytes``; the other
    outputs go on (Security SB-3). Picture subtitles raise
    :class:`MediaCommandError`.
    """
    tools = tools or MediaTools()
    if not stream_indexes or len(set(stream_indexes)) != len(stream_indexes):
        msg = "name each subtitle stream once"
        raise MediaCommandError(msg)
    if max_file_bytes <= 0:
        msg = "the size limit of a subtitle file must be positive"
        raise MediaCommandError(msg)
    for index in stream_indexes:
        subtitle = _subtitle_stream(analysis, index)
        if not subtitle.text_based:
            msg = f"{subtitle.codec} subtitles are pictures and cannot be converted to text"
            raise MediaCommandError(msg)

    path = resolve_media_file(source, allowed_roots)
    directory = output_directory(output_dir, allowed_roots)
    argv = [
        tools.ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-y",
        *input_options(),
        "-i",
        file_url(path),
    ]
    for index in stream_indexes:
        argv += [
            "-map",
            f"0:{index}",
            "-c:s",
            "webvtt",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-fs",
            str(max_file_bytes),
            "-f",
            "webvtt",
            file_url(directory / f"{index}.vtt"),
        ]
    return FfmpegCommand(
        argv=tuple(argv), source=path, output=directory / f"{stream_indexes[0]}.vtt"
    )


# --------------------------------------------------------------------------
# running


async def run_ffmpeg(command: FfmpegCommand, *, time_limit: float) -> ToolResult:
    """Run ``command`` to completion; raises :class:`TranscodeError` if FFmpeg fails.

    For short jobs (subtitle conversion, tests). Long transcodes belong to
    the transcode session manager, which also reads progress and stops
    FFmpeg when a session ends.
    """
    result = await run_tool(
        command.argv, time_limit=time_limit, env=command.env, pass_fds=command.pass_fds
    )
    if result.returncode != 0:
        lines = clean_stderr(result.stderr_text(), command.source, command.output.parent)
        msg = f"FFmpeg failed with exit status {result.returncode}"
        raise TranscodeError(msg, detail="\n".join(lines[-20:]) or None)
    return result


def _number(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _decimal(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None
