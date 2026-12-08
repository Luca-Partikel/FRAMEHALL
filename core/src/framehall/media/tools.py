"""Locating and running FFmpeg and FFprobe.

Tools are always started with an argument list, never through a shell, with
stdin closed, a time limit and a cap on the output that is kept in memory. A
tool that runs too long, or whose caller is cancelled, is killed and reaped
before the error propagates, so no FFmpeg process outlives its request or job.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import structlog

from framehall.media.errors import (
    MediaToolError,
    MediaToolNotFoundError,
    MediaToolOutputError,
    MediaToolTimeoutError,
)

log = structlog.get_logger(__name__)

DEFAULT_MAX_STDOUT_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_STDERR_BYTES = 64 * 1024
_READ_CHUNK = 64 * 1024
_VERSION_PATTERN = re.compile(r"^\S+ version (\S+)")
_ADDRESS = re.compile(r" @ 0x[0-9a-f]+")
_STDERR_LINE_LIMIT = 300

# Only local files may be opened. This stops playlists or reference files
# inside a library from making FFmpeg fetch network URLs.
PROTOCOL_WHITELIST = ("file",)

# Demuxers FRAMEHALL accepts as input. Anything else (HLS and DASH playlists,
# concat lists, image sequences, lavfi graphs, raw TTY text, devices) is
# rejected before FFmpeg parses it. Entries match any name of a demuxer, so
# "mov" covers "mov,mp4,m4a,3gp,3g2,mj2" and "matroska" covers "matroska,webm".
DEMUXER_WHITELIST = (
    # video containers
    "mov",
    "matroska",
    "avi",
    "mpegts",
    "mpeg",
    "flv",
    "asf",
    "ogg",
    "nut",
    "rm",
    "mxf",
    "wtv",
    "dv",
    "ivf",
    # audio formats
    "mp3",
    "flac",
    "wav",
    "w64",
    "aiff",
    "aac",
    "ac3",
    "eac3",
    "dts",
    "dtshd",
    "truehd",
    "mlp",
    "ape",
    "wv",
    "dsf",
    "tta",
    "tak",
    "mpc",
    "mpc8",
    "caf",
    "amr",
    "au",
    "loas",
    # subtitle formats
    "srt",
    "webvtt",
    "ass",
    "subviewer",
    "subviewer1",
    "microdvd",
    "sami",
    "vobsub",
    "sup",
    "lrc",
    "mpl2",
    "pjs",
    "realtext",
    "stl",
    "vplayer",
)


@dataclass(frozen=True, slots=True)
class MediaTools:
    """Executables used by the media engine.

    Values are paths or command names looked up on ``PATH`` when the tool is
    started. Use :meth:`discover` to resolve and check them up front.
    """

    ffprobe: str = "ffprobe"
    ffmpeg: str = "ffmpeg"
    # Runs download copies with a lower CPU priority (POSIX ``nice``).
    nice: str = "nice"

    @classmethod
    def discover(cls, *, ffprobe: str | None = None, ffmpeg: str | None = None) -> MediaTools:
        """Resolve both tools to absolute paths; raise if either is missing."""
        return cls(
            ffprobe=_resolve_executable(ffprobe or "ffprobe"),
            ffmpeg=_resolve_executable(ffmpeg or "ffmpeg"),
        )


def _resolve_executable(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        msg = f"media tool not found or not executable: {name}"
        raise MediaToolNotFoundError(msg)
    return str(Path(found).resolve())


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Exit status and captured output of a finished tool."""

    returncode: int
    stdout: bytes
    stderr: bytes
    stderr_truncated: bool
    elapsed_seconds: float

    def stderr_text(self) -> str:
        return self.stderr.decode("utf-8", errors="replace")


async def _read_stdout(stream: asyncio.StreamReader, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while chunk := await stream.read(_READ_CHUNK):
        total += len(chunk)
        if total > limit:
            msg = f"tool output exceeds {limit} bytes"
            raise MediaToolOutputError(msg)
        chunks.append(chunk)
    return b"".join(chunks)


async def read_stderr(stream: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    """Keep the first ``limit`` bytes and drain the rest so the tool never blocks."""
    chunks: list[bytes] = []
    kept = 0
    truncated = False
    while chunk := await stream.read(_READ_CHUNK):
        if kept < limit:
            part = chunk[: limit - kept]
            chunks.append(part)
            kept += len(part)
            truncated = truncated or len(part) < len(chunk)
        else:
            truncated = True
    return b"".join(chunks), truncated


async def stop_process(process: asyncio.subprocess.Process) -> None:
    """Kill a tool started by this module (if it still runs) and reap it."""
    if process.returncode is None:
        # The process may exit between the check and kill(); that is the goal anyway.
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()


async def run_tool(
    argv: Sequence[str],
    *,
    time_limit: float,
    max_stdout_bytes: int = DEFAULT_MAX_STDOUT_BYTES,
    max_stderr_bytes: int = DEFAULT_MAX_STDERR_BYTES,
    env: Mapping[str, str] | None = None,
    pass_fds: Sequence[int] = (),
) -> ToolResult:
    """Run ``argv`` without a shell and return its exit status and output.

    Raises :class:`MediaToolNotFoundError` when the executable cannot be
    started, :class:`MediaToolTimeoutError` when it runs longer than
    ``time_limit`` seconds and :class:`MediaToolOutputError` when stdout grows
    beyond ``max_stdout_bytes``. A non-zero exit status is returned, not
    raised: callers decide what it means. ``env`` adds variables to the
    inherited environment; the tool inherits the descriptors ``pass_fds``
    under the same numbers, and no others.
    """
    if not argv:
        msg = "empty command"
        raise ValueError(msg)
    if time_limit <= 0:
        msg = "time_limit must be positive"
        raise ValueError(msg)

    started = time.monotonic()
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            env={**os.environ, **(env or {}), "AV_LOG_FORCE_NOCOLOR": "1"},
            pass_fds=tuple(pass_fds),
        )
    except (FileNotFoundError, PermissionError, NotADirectoryError) as exc:
        msg = f"media tool cannot be started: {argv[0]}"
        raise MediaToolNotFoundError(msg) from exc
    except OSError as exc:
        msg = f"media tool cannot be started: {argv[0]}: {exc.strerror or exc}"
        raise MediaToolError(msg) from exc

    if process.stdout is None or process.stderr is None:  # pragma: no cover - PIPE always set
        await stop_process(process)
        msg = "media tool output pipes are not available"
        raise MediaToolError(msg)
    try:
        async with asyncio.timeout(time_limit):
            stdout, (stderr, stderr_truncated), returncode = await asyncio.gather(
                _read_stdout(process.stdout, max_stdout_bytes),
                read_stderr(process.stderr, max_stderr_bytes),
                process.wait(),
            )
    except TimeoutError as exc:
        await stop_process(process)
        msg = f"{Path(argv[0]).name} did not finish within {time_limit:g} seconds"
        raise MediaToolTimeoutError(msg) from exc
    finally:
        # Covers cancellation and output errors: never leave the tool running.
        await stop_process(process)

    elapsed = time.monotonic() - started
    log.debug(
        "media_tool_finished",
        tool=Path(argv[0]).name,
        returncode=returncode,
        elapsed_ms=round(elapsed * 1000),
    )
    return ToolResult(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        stderr_truncated=stderr_truncated,
        elapsed_seconds=elapsed,
    )


def parse_version(output: str) -> str | None:
    """Version string from the first line of ``ffmpeg -version`` style output."""
    first_line = output.strip().splitlines()[0] if output.strip() else ""
    match = _VERSION_PATTERN.match(first_line)
    return match.group(1) if match else None


async def tool_version(executable: str, *, time_limit: float = 10.0) -> str:
    """Version of an FFmpeg tool, for diagnostics (for example ``6.1.1``)."""
    result = await run_tool([executable, "-hide_banner", "-version"], time_limit=time_limit)
    text = result.stdout.decode("utf-8", errors="replace")
    version = parse_version(text) if result.returncode == 0 else None
    if version is None:
        msg = f"cannot determine the version of {Path(executable).name}"
        raise MediaToolOutputError(msg, detail=(text or result.stderr_text())[:500])
    return version


def input_options() -> list[str]:
    """Options placed before ``-i`` that restrict what FFmpeg and FFprobe may open."""
    return [
        "-protocol_whitelist",
        ",".join(PROTOCOL_WHITELIST),
        "-format_whitelist",
        ",".join(DEMUXER_WHITELIST),
    ]


def file_url(path: Path) -> str:
    """``path`` as an FFmpeg input or output name that is always read as a local file."""
    # The explicit protocol keeps names containing ':' from being read as URLs.
    return f"file:{path}"


def clean_stderr(text: str, *paths: Path) -> list[str]:
    """Non-empty stderr lines without memory addresses and with paths cut to file names."""
    lines = []
    for raw_line in text.splitlines():
        line = _ADDRESS.sub("", raw_line)
        for path in paths:
            line = line.replace(file_url(path), path.name).replace(str(path), path.name)
        line = line.strip()
        if line:
            lines.append(line[:_STDERR_LINE_LIMIT])
    return lines
