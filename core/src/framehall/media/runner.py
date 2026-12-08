"""One FFmpeg run of an HLS stream, from start to end (transcode worker, M8).

The ``media.stream`` job calls :func:`run_stream` for a playback session:
it creates the run in the stream's :class:`~framehall.media.layout.StreamLayout`,
starts FFmpeg with progress output, publishes the init segment as soon as
the first piece exists, reports progress, and stops FFmpeg when it makes no
progress for :data:`STALL_SECONDS` (a library share that hangs) or when the
job is cancelled (the session ended, or a seek started another run).
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import structlog

from framehall.media.commands import (
    EncodingOptions,
    FfmpegCommand,
    FfmpegProgress,
    ProgressParser,
    build_hls_command,
)
from framehall.media.decision import PlaybackDecision
from framehall.media.errors import MediaToolError, MediaToolNotFoundError, TranscodeError
from framehall.media.hwaccel import VideoEncoder
from framehall.media.layout import RunStart, StreamLayout
from framehall.media.models import MediaAnalysis
from framehall.media.tools import (
    DEFAULT_MAX_STDERR_BYTES,
    MediaTools,
    clean_stderr,
    read_stderr,
    stop_process,
)

__all__ = ["STALL_SECONDS", "RunResult", "run_stream", "stream_ffmpeg"]

log = structlog.get_logger(__name__)

STALL_SECONDS = 120.0
"""FFmpeg writes a progress block every second; this long without one, it is stuck."""
# A progress line is short ("out_time_us=123"); anything longer is not progress.
_LINE_LIMIT = 4096

type ProgressCallback = Callable[[FfmpegProgress], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class RunResult:
    """How a run ended (it wrote every piece from its start to the end)."""

    run: RunStart
    elapsed_seconds: float
    last_progress: FfmpegProgress | None


async def stream_ffmpeg(
    command: FfmpegCommand,
    *,
    on_progress: ProgressCallback,
    stall_seconds: float = STALL_SECONDS,
    max_stderr_bytes: int = DEFAULT_MAX_STDERR_BYTES,
) -> FfmpegProgress | None:
    """Run ``command`` (built with ``progress=True``) and pass every progress block on.

    Returns the last progress block. Raises :class:`TranscodeError` when
    FFmpeg fails, makes no progress for ``stall_seconds`` or writes something
    other than progress to stdout, and the errors of
    :func:`~framehall.media.tools.run_tool` when it cannot start. FFmpeg is
    killed and reaped on every way out, cancellation included.
    """
    if stall_seconds <= 0:
        msg = "stall_seconds must be positive"
        raise ValueError(msg)
    try:
        process = await asyncio.create_subprocess_exec(
            *command.argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=_LINE_LIMIT,
            env={**os.environ, **command.env, "AV_LOG_FORCE_NOCOLOR": "1"},
        )
    except (FileNotFoundError, PermissionError, NotADirectoryError) as exc:
        msg = f"media tool cannot be started: {command.argv[0]}"
        raise MediaToolNotFoundError(msg) from exc
    except OSError as exc:
        msg = f"media tool cannot be started: {command.argv[0]}: {exc.strerror or exc}"
        raise MediaToolError(msg) from exc
    if process.stdout is None or process.stderr is None:  # pragma: no cover - PIPE always set
        await stop_process(process)
        msg = "media tool output pipes are not available"
        raise MediaToolError(msg)

    stderr_task = asyncio.create_task(read_stderr(process.stderr, max_stderr_bytes))
    parser = ProgressParser()
    last: FfmpegProgress | None = None
    try:
        while True:
            try:
                async with asyncio.timeout(stall_seconds):
                    line = await process.stdout.readline()
            except TimeoutError as exc:
                msg = f"FFmpeg made no progress for {stall_seconds:g} seconds"
                raise TranscodeError(msg) from exc
            except ValueError as exc:  # a line longer than the limit
                msg = "FFmpeg wrote something other than progress to stdout"
                raise TranscodeError(msg) from exc
            if not line:
                break
            block = parser.feed(line.decode("utf-8", errors="replace"))
            if block is not None:
                last = block
                await on_progress(block)
        returncode = await process.wait()
        stderr, _ = await stderr_task
    finally:
        await stop_process(process)
        if not stderr_task.done():
            stderr_task.cancel()
        await asyncio.gather(stderr_task, return_exceptions=True)
    if returncode != 0:
        text = stderr.decode("utf-8", errors="replace")
        lines = clean_stderr(text, command.source, command.output.parent)
        msg = f"FFmpeg failed with exit status {returncode}"
        raise TranscodeError(msg, detail="\n".join(lines[-20:]) or None)
    return last


async def run_stream(
    layout: StreamLayout,
    piece: int,
    *,
    source: Path,
    analysis: MediaAnalysis,
    decision: PlaybackDecision,
    allowed_roots: Sequence[Path],
    tools: MediaTools,
    segment_seconds: int,
    keyframes: Sequence[float] = (),
    encoding: EncodingOptions | None = None,
    video_encoder: VideoEncoder | None = None,
    on_progress: ProgressCallback | None = None,
    stall_seconds: float = STALL_SECONDS,
) -> RunResult:
    """Start a run that makes ``piece`` servable and run it to the end of the file.

    ``layout.directory`` must exist (outside every library root). The init
    segment is published as soon as the run has written its first piece.
    """
    run = layout.create_run(piece)
    options = run.hls_options(layout.kind, segment_seconds=segment_seconds, keyframes=keyframes)
    command = build_hls_command(
        source,
        analysis,
        decision,
        layout.run_directory(run),
        allowed_roots=allowed_roots,
        tools=tools,
        encoding=encoding,
        video_encoder=video_encoder,
        hls=options.model_copy(update={"progress": True}),
    )
    published = False

    async def progress(block: FfmpegProgress) -> None:
        nonlocal published
        if not published:
            published = await asyncio.to_thread(layout.publish_init, run)
        if on_progress is not None:
            await on_progress(block)

    started = time.monotonic()
    log.info("media_stream_run_started", run=run.number, first=run.first, kind=layout.kind.value)
    last = await stream_ffmpeg(command, on_progress=progress, stall_seconds=stall_seconds)
    if not await asyncio.to_thread(layout.publish_init, run):
        msg = "FFmpeg ended without a usable init segment"
        raise TranscodeError(msg)
    elapsed = time.monotonic() - started
    log.info("media_stream_run_finished", run=run.number, elapsed_ms=round(elapsed * 1000))
    return RunResult(run=run, elapsed_seconds=elapsed, last_progress=last)
