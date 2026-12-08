"""Where HLS segments start (groundwork for the streaming sessions, M7 and M8).

A player loads the full-length playlist of a stream before FFmpeg has written
it, and seeking far ahead restarts FFmpeg at a later segment. Both need every
segment's start time in advance, and the times must match what FFmpeg writes.

- **Transcodes** force a keyframe on every segment boundary, so every segment
  is exactly ``segment_seconds`` long and only the last is shorter:
  :func:`fixed_segment_plan`.
- **Copied video** can only be cut at the source's own keyframes.
  :func:`read_keyframes` takes them from the container index (MP4 sample
  tables, Matroska Cues) and checks a few packet windows against it with
  FFprobe; without a usable index it reads every packet, which takes minutes
  for a large file and belongs in a background job, never in a playback
  request. :func:`keyframe_segment_plan` applies the rule of FFmpeg's HLS
  muxer to the keyframes. Copy runs write one piece per keyframe and a
  segment is served as its pieces joined (:mod:`framehall.media.layout`).
"""

from __future__ import annotations

import asyncio
import bisect
import itertools
import json
import math
import os
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import structlog
from pydantic import BaseModel, ConfigDict, Field, model_validator

from framehall.media.containers import index_format, index_keyframe_times
from framehall.media.errors import MediaError, MediaProbeError, MediaToolOutputError
from framehall.media.files import open_media_file, pin_roots
from framehall.media.paths import resolve_media_file
from framehall.media.tools import MediaTools, clean_stderr, file_url, input_options, run_tool

__all__ = [
    "DEFAULT_KEYFRAME_TIMEOUT",
    "KeyframeIndex",
    "KeyframeSource",
    "SegmentPlan",
    "fixed_segment_plan",
    "keyframe_segment_plan",
    "read_keyframes",
]

log = structlog.get_logger(__name__)

DEFAULT_KEYFRAME_TIMEOUT = 1800.0
"""Seconds. Reading every packet reads the whole file (about 4 minutes for 30 GB at 125 MB/s)."""

# One CSV line per packet of the video stream, about 16 bytes: 64 MiB covers
# more than 10 hours at 60 frames per second.
_KEYFRAME_OUTPUT_LIMIT = 64 * 1024 * 1024
# FFprobe prints times with six decimals; FFmpeg compares exact timestamps.
_TIME_TOLERANCE = 1e-6
# Index times and FFprobe's may differ in the last printed digit.
_CHECK_TOLERANCE = 2e-6
# Packet windows that check a container index: how many, how long.
_CHECK_WINDOWS = 3
_CHECK_MIN_SECONDS = 6.0
_CHECK_MAX_SECONDS = 40.0
# Packets near the end of a window may be missing (read in decoding order).
_CHECK_TAIL_SECONDS = 1.0
_CHECK_TIMEOUT = 120.0


class KeyframeSource(StrEnum):
    """Where the keyframe times of a :class:`KeyframeIndex` come from."""

    INDEX = "index"
    """The container's own index, checked against packet windows."""
    PACKETS = "packets"
    """Every packet of the stream, read with FFprobe."""


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class KeyframeIndex(_Model):
    """Keyframes of one video stream, on the file's own timeline."""

    stream_index: int = Field(ge=0)
    times: tuple[float, ...] = Field(
        min_length=1, description="Presentation times of the keyframes in seconds, ascending"
    )
    stream_starts: dict[int, float] = Field(
        default_factory=dict,
        description="First timestamp of every stream of the file, by stream index",
    )
    source: KeyframeSource = KeyframeSource.PACKETS

    @model_validator(mode="after")
    def _ascending(self) -> KeyframeIndex:
        if any(later <= earlier for earlier, later in itertools.pairwise(self.times)):
            msg = "keyframe times must be strictly ascending"
            raise ValueError(msg)
        return self


class SegmentPlan(_Model):
    """Start times of all segments of one HLS stream."""

    segment_seconds: int = Field(ge=1, le=30)
    starts: tuple[float, ...] = Field(min_length=1, description="Seconds, ascending")
    end: float = Field(description="End of the last segment in seconds")

    @model_validator(mode="after")
    def _ordered(self) -> SegmentPlan:
        bounds = (*self.starts, self.end)
        if any(later <= earlier for earlier, later in itertools.pairwise(bounds)):
            msg = "segment starts must be ascending and before the end"
            raise ValueError(msg)
        return self

    @property
    def count(self) -> int:
        return len(self.starts)

    @property
    def durations(self) -> tuple[float, ...]:
        bounds = (*self.starts, self.end)
        return tuple(later - earlier for earlier, later in itertools.pairwise(bounds))

    @property
    def target_duration(self) -> int:
        """``EXT-X-TARGETDURATION``: no segment may be longer, rounded."""
        return max(1, math.ceil(max(self.durations) - _TIME_TOLERANCE))

    def segment_at(self, seconds: float) -> int:
        """The segment that plays at ``seconds`` (the first or last one outside the plan)."""
        index = bisect.bisect_right(self.starts, seconds + _TIME_TOLERANCE) - 1
        return min(max(index, 0), self.count - 1)


def fixed_segment_plan(duration: float, segment_seconds: int) -> SegmentPlan:
    """Segments of a transcode: ``segment_seconds`` each from 0, the last one shorter."""
    if not math.isfinite(duration) or duration <= 0:
        msg = "the duration must be positive"
        raise ValueError(msg)
    count = max(1, math.ceil(duration / segment_seconds - _TIME_TOLERANCE))
    starts = tuple(float(number * segment_seconds) for number in range(count))
    return SegmentPlan(segment_seconds=segment_seconds, starts=starts, end=duration)


def keyframe_segment_plan(
    keyframes: KeyframeIndex,
    *,
    end: float,
    segment_seconds: int,
    with_streams: Sequence[int] = (),
) -> SegmentPlan:
    """Segments of copied video, with boundaries where FFmpeg's HLS muxer would cut.

    The muxer starts a new segment at the first keyframe whose distance from
    the start of the output reaches the next multiple of the target length,
    and counts multiples per segment written: after a long GOP the next
    keyframe ends a segment at once. The start of the output is the first
    packet of any output stream, so ``with_streams`` names the other streams
    copied or encoded along with the video (usually the audio stream), whose
    earlier start moves the boundaries. ``end`` is the end of the stream (the
    file's duration).
    """
    first = keyframes.times[0]
    others = [keyframes.stream_starts.get(index) for index in with_streams]
    origin = min([first, *(start for start in others if start is not None)])
    starts = [first]
    number = 1
    for time in keyframes.times[1:]:
        if time >= end - _TIME_TOLERANCE:
            break
        if time - origin >= number * segment_seconds - _TIME_TOLERANCE:
            starts.append(time)
            number += 1
    return SegmentPlan(segment_seconds=segment_seconds, starts=tuple(starts), end=end)


async def read_keyframes(
    path: str | os.PathLike[str],
    stream_index: int,
    *,
    allowed_roots: Sequence[Path],
    tools: MediaTools | None = None,
    time_limit: float = DEFAULT_KEYFRAME_TIMEOUT,
    use_index: bool = True,
) -> KeyframeIndex:
    """Read the keyframe times of one video stream (and the start of every stream).

    With ``use_index`` the container's index is tried first (fast); the full
    packet scan runs when the file has none or the check against packet
    windows finds a difference. Raises the path and tool errors of
    :func:`analyze_file`, and :class:`MediaProbeError` when FFprobe fails or
    the stream has no keyframe with a timestamp.
    """
    tools = tools or MediaTools()
    real_path = resolve_media_file(path, allowed_roots)
    streams = await _read_streams(real_path, tools, min(time_limit, 60.0))
    stream_starts = {
        item.index: item.start_time for item in streams.items if item.start_time is not None
    }

    if use_index:
        times = await _index_times(real_path, allowed_roots, streams, stream_index)
        if times is not None:
            checked = await _matches_packets(
                real_path, stream_index, times, tools, min(time_limit, _CHECK_TIMEOUT)
            )
            if checked:
                log.info(
                    "media_keyframes_read",
                    path=str(real_path),
                    stream_index=stream_index,
                    keyframes=len(times),
                    source=KeyframeSource.INDEX.value,
                )
                return KeyframeIndex(
                    stream_index=stream_index,
                    times=times,
                    stream_starts=stream_starts,
                    source=KeyframeSource.INDEX,
                )
            log.warning(
                "media_keyframe_index_mismatch", path=str(real_path), stream_index=stream_index
            )

    packets = await run_tool(
        [
            tools.ffprobe,
            "-hide_banner",
            "-loglevel",
            "error",
            *input_options(),
            "-select_streams",
            str(stream_index),
            "-show_entries",
            "packet=pts_time,flags",
            "-of",
            "csv=p=0",
            file_url(real_path),
        ],
        time_limit=time_limit,
        max_stdout_bytes=_KEYFRAME_OUTPUT_LIMIT,
    )
    _check(packets.returncode, packets.stderr_text(), real_path)
    keyframes = sorted(set(_keyframe_times(packets.stdout.decode("ascii", errors="replace"))))
    if not keyframes:
        msg = f"stream {stream_index} has no keyframes with a timestamp"
        raise MediaProbeError(msg)
    log.info(
        "media_keyframes_read",
        path=str(real_path),
        stream_index=stream_index,
        keyframes=len(keyframes),
        source=KeyframeSource.PACKETS.value,
        elapsed_ms=round(packets.elapsed_seconds * 1000),
    )
    return KeyframeIndex(
        stream_index=stream_index, times=tuple(keyframes), stream_starts=stream_starts
    )


@dataclass(frozen=True, slots=True)
class _StreamInfo:
    index: int
    codec_type: str | None
    id: str | None
    start_time: float | None


@dataclass(frozen=True, slots=True)
class _Streams:
    format_name: str
    items: tuple[_StreamInfo, ...]


async def _read_streams(path: Path, tools: MediaTools, time_limit: float) -> _Streams:
    result = await run_tool(
        [
            tools.ffprobe,
            "-hide_banner",
            "-loglevel",
            "error",
            *input_options(),
            "-show_entries",
            "stream=index,id,codec_type,start_time:format=format_name",
            "-of",
            "json",
            file_url(path),
        ],
        time_limit=time_limit,
    )
    _check(result.returncode, result.stderr_text(), path)
    try:
        data = json.loads(result.stdout.decode("utf-8", errors="replace"))
        items = tuple(
            _StreamInfo(
                index=int(item["index"]),
                codec_type=item.get("codec_type"),
                id=item.get("id"),
                start_time=float(item["start_time"])
                if _is_number(item.get("start_time"))
                else None,
            )
            for item in data.get("streams", [])
        )
        format_name = str(data.get("format", {}).get("format_name", ""))
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        msg = "FFprobe returned unexpected stream information"
        raise MediaToolOutputError(msg) from exc
    return _Streams(format_name=format_name, items=items)


async def _index_times(
    path: Path, allowed_roots: Sequence[Path], streams: _Streams, stream_index: int
) -> tuple[float, ...] | None:
    container = index_format(streams.format_name)
    stream = next((item for item in streams.items if item.index == stream_index), None)
    if container is None or stream is None or stream.codec_type != "video":
        return None

    def read() -> tuple[float, ...] | None:
        # Pinned now: the FFprobe calls of this read open the path by name.
        with open_media_file(path, pin_roots(allowed_roots)) as file:
            return index_keyframe_times(
                file.fd,
                file.size,
                container=container,
                stream_index=stream_index,
                stream_id=stream.id,
            )

    try:
        return await asyncio.to_thread(read)
    except MediaError:
        return None


async def _matches_packets(
    path: Path,
    stream_index: int,
    times: tuple[float, ...],
    tools: MediaTools,
    time_limit: float,
) -> bool:
    """Whether FFprobe finds exactly the indexed keyframes in a few packet windows.

    The windows start at the beginning and at indexed keyframes spread over
    the file; each is a few GOPs long. Sparse Matroska Cues, a wrong track or
    a timestamp offset show up as a difference.
    """
    gaps = [later - earlier for earlier, later in itertools.pairwise(times)]
    typical = statistics.median(gaps) if gaps else _CHECK_MIN_SECONDS
    length = min(_CHECK_MAX_SECONDS, max(_CHECK_MIN_SECONDS, 3 * typical))
    starts: list[float | None] = [None]
    for number in range(1, _CHECK_WINDOWS):
        position = times[len(times) * number // _CHECK_WINDOWS]
        if position > times[0]:
            starts.append(position)
    for start in dict.fromkeys(starts):
        interval = f"%+{length:.3f}" if start is None else f"{start:.6f}%+{length:.3f}"
        result = await run_tool(
            [
                tools.ffprobe,
                "-hide_banner",
                "-loglevel",
                "error",
                *input_options(),
                "-read_intervals",
                interval,
                "-select_streams",
                str(stream_index),
                "-show_entries",
                "packet=pts_time,flags",
                "-of",
                "csv=p=0",
                file_url(path),
            ],
            time_limit=time_limit,
            max_stdout_bytes=_KEYFRAME_OUTPUT_LIMIT,
        )
        _check(result.returncode, result.stderr_text(), path)
        output = result.stdout.decode("ascii", errors="replace")
        packet_times = _packet_times(output)
        if not packet_times:
            return False
        low = min(packet_times)
        last = max(packet_times)
        requested_end = (low if start is None else start) + length
        # A window cut by its length may miss keyframes decoded after its
        # last packet; one that reached the end of the file misses nothing.
        high = last - _CHECK_TAIL_SECONDS if last >= requested_end - _CHECK_TAIL_SECONDS else last
        seen = sorted(set(_keyframe_times(output)))
        seen = [time for time in seen if time <= high]
        expected = [time for time in times if low - _CHECK_TOLERANCE <= time <= high]
        if not seen or len(seen) != len(expected):
            return False
        if any(abs(a - b) > _CHECK_TOLERANCE for a, b in zip(seen, expected, strict=True)):
            return False
    return True


def _packet_times(output: str) -> list[float]:
    times = []
    for line in output.splitlines():
        time, _, flags = line.strip().partition(",")
        if "D" not in flags and _is_number(time):
            times.append(float(time))
    return times


def _keyframe_times(output: str) -> list[float]:
    times = []
    for line in output.splitlines():
        time, _, flags = line.strip().partition(",")
        # K: keyframe; D: packet to be discarded (decoder preroll).
        if flags.startswith("K") and "D" not in flags and _is_number(time):
            times.append(float(time))
    return times


def _check(returncode: int, stderr: str, path: Path) -> None:
    if returncode != 0:
        lines = clean_stderr(stderr, path)
        msg = f"FFprobe could not read the file: exit status {returncode}"
        raise MediaProbeError(msg, detail="\n".join(lines[-20:]) or None)


def _is_number(value: object) -> bool:
    if not isinstance(value, str | int | float) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except ValueError:
        return False
