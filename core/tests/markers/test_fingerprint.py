from __future__ import annotations

import array
from pathlib import Path

import pytest

import framehall.markers.fingerprint as fingerprint_module
from framehall.markers import (
    SECONDS_PER_POINT,
    Fingerprint,
    FingerprintError,
    audio_fingerprint,
    credits_window,
    fingerprint_command,
    intro_window,
    parse_raw_fingerprint,
)
from framehall.media import MediaTools, MediaToolTimeoutError
from framehall.media.tools import ToolResult

TOOLS = MediaTools(ffprobe="/usr/bin/ffprobe", ffmpeg="/usr/bin/ffmpeg")


def _raw(values: list[int]) -> bytes:
    return array.array("I", values).tobytes()


def test_raw_fingerprint_round_trip() -> None:
    values = [0, 1, 0xFFFFFFFF, 0x12345678]
    print_ = Fingerprint(12.5, parse_raw_fingerprint(_raw(values)))
    assert print_.points == tuple(values)
    assert Fingerprint.from_bytes(12.5, print_.to_bytes()) == print_
    assert print_.time_of(2) == pytest.approx(12.5 + 2 * SECONDS_PER_POINT)
    assert print_.end_seconds == pytest.approx(12.5 + 4 * SECONDS_PER_POINT)
    assert pytest.approx(0.1238, abs=1e-4) == SECONDS_PER_POINT


@pytest.mark.parametrize("data", [b"\x00\x01\x02", b"\x00" * 4 * 20_001])
def test_invalid_raw_fingerprints(data: bytes) -> None:
    with pytest.raises(FingerprintError):
        parse_raw_fingerprint(data)


@pytest.mark.parametrize(
    ("duration", "intro", "credits"),
    [
        (2700.0, (0.0, 600.0), (2340.0, 360.0)),
        (1320.0, (0.0, 330.0), (960.0, 360.0)),
        (160.0, (0.0, 40.0), (40.0, 120.0)),
        (60.0, None, (0.0, 60.0)),
        (10.0, None, None),
    ],
)
def test_windows(
    duration: float,
    intro: tuple[float, float] | None,
    credits: tuple[float, float] | None,
) -> None:
    assert intro_window(duration) == intro
    assert credits_window(duration) == credits


def test_command_reads_one_window_of_one_audio_stream_to_stdout() -> None:
    argv = fingerprint_command(
        TOOLS, Path("/media/Show/S01E01.mkv"), start=0, duration=600, audio_index=1
    )
    assert argv[0] == "/usr/bin/ffmpeg"
    assert argv[argv.index("-protocol_whitelist") + 1]
    assert argv[argv.index("-format_whitelist") + 1]
    assert argv.index("-ss") < argv.index("-i")
    assert argv[argv.index("-ss") + 1] == "0.000"
    assert argv[argv.index("-t") + 1] == "600.000"
    assert argv[argv.index("-i") + 1] == "file:/media/Show/S01E01.mkv"
    assert argv[argv.index("-map") + 1] == "0:a:1"
    assert {"-vn", "-sn", "-dn"} <= set(argv)
    assert argv[argv.index("-f") + 1] == "chromaprint"
    assert argv[argv.index("-fp_format") + 1] == "raw"
    assert argv[-1] == "pipe:1"


@pytest.mark.parametrize(
    ("start", "duration", "audio_index"), [(-1.0, 10.0, 0), (0.0, 0.0, 0), (0.0, 10.0, -1)]
)
def test_invalid_command_arguments(start: float, duration: float, audio_index: int) -> None:
    with pytest.raises(ValueError, match="invalid fingerprint window"):
        fingerprint_command(
            TOOLS, Path("/m/a.mkv"), start=start, duration=duration, audio_index=audio_index
        )


def _fake_run_tool(
    monkeypatch: pytest.MonkeyPatch, outcome: ToolResult | Exception
) -> list[list[str]]:
    calls: list[list[str]] = []

    async def fake(argv: list[str], *, time_limit: float, max_stdout_bytes: int) -> ToolResult:
        calls.append(argv)
        assert time_limit == 30
        assert max_stdout_bytes == 80_000
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(fingerprint_module, "run_tool", fake)
    return calls


async def test_audio_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    result = ToolResult(0, _raw([5, 6, 7]), b"", False, 0.2)
    calls = _fake_run_tool(monkeypatch, result)
    found = await audio_fingerprint(TOOLS, Path("/m/a.mkv"), start=40, duration=120, time_limit=30)
    assert found == Fingerprint(40, (5, 6, 7))
    assert len(calls) == 1


async def test_failure_carries_cleaned_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = b"Stream map '0:a:0' matches no streams.\nfile:/m/a.mkv: Invalid argument\n"
    _fake_run_tool(monkeypatch, ToolResult(1, b"", stderr, False, 0.1))
    with pytest.raises(FingerprintError) as raised:
        await audio_fingerprint(TOOLS, Path("/m/a.mkv"), start=0, duration=60, time_limit=30)
    assert raised.value.code == "markers_fingerprint_failed"
    assert raised.value.detail is not None
    assert "/m/" not in raised.value.detail
    assert "a.mkv" in raised.value.detail


async def test_timeout_means_no_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_run_tool(monkeypatch, MediaToolTimeoutError("ffmpeg did not finish within 30 seconds"))
    assert (
        await audio_fingerprint(TOOLS, Path("/m/a.mkv"), start=0, duration=60, time_limit=30)
        is None
    )
