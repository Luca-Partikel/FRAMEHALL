from __future__ import annotations

import asyncio
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from framehall.media import (
    MediaToolNotFoundError,
    MediaToolOutputError,
    MediaTools,
    MediaToolTimeoutError,
    tool_version,
)
from framehall.media.tools import (
    clean_stderr,
    file_url,
    input_options,
    parse_version,
    run_tool,
)

PYTHON = sys.executable


def _pid_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


async def test_output_and_exit_status() -> None:
    result = await run_tool(
        [PYTHON, "-c", "import sys; print('out'); sys.stderr.write('err'); sys.exit(4)"],
        time_limit=30,
    )
    assert result.returncode == 4
    assert result.stdout == b"out\n"
    assert result.stderr_text() == "err"
    assert not result.stderr_truncated
    assert result.elapsed_seconds >= 0


async def test_stdin_is_closed() -> None:
    result = await run_tool(
        [PYTHON, "-c", "import sys; print(repr(sys.stdin.read()))"], time_limit=30
    )
    assert result.stdout == b"''\n"


async def test_timeout_kills_the_tool(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    code = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    started = time.monotonic()
    with pytest.raises(MediaToolTimeoutError) as caught:
        await run_tool([PYTHON, "-c", code], time_limit=1)
    assert time.monotonic() - started < 10
    assert caught.value.code == "media_tool_timeout"
    assert _pid_gone(int(pid_file.read_text()))


async def test_cancellation_kills_the_tool(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    code = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    task = asyncio.create_task(run_tool([PYTHON, "-c", code], time_limit=60))
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _pid_gone(int(pid_file.read_text()))


async def test_stdout_limit() -> None:
    code = "import sys; sys.stdout.write('x' * 200_000)"
    with pytest.raises(MediaToolOutputError, match="exceeds 100000 bytes"):
        await run_tool([PYTHON, "-c", code], time_limit=30, max_stdout_bytes=100_000)


async def test_stderr_is_truncated_not_fatal() -> None:
    code = "import sys; sys.stderr.write('e' * 300_000); print('done')"
    result = await run_tool([PYTHON, "-c", code], time_limit=30, max_stderr_bytes=1000)
    assert result.returncode == 0
    assert result.stdout == b"done\n"
    assert len(result.stderr) == 1000
    assert result.stderr_truncated


async def test_missing_executable(tmp_path: Path) -> None:
    with pytest.raises(MediaToolNotFoundError):
        await run_tool([str(tmp_path / "nope")], time_limit=5)


async def test_file_that_is_not_executable(tmp_path: Path) -> None:
    script = tmp_path / "script"
    script.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    script.chmod(stat.S_IRUSR | stat.S_IWUSR)
    with pytest.raises(MediaToolNotFoundError):
        await run_tool([str(script)], time_limit=5)


@pytest.mark.parametrize(
    ("argv", "time_limit"),
    [([], 1.0), (["true"], 0.0), (["true"], -1.0)],
)
async def test_invalid_arguments(argv: list[str], time_limit: float) -> None:
    with pytest.raises(ValueError, match=r"empty command|must be positive"):
        await run_tool(argv, time_limit=time_limit)


def test_discover_missing_tool() -> None:
    with pytest.raises(MediaToolNotFoundError, match="no-such-ffprobe"):
        MediaTools.discover(ffprobe="no-such-ffprobe-framehall")


def test_discover_resolves_absolute_paths(media_tools: MediaTools) -> None:
    assert Path(media_tools.ffprobe).is_absolute()
    assert Path(media_tools.ffmpeg).is_absolute()


@pytest.mark.parametrize(
    ("output", "version"),
    [
        (
            "ffprobe version 6.1.1-3ubuntu5 Copyright (c) 2007-2023 the FFmpeg developers\n",
            "6.1.1-3ubuntu5",
        ),
        ("ffmpeg version n7.1 Copyright (c) 2000-2024\nbuilt with gcc", "n7.1"),
        (
            "ffmpeg version 2026-01-01-git-abcdef-full_build-www.gyan.dev",
            "2026-01-01-git-abcdef-full_build-www.gyan.dev",
        ),
        ("something else", None),
        ("", None),
    ],
)
def test_parse_version(output: str, version: str | None) -> None:
    assert parse_version(output) == version


async def test_real_tool_versions(media_tools: MediaTools) -> None:
    assert await tool_version(media_tools.ffprobe)
    assert await tool_version(media_tools.ffmpeg)


async def test_tool_version_of_something_else() -> None:
    with pytest.raises(MediaToolOutputError, match="cannot determine the version"):
        await tool_version(PYTHON)


async def test_extra_environment() -> None:
    script = "import os; print(os.environ['EXTRA'], os.environ['AV_LOG_FORCE_NOCOLOR'])"
    result = await run_tool(
        [PYTHON, "-c", script],
        time_limit=30,
        env={"EXTRA": "yes", "AV_LOG_FORCE_NOCOLOR": "0"},
    )
    assert result.stdout == b"yes 1\n"


def test_input_options_and_urls() -> None:
    options = input_options()
    assert options[:2] == ["-protocol_whitelist", "file"]
    assert options[2] == "-format_whitelist"
    assert "hls" not in options[3].split(",")
    assert file_url(Path("/media/a:b.mkv")) == "file:/media/a:b.mkv"


def test_clean_stderr() -> None:
    source = Path("/srv/media/Film.mkv")
    output = Path("/var/cache/session")
    text = (
        "[matroska,webm @ 0x55d1f00] file:/srv/media/Film.mkv: bad\n\n"
        "  Could not open /var/cache/session/segment_1.m4s  \n" + "x" * 400
    )
    lines = clean_stderr(text, source, output)
    assert lines[0] == "[matroska,webm] Film.mkv: bad"
    assert lines[1] == "Could not open session/segment_1.m4s"
    assert len(lines[2]) == 300
