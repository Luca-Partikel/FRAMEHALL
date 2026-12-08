"""Audio fingerprints of the start and the end of an episode.

FFmpeg's ``chromaprint`` muxer turns audio into a sequence of 32-bit values,
one every :data:`SECONDS_PER_POINT` seconds; similar sound gives values that
differ in few bits. Episodes of a season that share an opening theme or end
credits share a run of such values, which :mod:`framehall.markers.compare`
finds. Fingerprints are computed and compared locally; nothing is sent to
AcoustID or any other service.

FFmpeg runs only in the worker (Media Engine rule: the API never starts
FFmpeg), with the Media Engine's protocol and demuxer whitelists, on a path
already checked by ``framehall.media.resolve_media_file``. Only one audio
stream is decoded (``-vn -sn -dn``), only the window that is needed is read
(input seeking with ``-ss`` and a ``-t`` limit), and the result comes back on
stdout: no temporary files.
"""

from __future__ import annotations

import array
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import structlog

from framehall.media import MediaToolError, MediaTools, MediaToolTimeoutError, run_tool
from framehall.media.tools import clean_stderr, file_url, input_options

log = structlog.get_logger(__name__)

SAMPLE_RATE: Final = 11025
SECONDS_PER_POINT: Final = 4096 / 3 / SAMPLE_RATE
"""Chromaprint's default algorithm: 4096-sample frames with 2/3 overlap at 11025 Hz."""
INTRO_WINDOW_FRACTION: Final = 0.25
MAX_INTRO_WINDOW_SECONDS: Final = 600.0
CREDITS_WINDOW_SECONDS: Final = 360.0
MIN_WINDOW_SECONDS: Final = 20.0
DEFAULT_TIME_LIMIT: Final = 180.0
_MAX_POINTS: Final = 20_000  # 41 minutes of audio; windows are at most 10


class FingerprintError(MediaToolError):
    """FFmpeg could not fingerprint the window (no audio, broken file, no chromaprint)."""

    code = "markers_fingerprint_failed"


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """Chromaprint values of one window; ``start_seconds`` is the window's start."""

    start_seconds: float
    points: tuple[int, ...]

    @property
    def end_seconds(self) -> float:
        return self.start_seconds + len(self.points) * SECONDS_PER_POINT

    def time_of(self, index: float) -> float:
        return self.start_seconds + index * SECONDS_PER_POINT

    def to_bytes(self) -> bytes:
        """Little-endian uint32 values, for storage."""
        values = array.array("I", self.points)
        if sys.byteorder == "big":
            values.byteswap()
        return values.tobytes()

    @classmethod
    def from_bytes(cls, start_seconds: float, data: bytes) -> Fingerprint:
        return cls(start_seconds, parse_raw_fingerprint(data))


def parse_raw_fingerprint(data: bytes) -> tuple[int, ...]:
    """Values from ``-fp_format raw`` output (native byte order; FRAMEHALL runs on
    little-endian x86-64 and arm64)."""
    if len(data) % 4:
        msg = "raw fingerprint length is not a multiple of 4"
        raise FingerprintError(msg)
    if len(data) // 4 > _MAX_POINTS:
        msg = "fingerprint is longer than any window"
        raise FingerprintError(msg)
    values = array.array("I")
    values.frombytes(data)
    if sys.byteorder == "big":
        values.byteswap()
    return tuple(values)


def intro_window(duration_seconds: float) -> tuple[float, float] | None:
    """Start and length of the window searched for an intro, or ``None`` if too short."""
    length = min(duration_seconds * INTRO_WINDOW_FRACTION, MAX_INTRO_WINDOW_SECONDS)
    return (0.0, length) if length >= MIN_WINDOW_SECONDS else None


def credits_window(duration_seconds: float) -> tuple[float, float] | None:
    """The last minutes, but never the intro window."""
    intro = intro_window(duration_seconds)
    earliest = intro[1] if intro is not None else 0.0
    start = max(earliest, duration_seconds - CREDITS_WINDOW_SECONDS)
    length = duration_seconds - start
    return (start, length) if length >= MIN_WINDOW_SECONDS else None


def fingerprint_command(
    tools: MediaTools, path: Path, *, start: float, duration: float, audio_index: int = 0
) -> list[str]:
    """FFmpeg arguments that print the raw fingerprint of one window to stdout."""
    if start < 0 or duration <= 0 or audio_index < 0:
        msg = "invalid fingerprint window"
        raise ValueError(msg)
    return [
        tools.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        *input_options(),
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        file_url(path),
        "-map",
        f"0:a:{audio_index}",
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-f",
        "chromaprint",
        "-fp_format",
        "raw",
        "pipe:1",
    ]


async def audio_fingerprint(
    tools: MediaTools,
    path: Path,
    *,
    start: float,
    duration: float,
    audio_index: int = 0,
    time_limit: float = DEFAULT_TIME_LIMIT,
) -> Fingerprint | None:
    """Fingerprint of ``[start, start + duration)``; ``None`` when it took too long.

    A time-out is not an error: files without a seek index (MPEG-TS, Matroska
    without cues) are read from the start, and such a file simply gets no
    detected markers. ``path`` must come from ``resolve_media_file``.
    """
    argv = fingerprint_command(tools, path, start=start, duration=duration, audio_index=audio_index)
    try:
        result = await run_tool(argv, time_limit=time_limit, max_stdout_bytes=_MAX_POINTS * 4)
    except MediaToolTimeoutError:
        log.info("markers_fingerprint_timeout", file=path.name, time_limit=time_limit)
        return None
    if result.returncode != 0:
        lines = clean_stderr(result.stderr_text(), path)
        msg = f"fingerprinting failed with exit status {result.returncode}"
        raise FingerprintError(msg, detail="\n".join(lines[-5:]))
    return Fingerprint(start, parse_raw_fingerprint(result.stdout))
