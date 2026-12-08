"""Stream runs on the worker: FFmpeg with progress, stall detection, init publishing."""

from __future__ import annotations

import asyncio
import os
import stat
import sys
from pathlib import Path

import pytest

from framehall.media import (
    HLS_INIT_SEGMENT,
    AudioCodecSupport,
    ClientCapabilities,
    FfmpegCommand,
    FfmpegProgress,
    MediaToolNotFoundError,
    MediaTools,
    PieceKind,
    PlaybackRequest,
    RunStart,
    StreamLayout,
    TranscodeError,
    VideoCodecSupport,
    analyze_file,
    decide_playback,
    hls_gop_name,
    read_keyframes,
    run_stream,
    stream_ffmpeg,
)

H264_CLIENT = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(VideoCodecSupport(codec="h264"),),
    audio_codecs=(AudioCodecSupport(codec="aac"),),
)


def _fake_ffmpeg(directory: Path, body: str) -> FfmpegCommand:
    script = directory / "fake-ffmpeg"
    script.write_text(f"#!{sys.executable}\nimport os, sys, time\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    source = directory / "library" / "Film.mkv"
    output = directory / "stream" / "index.m3u8"
    return FfmpegCommand(argv=(str(script),), source=source, output=output)


_PROGRESS = (
    "def block(seconds, end=False):\n"
    "    print(f'frame={int(seconds * 25)}')\n"
    "    print(f'out_time_us={int(seconds * 1e6)}')\n"
    "    print('speed=2.0x')\n"
    "    print('progress=' + ('end' if end else 'continue'), flush=True)\n"
)


async def test_progress_blocks_are_passed_on(tmp_path: Path) -> None:
    command = _fake_ffmpeg(
        tmp_path, _PROGRESS + "block(1.0)\nblock(2.0)\ntime.sleep(0.1)\nblock(2.5, end=True)"
    )
    seen: list[FfmpegProgress] = []

    async def collect(progress: FfmpegProgress) -> None:
        seen.append(progress)

    last = await stream_ffmpeg(command, on_progress=collect, stall_seconds=5)
    assert [block.out_time_seconds for block in seen] == [1.0, 2.0, 2.5]
    assert [block.finished for block in seen] == [False, False, True]
    assert seen[0].frame == 25
    assert last == seen[-1]


async def test_a_stalled_run_is_stopped(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = _fake_ffmpeg(
        tmp_path,
        _PROGRESS + f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        "block(1.0)\ntime.sleep(60)",
    )
    seen: list[FfmpegProgress] = []

    async def collect(progress: FfmpegProgress) -> None:
        seen.append(progress)

    with pytest.raises(TranscodeError, match=r"no progress for 0\.5 seconds"):
        await stream_ffmpeg(command, on_progress=collect, stall_seconds=0.5)
    assert len(seen) == 1
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


async def test_cancelling_stops_ffmpeg(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = _fake_ffmpeg(
        tmp_path,
        _PROGRESS + f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        "while True:\n    block(1.0)\n    time.sleep(0.05)",
    )

    running = asyncio.Event()

    async def started(progress: FfmpegProgress) -> None:
        running.set()  # the PID file is written before the first block

    task = asyncio.create_task(stream_ffmpeg(command, on_progress=started, stall_seconds=5))
    await asyncio.wait_for(running.wait(), timeout=10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


async def test_failures_carry_cleaned_errors(tmp_path: Path) -> None:
    command = _fake_ffmpeg(
        tmp_path,
        f"sys.stderr.write('Error opening {tmp_path}/library/Film.mkv\\n')\nsys.exit(1)",
    )

    async def ignore(progress: FfmpegProgress) -> None:
        pass

    with pytest.raises(TranscodeError, match="exit status 1") as caught:
        await stream_ffmpeg(command, on_progress=ignore)
    assert caught.value.detail == "Error opening Film.mkv"

    noisy = _fake_ffmpeg(tmp_path, "print('x' * 10000)")
    with pytest.raises(TranscodeError, match="other than progress"):
        await stream_ffmpeg(noisy, on_progress=ignore)
    with pytest.raises(ValueError, match="positive"):
        await stream_ffmpeg(noisy, on_progress=ignore, stall_seconds=0)

    missing = FfmpegCommand(
        argv=(str(tmp_path / "no-ffmpeg"),), source=command.source, output=command.output
    )
    with pytest.raises(MediaToolNotFoundError):
        await stream_ffmpeg(missing, on_progress=ignore)


async def test_copy_runs_write_pieces_and_publish_the_init(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["h264_bframes_gop_mp4"]
    analysis = await analyze_file(source, allowed_roots=[media_root], tools=media_tools)
    decision = decide_playback(analysis, H264_CLIENT, PlaybackRequest(allow_direct_play=False))
    index = await read_keyframes(source, 0, allowed_roots=[media_root], tools=media_tools)
    layout = StreamLayout(tmp_path / "stream", PieceKind.GOP)
    layout.directory.mkdir()
    seen: list[FfmpegProgress] = []
    init_when_progress: list[bool] = []

    async def collect(progress: FfmpegProgress) -> None:
        seen.append(progress)
        init_when_progress.append(layout.init_path.exists())

    async def run(piece: int) -> RunStart:
        result = await run_stream(
            layout,
            piece,
            source=source,
            analysis=analysis,
            decision=decision,
            allowed_roots=[media_root],
            tools=media_tools,
            segment_seconds=6,
            keyframes=index.times,
            on_progress=collect,
        )
        assert result.last_progress is not None
        assert result.last_progress.finished
        return result.run

    first = await run(0)
    assert first == RunStart(number=0, first=0, valid_from=0)
    assert seen
    assert seen[-1].finished
    pieces = sorted(path.name for path in layout.run_directory(first).glob("*.m4s"))
    assert pieces == [hls_gop_name(n) for n in range(len(index.times))]
    published = layout.init_path.read_bytes()
    assert published == (layout.run_directory(first) / HLS_INIT_SEGMENT).read_bytes()
    assert not layout.init_path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO)

    restart = await run(6)
    assert restart == RunStart(number=1, first=5, valid_from=6)
    assert layout.runs() == [first, restart]
    assert layout.init_path.read_bytes() == published
    assert layout.find_piece(layout.runs(), 6) == layout.piece_path(first, 6)
