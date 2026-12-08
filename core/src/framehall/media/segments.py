"""Where HLS segments start (groundwork for the streaming sessions, M7 and M8).

A player loads the full-length playlist of a stream before FFmpeg has written
it, and seeking far ahead restarts FFmpeg at a later segment. Both need every
segment's start time in advance, and the times must match what FFmpeg writes.

- **Transcodes** force a keyframe on every segment boundary, so every segment
  is exactly ``segment_seconds`` long and only the last is shorter:
  :func:`fixed_segment_plan`.
- **Copied video** can only be cut at the source's own keyframes.
  :func:`read_keyframes` reads them once with FFprobe (this reads the whole
  file, so it belongs in the analysis job, not in a playback request), and
  :func:`keyframe_segment_plan` applies the rule of FFmpeg's HLS muxer to
  them.
"""

from __future__ import annotations

import bisect
import itertools
import json
import math
import os
from collections.abc import Sequence
from pathlib import Path

import structlog
from pydantic import BaseModel, ConfigDict, Field, model_validator

from framehall.media.errors import MediaProbeError, MediaToolOutputError
from framehall.media.paths import resolve_media_file
from framehall.media.tools import MediaTools, clean_stderr, file_url, input_options, run_tool

__all__ = [
    "DEFAULT_KEYFRAME_TIMEOUT",
    "KeyframeIndex",
    "SegmentPlan",
    "fixed_segment_plan",
    "keyframe_segment_plan",
    "read_keyframes",
]

log = structlog.get_logger(__name__)

DEFAULT_KEYFRAME_TIMEOUT = 1800.0
"""Seconds. Reading the keyframes reads the whole file (about 4 minutes for 30 GB at 125 MB/s)."""

# One CSV line per packet of the video stream, about 16 bytes: 64 MiB covers
# more than 10 hours at 60 frames per second.
_KEYFRAME_OUTPUT_LIMIT = 64 * 1024 * 1024
# FFprobe prints times with six decimals; FFmpeg compares exact timestamps.
_TIME_TOLERANCE = 1e-6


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
    """Segments of copied video, cut where FFmpeg's HLS muxer cuts them.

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
) -> KeyframeIndex:
    """Read the keyframe times of one video stream (and the start of every stream).

    Raises the path and tool errors of :func:`analyze_file`, and
    :class:`MediaProbeError` when FFprobe fails or the stream has no
    keyframe with a timestamp.
    """
    tools = tools or MediaTools()
    real_path = resolve_media_file(path, allowed_roots)

    starts = await run_tool(
        [
            tools.ffprobe,
            "-hide_banner",
            "-loglevel",
            "error",
            *input_options(),
            "-show_entries",
            "stream=index,start_time",
            "-of",
            "json",
            file_url(real_path),
        ],
        time_limit=min(time_limit, 60.0),
    )
    _check(starts.returncode, starts.stderr_text(), real_path)
    try:
        streams = json.loads(starts.stdout.decode("utf-8", errors="replace")).get("streams", [])
        stream_starts = {
            int(item["index"]): float(item["start_time"])
            for item in streams
            if _is_number(item.get("start_time"))
        }
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        msg = "FFprobe returned unexpected stream information"
        raise MediaToolOutputError(msg) from exc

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
    times = sorted(set(_keyframe_times(packets.stdout.decode("ascii", errors="replace"))))
    if not times:
        msg = f"stream {stream_index} has no keyframes with a timestamp"
        raise MediaProbeError(msg)
    log.info(
        "media_keyframes_read",
        path=str(real_path),
        stream_index=stream_index,
        keyframes=len(times),
        elapsed_ms=round((starts.elapsed_seconds + packets.elapsed_seconds) * 1000),
    )
    return KeyframeIndex(stream_index=stream_index, times=tuple(times), stream_starts=stream_starts)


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
