"""Media analysis with FFprobe.

:func:`analyze_file` validates the path against the library roots, runs
FFprobe with an argument list, a time limit and restricted protocols and
demuxers, and turns its JSON into a :class:`~framehall.media.models.MediaAnalysis`.
:func:`parse_probe_output` is the pure part and is tested on its own with
FFprobe output that cannot be produced by the test media generator (Dolby
Vision, HDR10+, rotation, damaged metadata).

Original files are only ever opened for reading, by FFprobe.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

import structlog

from framehall.media.errors import (
    MediaError,
    MediaProbeError,
    MediaToolOutputError,
    UnsupportedMediaError,
)
from framehall.media.languages import normalize_language
from framehall.media.models import (
    AudioStream,
    Chapter,
    ContentLightLevel,
    Disposition,
    DolbyVision,
    FrameRate,
    HdrFormat,
    MasteringDisplay,
    MediaAnalysis,
    MediaKind,
    OtherStream,
    SubtitleStream,
    VideoStream,
)
from framehall.media.paths import resolve_media_file
from framehall.media.tools import (
    DEMUXER_WHITELIST,
    PROTOCOL_WHITELIST,
    MediaTools,
    ToolResult,
    run_tool,
)

log = structlog.get_logger(__name__)

DEFAULT_PROBE_TIMEOUT = 60.0
MAX_WARNINGS = 20
MAX_TAGS = 100
MAX_TAG_LENGTH = 1000
_STDERR_LINE_LIMIT = 300

TEXT_SUBTITLE_CODECS = frozenset(
    {
        "subrip",
        "srt",
        "ass",
        "ssa",
        "webvtt",
        "mov_text",
        "text",
        "microdvd",
        "subviewer",
        "subviewer1",
        "sami",
        "realtext",
        "jacosub",
        "mpl2",
        "pjs",
        "vplayer",
        "stl",
        "ttml",
        "eia_608",
    }
)

_TRANSFER_HDR = {
    "smpte2084": HdrFormat.HDR10,
    "arib-std-b67": HdrFormat.HLG,
}
_HDR10_PLUS_SIDE_DATA = "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"
_DOVI_SIDE_DATA = "DOVI configuration record"
_MASTERING_SIDE_DATA = "Mastering display metadata"
_LIGHT_LEVEL_SIDE_DATA = "Content light level metadata"
_DISPLAY_MATRIX_SIDE_DATA = "Display Matrix"

_DISPOSITION_FIELDS = {
    "default": "default",
    "forced": "forced",
    "hearing_impaired": "hearing_impaired",
    "visual_impaired": "visual_impaired",
    "comment": "commentary",
    "original": "original",
    "dub": "dub",
    "captions": "captions",
    "descriptions": "descriptions",
    "attached_pic": "attached_picture",
}

# ISO BMFF major brands → container name. Unlisted brands are plain MP4.
_BRAND_CONTAINERS = {
    "qt": "mov",
    "m4v": "m4v",
    "m4vh": "m4v",
    "m4vp": "m4v",
    "m4a": "m4a",
    "m4b": "m4a",
    "m4p": "m4a",
}
_ISOBMFF_EXTENSIONS = {
    ".mov": "mov",
    ".qt": "mov",
    ".m4v": "m4v",
    ".m4a": "m4a",
    ".m4b": "m4a",
    ".3gp": "3gp",
    ".3g2": "3gp",
}
_INTERLACED_FIELD_ORDERS = frozenset({"tt", "bb", "tb", "bt"})
_SEXAGESIMAL = re.compile(r"^(\d+):([0-5]\d):([0-5]\d(?:\.\d+)?)$")
_HIGH_DEPTH_PIX_FMT = re.compile(r"(\d{1,2})(?:le|be)$")
_PACKED_HIGH_DEPTH_PIX_FMT = re.compile(r"^p0(\d{2})(?:le|be)?$")
_EIGHT_BIT_PIX_FMTS = frozenset(
    {"nv12", "nv16", "nv21", "nv24", "gray", "rgb24", "bgr24", "yuyv422", "uyvy422"}
)
_ADDRESS = re.compile(r" @ 0x[0-9a-f]+")

type Rotation = Literal[0, 90, 180, 270]
_ROTATIONS: tuple[Rotation, ...] = (0, 90, 180, 270)


# --------------------------------------------------------------------------
# public API


async def analyze_file(
    path: str | os.PathLike[str],
    *,
    allowed_roots: Sequence[Path],
    tools: MediaTools | None = None,
    time_limit: float = DEFAULT_PROBE_TIMEOUT,
) -> MediaAnalysis:
    """Analyse one media file inside the allowed library roots.

    Raises :class:`~framehall.media.errors.MediaPathError` (or its subclass
    ``MediaFileNotFoundError``) for paths that are not allowed,
    :class:`~framehall.media.errors.MediaToolError` subclasses when FFprobe is
    missing, too slow or misbehaves, :class:`MediaProbeError` when the file is
    corrupt or not media, and :class:`UnsupportedMediaError` when it is in a
    format FRAMEHALL does not accept or holds no playable stream.
    """
    tools = tools or MediaTools()
    real_path = resolve_media_file(path, allowed_roots)
    size_bytes = real_path.stat().st_size
    started = time.monotonic()

    result = await run_tool(probe_command(tools, real_path), time_limit=time_limit)
    data = _load_probe_json(result, real_path)

    frame_side_data: dict[int, list[Any]] = {}
    extra_warnings: list[str] = []
    hdr_stream = _first_pq_video_stream(data)
    if hdr_stream is not None:
        try:
            frame_side_data[hdr_stream] = await _probe_first_frame(
                tools, real_path, hdr_stream, time_limit=time_limit
            )
        except MediaError as exc:
            # The stream-level analysis is still valid; only HDR details are missing.
            log.warning("media_frame_probe_failed", path=str(real_path), error=str(exc))
            extra_warnings.append(f"HDR frame metadata could not be read: {exc.message}")

    analysis = parse_probe_output(
        data,
        size_bytes=size_bytes,
        file_name=real_path.name,
        frame_side_data=frame_side_data,
        extra_warnings=[*_stderr_warnings(result, real_path), *extra_warnings],
    )
    log.info(
        "media_analyzed",
        path=str(real_path),
        media_kind=analysis.media_kind.value,
        container=analysis.container,
        duration_seconds=analysis.duration_seconds,
        elapsed_ms=round((time.monotonic() - started) * 1000),
        warnings=len(analysis.warnings),
    )
    return analysis


def probe_command(tools: MediaTools, path: Path) -> list[str]:
    """FFprobe arguments for the stream, format and chapter analysis of ``path``."""
    return [
        tools.ffprobe,
        "-hide_banner",
        "-v",
        "error",
        *_input_restrictions(),
        "-print_format",
        "json",
        "-show_error",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        _file_url(path),
    ]


def frame_probe_command(tools: MediaTools, path: Path, stream_index: int) -> list[str]:
    """FFprobe arguments that read the side data of the first frame of one stream."""
    return [
        tools.ffprobe,
        "-hide_banner",
        "-v",
        "error",
        *_input_restrictions(),
        "-print_format",
        "json",
        "-select_streams",
        str(stream_index),
        "-read_intervals",
        "%+#1",
        "-show_entries",
        "frame=stream_index:frame_side_data_list",
        _file_url(path),
    ]


def parse_probe_output(
    data: Mapping[str, Any],
    *,
    size_bytes: int,
    file_name: str = "",
    frame_side_data: Mapping[int, Sequence[Any]] | None = None,
    extra_warnings: Sequence[str] = (),
) -> MediaAnalysis:
    """Build a :class:`MediaAnalysis` from FFprobe's JSON output.

    ``frame_side_data`` maps a stream index to the side data of its first
    frame (used for HDR static and dynamic metadata). Missing or malformed
    values become ``None``; they never raise. Raises
    :class:`UnsupportedMediaError` when the file holds no audio, video or
    subtitle stream.
    """
    warnings: list[str] = list(extra_warnings)
    raw_format = _mapping(data.get("format"))
    format_tags = _tags(raw_format.get("tags"))
    format_names = tuple(
        name.strip() for name in (_text(raw_format.get("format_name")) or "").split(",") if name
    )
    major_brand = _text(format_tags.get("major_brand"))
    frames = frame_side_data or {}

    video: list[VideoStream] = []
    pictures: list[VideoStream] = []
    audio: list[AudioStream] = []
    subtitles: list[SubtitleStream] = []
    other: list[OtherStream] = []
    for position, item in enumerate(_sequence(data.get("streams"))):
        raw = _mapping(item)
        index = _int(raw.get("index"))
        if index is None or index < 0:
            index = position
        codec_type = _text(raw.get("codec_type"))
        if codec_type == "video":
            stream = _video_stream(raw, index, frames.get(index, ()), warnings)
            (pictures if stream.disposition.attached_picture else video).append(stream)
        elif codec_type == "audio":
            audio.append(_audio_stream(raw, index, warnings))
        elif codec_type == "subtitle":
            subtitles.append(_subtitle_stream(raw, index, warnings))
        else:
            other.append(_other_stream(raw, index, codec_type))

    if video:
        media_kind = MediaKind.VIDEO
    elif audio:
        media_kind = MediaKind.AUDIO
    elif subtitles:
        media_kind = MediaKind.SUBTITLE
    else:
        msg = "the file contains no audio, video or subtitle stream"
        raise UnsupportedMediaError(msg)

    duration = _non_negative_float(raw_format.get("duration"))
    if duration is None and media_kind is not MediaKind.SUBTITLE:
        warnings.append("the duration is unknown")
    bitrate = _positive_int(raw_format.get("bit_rate"))
    if bitrate is None and duration:
        bitrate = round(size_bytes * 8 / duration)

    return MediaAnalysis(
        media_kind=media_kind,
        container=container_name(format_names, major_brand, Path(file_name).suffix),
        format_names=format_names,
        format_long_name=_text(raw_format.get("format_long_name")),
        major_brand=major_brand,
        duration_seconds=duration,
        start_time_seconds=_float(raw_format.get("start_time")),
        size_bytes=size_bytes,
        bitrate=bitrate,
        title=_text(format_tags.get("title")),
        tags=format_tags,
        video_streams=tuple(video),
        audio_streams=tuple(audio),
        subtitle_streams=tuple(subtitles),
        attached_pictures=tuple(pictures),
        other_streams=tuple(other),
        chapters=_chapters(data.get("chapters")),
        probe_score=_int(raw_format.get("probe_score")),
        warnings=tuple(warnings[:MAX_WARNINGS]),
    )


def container_name(format_names: Sequence[str], major_brand: str | None, suffix: str) -> str:
    """Normalised container name from the demuxer, the ISO BMFF brand and the extension.

    MP4-family files share one demuxer, so the brand decides between ``mp4``,
    ``m4v``, ``m4a`` and ``mov`` (the extension when there is no brand).
    Matroska and WebM also share one demuxer; ``.webm`` files are ``webm``.
    """
    names = [name.lower() for name in format_names]
    suffix = suffix.lower()
    if "mov" in names or "mp4" in names:
        brand = (major_brand or "").strip().lower()
        if brand:
            if brand.startswith(("3gp", "3g2")):
                return "3gp"
            return _BRAND_CONTAINERS.get(brand, "mp4")
        return _ISOBMFF_EXTENSIONS.get(suffix, "mp4")
    if "matroska" in names:
        return "webm" if suffix == ".webm" else "matroska"
    return names[0] if names else "unknown"


# --------------------------------------------------------------------------
# FFprobe invocation


def _input_restrictions() -> list[str]:
    return [
        "-protocol_whitelist",
        ",".join(PROTOCOL_WHITELIST),
        "-format_whitelist",
        ",".join(DEMUXER_WHITELIST),
    ]


def _file_url(path: Path) -> str:
    # The explicit protocol keeps names containing ':' from being read as URLs.
    return f"file:{path}"


def _load_probe_json(result: ToolResult, path: Path) -> dict[str, Any]:
    text = result.stdout.decode("utf-8", errors="replace")
    try:
        data = json.loads(text) if text.strip() else {}
    except json.JSONDecodeError as exc:
        msg = "FFprobe returned output that is not valid JSON"
        raise MediaToolOutputError(msg, detail=text[:500]) from exc
    if not isinstance(data, dict):
        msg = "FFprobe returned JSON that is not an object"
        raise MediaToolOutputError(msg, detail=text[:500])

    stderr = _clean_stderr(result.stderr_text(), path)
    if result.returncode != 0 or "error" in data:
        error = _mapping(data.get("error"))
        reason = _text(error.get("string")) or f"exit status {result.returncode}"
        detail = "\n".join(stderr[-20:]) or None
        if any("not on whitelist" in line for line in stderr):
            msg = "the file is in a format FRAMEHALL does not accept"
            raise UnsupportedMediaError(msg, detail=detail)
        msg = f"FFprobe could not read the file: {reason}"
        raise MediaProbeError(msg, detail=detail)
    if not isinstance(data.get("format"), dict):
        msg = "FFprobe returned no format information"
        raise MediaToolOutputError(msg, detail=text[:500])
    return data


async def _probe_first_frame(
    tools: MediaTools, path: Path, stream_index: int, *, time_limit: float
) -> list[Any]:
    result = await run_tool(frame_probe_command(tools, path, stream_index), time_limit=time_limit)
    if result.returncode != 0:
        msg = f"FFprobe exit status {result.returncode}"
        raise MediaProbeError(msg, detail="\n".join(_clean_stderr(result.stderr_text(), path)))
    try:
        data = json.loads(result.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        msg = "FFprobe frame output is not valid JSON"
        raise MediaToolOutputError(msg) from exc
    for frame in _sequence(_mapping(data).get("frames")):
        side_data = _sequence(_mapping(frame).get("side_data_list"))
        if side_data:
            return list(side_data)
    return []


def _first_pq_video_stream(data: Mapping[str, Any]) -> int | None:
    """Index of the first non-cover video stream signalling PQ (HDR10 or HDR10+)."""
    for item in _sequence(data.get("streams")):
        raw = _mapping(item)
        if _text(raw.get("codec_type")) != "video":
            continue
        if _mapping(raw.get("disposition")).get("attached_pic") == 1:
            continue
        if _text(raw.get("color_transfer")) == "smpte2084":
            return _int(raw.get("index"))
    return None


def _clean_stderr(text: str, path: Path) -> list[str]:
    lines = []
    for raw_line in text.splitlines():
        line = _ADDRESS.sub("", raw_line).replace(f"file:{path}", path.name)
        line = line.replace(str(path), path.name).strip()
        if line:
            lines.append(line[:_STDERR_LINE_LIMIT])
    return lines


def _stderr_warnings(result: ToolResult, path: Path) -> list[str]:
    """Errors FFprobe reported while still producing a result (damaged data)."""
    lines = _clean_stderr(result.stderr_text(), path)
    return [f"FFprobe: {line}" for line in lines[:10]]


# --------------------------------------------------------------------------
# streams


def _common(raw: Mapping[str, Any], index: int, warnings: list[str]) -> dict[str, Any]:
    tags = _tags(raw.get("tags"))
    codec = _text(raw.get("codec_name"))
    if codec is None:
        warnings.append(f"stream {index}: the codec could not be identified")
    return {
        "index": index,
        "codec": codec or "unknown",
        "codec_long_name": _text(raw.get("codec_long_name")),
        "codec_tag": _codec_tag(raw.get("codec_tag_string")),
        "profile": _text(raw.get("profile")),
        "language": normalize_language(tags.get("language")),
        "title": _text(tags.get("title")),
        "bitrate": _positive_int(raw.get("bit_rate"))
        or _positive_int(tags.get("bps"))
        or _positive_int(tags.get("bps-eng")),
        "duration_seconds": _non_negative_float(raw.get("duration"))
        or _sexagesimal(tags.get("duration"))
        or _sexagesimal(tags.get("duration-eng")),
        "disposition": _disposition(raw.get("disposition")),
    }


def _video_stream(
    raw: Mapping[str, Any],
    index: int,
    frame_side_data: Sequence[Any],
    warnings: list[str],
) -> VideoStream:
    side_data = [_mapping(item) for item in _sequence(raw.get("side_data_list"))]
    frame_data = [_mapping(item) for item in frame_side_data]
    transfer = _text(raw.get("color_transfer"))
    dolby_vision = _dolby_vision(side_data)
    hdr_format = _TRANSFER_HDR.get(transfer or "", HdrFormat.SDR)
    if hdr_format is HdrFormat.HDR10 and _find(frame_data + side_data, _HDR10_PLUS_SIDE_DATA):
        hdr_format = HdrFormat.HDR10_PLUS
    if dolby_vision is not None:
        hdr_format = HdrFormat.DOLBY_VISION

    pixel_format = _text(raw.get("pix_fmt"))
    field_order = _text(raw.get("field_order"))
    interlaced: bool | None = None
    if field_order in _INTERLACED_FIELD_ORDERS:
        interlaced = True
    elif field_order == "progressive":
        interlaced = False

    return VideoStream(
        **_common(raw, index, warnings),
        width=_positive_int(raw.get("width")),
        height=_positive_int(raw.get("height")),
        display_aspect_ratio=_aspect_ratio(raw.get("display_aspect_ratio")),
        sample_aspect_ratio=_aspect_ratio(raw.get("sample_aspect_ratio")),
        level=_level(raw.get("level")),
        pixel_format=pixel_format,
        bit_depth=(
            _positive_int(raw.get("bits_per_raw_sample")) or pixel_format_bit_depth(pixel_format)
        ),
        frame_rate=_frame_rate(raw.get("avg_frame_rate")) or _frame_rate(raw.get("r_frame_rate")),
        frame_count=_positive_int(raw.get("nb_frames")),
        interlaced=interlaced,
        field_order=field_order,
        color_range=_color_value(raw.get("color_range")),
        color_space=_color_value(raw.get("color_space")),
        color_primaries=_color_value(raw.get("color_primaries")),
        color_transfer=_color_value(transfer),
        hdr_format=hdr_format,
        dolby_vision=dolby_vision,
        mastering_display=_mastering_display(_find(side_data + frame_data, _MASTERING_SIDE_DATA)),
        content_light_level=_light_level(_find(side_data + frame_data, _LIGHT_LEVEL_SIDE_DATA)),
        rotation=_rotation(side_data, _tags(raw.get("tags"))),
    )


def _audio_stream(raw: Mapping[str, Any], index: int, warnings: list[str]) -> AudioStream:
    bit_depth = _positive_int(raw.get("bits_per_raw_sample")) or _positive_int(
        raw.get("bits_per_sample")
    )
    return AudioStream(
        **_common(raw, index, warnings),
        channels=_positive_int(raw.get("channels")),
        channel_layout=_text(raw.get("channel_layout")),
        sample_rate=_positive_int(raw.get("sample_rate")),
        bit_depth=bit_depth,
    )


def _subtitle_stream(raw: Mapping[str, Any], index: int, warnings: list[str]) -> SubtitleStream:
    common = _common(raw, index, warnings)
    return SubtitleStream(**common, text_based=common["codec"] in TEXT_SUBTITLE_CODECS)


def _other_stream(raw: Mapping[str, Any], index: int, codec_type: str | None) -> OtherStream:
    tags = _tags(raw.get("tags"))
    kind = codec_type if codec_type in ("attachment", "data") else "unknown"
    return OtherStream(
        index=index,
        kind=kind,
        codec=_text(raw.get("codec_name")) or "unknown",
        codec_long_name=_text(raw.get("codec_long_name")),
        language=normalize_language(tags.get("language")),
        title=_text(tags.get("title")),
        disposition=_disposition(raw.get("disposition")),
        filename=_text(tags.get("filename")),
        mimetype=_text(tags.get("mimetype")),
    )


def _chapters(value: Any) -> tuple[Chapter, ...]:
    chapters = []
    for position, item in enumerate(_sequence(value)):
        raw = _mapping(item)
        start = _float(raw.get("start_time"))
        end = _float(raw.get("end_time"))
        if start is None or end is None or end < start:
            continue
        chapters.append(
            Chapter(
                index=position,
                start_seconds=start,
                end_seconds=end,
                title=_text(_tags(raw.get("tags")).get("title")),
            )
        )
    return tuple(chapters)


# --------------------------------------------------------------------------
# HDR and side data


def _find(side_data: Sequence[Mapping[str, Any]], side_data_type: str) -> Mapping[str, Any] | None:
    for item in side_data:
        if item.get("side_data_type") == side_data_type:
            return item
    return None


def _dolby_vision(side_data: Sequence[Mapping[str, Any]]) -> DolbyVision | None:
    record = _find(side_data, _DOVI_SIDE_DATA)
    if record is None:
        return None
    profile = _int(record.get("dv_profile"))
    if profile is None or profile < 0:
        return None
    return DolbyVision(
        profile=profile,
        level=_int(record.get("dv_level")),
        rpu_present=_int(record.get("rpu_present_flag")) == 1,
        enhancement_layer_present=_int(record.get("el_present_flag")) == 1,
        base_layer_present=_int(record.get("bl_present_flag")) == 1,
        base_layer_compatibility_id=_int(record.get("dv_bl_signal_compatibility_id")),
    )


def _mastering_display(item: Mapping[str, Any] | None) -> MasteringDisplay | None:
    if item is None:
        return None
    return MasteringDisplay(
        red_x=_rational(item.get("red_x")),
        red_y=_rational(item.get("red_y")),
        green_x=_rational(item.get("green_x")),
        green_y=_rational(item.get("green_y")),
        blue_x=_rational(item.get("blue_x")),
        blue_y=_rational(item.get("blue_y")),
        white_point_x=_rational(item.get("white_point_x")),
        white_point_y=_rational(item.get("white_point_y")),
        min_luminance=_rational(item.get("min_luminance")),
        max_luminance=_rational(item.get("max_luminance")),
    )


def _light_level(item: Mapping[str, Any] | None) -> ContentLightLevel | None:
    if item is None:
        return None
    return ContentLightLevel(
        max_content=_int(item.get("max_content")),
        max_average=_int(item.get("max_average")),
    )


def _rotation(side_data: Sequence[Mapping[str, Any]], tags: Mapping[str, str]) -> Rotation:
    """Clockwise display rotation in degrees (0, 90, 180 or 270).

    FFprobe reports the display matrix angle counter-clockwise; the legacy
    ``rotate`` tag is already clockwise.
    """
    matrix = _find(side_data, _DISPLAY_MATRIX_SIDE_DATA)
    clockwise: float | None = None
    if matrix is not None and (angle := _float(matrix.get("rotation"))) is not None:
        clockwise = -angle
    elif (tag := _float(tags.get("rotate"))) is not None:
        clockwise = tag
    if clockwise is None:
        return 0
    return _ROTATIONS[round(clockwise / 90) % 4]


def pixel_format_bit_depth(pixel_format: str | None) -> int | None:
    """Bits per colour component implied by an FFmpeg pixel format name."""
    if not pixel_format:
        return None
    if match := _PACKED_HIGH_DEPTH_PIX_FMT.match(pixel_format):
        return int(match.group(1))
    if match := _HIGH_DEPTH_PIX_FMT.search(pixel_format):
        depth = int(match.group(1))
        return depth if 9 <= depth <= 16 else None
    if pixel_format.endswith("p") or pixel_format in _EIGHT_BIT_PIX_FMTS:
        return 8
    return None


# --------------------------------------------------------------------------
# value helpers: FFprobe reports most numbers as strings and uses "N/A",
# "unknown", "0/0" and missing keys for unknown values.


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _sequence(value: Any) -> Sequence[Any]:
    return value if isinstance(value, list | tuple) else ()


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text: str = value.strip()
    if not text or text in {"N/A", "unknown"}:
        return None
    return text[:MAX_TAG_LENGTH]


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else None
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _positive_int(value: Any) -> int | None:
    number = _int(value)
    return number if number is not None and number > 0 else None


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _non_negative_float(value: Any) -> float | None:
    number = _float(value)
    return number if number is not None and number >= 0 else None


def _rational(value: Any) -> float | None:
    """``"34000/50000"`` → 0.68; plain numbers are accepted as well."""
    if isinstance(value, str) and "/" in value:
        numerator, _, denominator = value.partition("/")
        top, bottom = _int(numerator), _int(denominator)
        if top is None or not bottom:
            return None
        return top / bottom
    return _float(value)


def _frame_rate(value: Any) -> FrameRate | None:
    if not isinstance(value, str) or "/" not in value:
        return None
    numerator, _, denominator = value.partition("/")
    top, bottom = _int(numerator), _int(denominator)
    if top is None or bottom is None or top <= 0 or bottom <= 0:
        return None
    reduced = Fraction(top, bottom)
    return FrameRate(numerator=reduced.numerator, denominator=reduced.denominator)


def _aspect_ratio(value: Any) -> str | None:
    text = _text(value)
    if text is None or text.startswith("0:"):
        return None
    return text


def _level(value: Any) -> int | None:
    level = _int(value)
    return level if level is not None and level > 0 else None


def _color_value(value: Any) -> str | None:
    text = _text(value)
    return None if text in {"unspecified", "reserved"} else text


def _codec_tag(value: Any) -> str | None:
    """Printable four-character codes only; FFprobe writes ``[0][0][0][0]`` otherwise."""
    text = _text(value)
    if text is None or "[" in text or len(text) != 4 or not text.isprintable():
        return None
    return text


def _sexagesimal(value: Any) -> float | None:
    """Matroska ``DURATION`` tags look like ``01:23:45.678000000``."""
    if not isinstance(value, str):
        return None
    match = _SEXAGESIMAL.match(value.strip())
    if match is None:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _disposition(value: Any) -> Disposition:
    raw = _mapping(value)
    flags = {field: _int(raw.get(key)) == 1 for key, field in _DISPOSITION_FIELDS.items()}
    return Disposition(**flags)


def _tags(value: Any) -> dict[str, str]:
    """Tags with lower-case keys; non-text values and oversized maps are cut."""
    tags: dict[str, str] = {}
    for key, item in _mapping(value).items():
        if len(tags) >= MAX_TAGS:
            break
        if isinstance(key, str) and isinstance(item, str):
            tags[key.lower()[:100]] = item[:MAX_TAG_LENGTH]
    return tags
