"""Work package M2: corrupt input, rejected formats, timeouts and tool failures."""

from __future__ import annotations

import os
import shutil
import stat
import sys
import time
from pathlib import Path

import pytest

from framehall.media import (
    HdrFormat,
    MediaFileNotFoundError,
    MediaPathError,
    MediaProbeError,
    MediaToolNotFoundError,
    MediaToolOutputError,
    MediaTools,
    MediaToolTimeoutError,
    UnsupportedMediaError,
    analyze_file,
)
from framehall.media.analysis import frame_probe_command, probe_command
from framehall.media.tools import DEMUXER_WHITELIST


def _fake_ffprobe(directory: Path, body: str) -> MediaTools:
    """An executable Python script that stands in for FFprobe."""
    script = directory / "fake-ffprobe"
    script.write_text(f"#!{sys.executable}\nimport sys, time\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return MediaTools(ffprobe=str(script), ffmpeg="ffmpeg")


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    root.mkdir()
    return root


@pytest.fixture
def sample(library: Path) -> Path:
    path = library / "sample.mkv"
    path.write_bytes(b"\x1a\x45\xdf\xa3 not really matroska")
    return path


# --------------------------------------------------------------------------
# corrupt and unsupported files (real FFprobe)


async def test_truncated_mp4_is_reported_as_unreadable(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    with pytest.raises(MediaProbeError) as caught:
        await analyze_file(
            test_media["corrupt_truncated_mp4"], allowed_roots=[media_root], tools=media_tools
        )
    error = caught.value
    assert error.code == "media_unreadable"
    assert error.message.startswith("FFprobe could not read the file")
    assert error.detail is not None
    assert "moov atom not found" in error.detail
    assert str(media_root) not in error.detail, "absolute paths are reduced to the file name"
    assert " @ 0x" not in error.detail


async def test_garbage_matroska_is_reported_as_unreadable(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    with pytest.raises(MediaProbeError, match="could not read"):
        await analyze_file(
            test_media["corrupt_garbage_mkv"], allowed_roots=[media_root], tools=media_tools
        )


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("empty.mp4", b""),
        ("notes.mkv", b"This is a text file, not a video.\n"),
        ("zeros.avi", bytes(4096)),
    ],
)
async def test_files_that_are_not_media(
    library: Path, media_tools: MediaTools, name: str, content: bytes
) -> None:
    path = library / name
    path.write_bytes(content)
    with pytest.raises((MediaProbeError, UnsupportedMediaError)):
        await analyze_file(path, allowed_roots=[library], tools=media_tools)


async def test_hls_playlist_is_rejected(
    test_media: dict[str, Path], library: Path, media_tools: MediaTools
) -> None:
    """A playlist must not make FFprobe open other files or URLs."""
    playlist = library / "movie.m3u8"
    playlist.write_text(
        "#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n"
        f"file:{test_media['h264_aac_mp4']}\n#EXTINF:2,\n"
        "http://127.0.0.1:9/segment.ts\n#EXT-X-ENDLIST\n",
        encoding="utf-8",
    )
    with pytest.raises(UnsupportedMediaError) as caught:
        await analyze_file(playlist, allowed_roots=[library], tools=media_tools)
    assert caught.value.code == "media_unsupported"
    assert caught.value.detail is not None
    assert "not on whitelist" in caught.value.detail


async def test_concat_list_is_rejected(
    test_media: dict[str, Path], library: Path, media_tools: MediaTools
) -> None:
    concat = library / "list.ffconcat"
    concat.write_text(
        f"ffconcat version 1.0\nfile {test_media['h264_aac_mp4']}\n", encoding="utf-8"
    )
    with pytest.raises(UnsupportedMediaError):
        await analyze_file(concat, allowed_roots=[library], tools=media_tools)


def test_probe_commands_restrict_protocols_and_demuxers(tmp_path: Path) -> None:
    tools = MediaTools(ffprobe="/usr/bin/ffprobe")
    path = tmp_path / "a b.mkv"
    for command in (probe_command(tools, path), frame_probe_command(tools, path, 0)):
        assert command[0] == "/usr/bin/ffprobe"
        assert command[-1] == f"file:{path}"
        protocols = command[command.index("-protocol_whitelist") + 1]
        assert protocols == "file"
        demuxers = command[command.index("-format_whitelist") + 1].split(",")
        assert demuxers == list(DEMUXER_WHITELIST)
        assert not {"hls", "dash", "concat", "image2", "lavfi", "tty"} & set(demuxers)


# --------------------------------------------------------------------------
# paths are checked before FFprobe runs


async def test_path_outside_the_roots_is_rejected_before_probing(
    tmp_path: Path, library: Path
) -> None:
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"data")
    never_run = MediaTools(ffprobe=str(tmp_path / "missing-ffprobe"))
    with pytest.raises(MediaPathError, match="outside the library roots"):
        await analyze_file(outside, allowed_roots=[library], tools=never_run)


async def test_missing_file(library: Path) -> None:
    with pytest.raises(MediaFileNotFoundError) as caught:
        await analyze_file(library / "gone.mkv", allowed_roots=[library])
    assert caught.value.code == "media_file_not_found"


# --------------------------------------------------------------------------
# tool failures (stand-in FFprobe scripts)


async def test_missing_ffprobe(sample: Path, library: Path, tmp_path: Path) -> None:
    tools = MediaTools(ffprobe=str(tmp_path / "no-such-ffprobe"))
    with pytest.raises(MediaToolNotFoundError):
        await analyze_file(sample, allowed_roots=[library], tools=tools)


async def test_probe_timeout_stops_ffprobe(sample: Path, library: Path, tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    tools = _fake_ffprobe(
        tmp_path, f"import os\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)"
    )
    started = time.monotonic()
    with pytest.raises(MediaToolTimeoutError, match=r"did not finish within 0\.5 seconds"):
        await analyze_file(sample, allowed_roots=[library], tools=tools, time_limit=0.5)
    assert time.monotonic() - started < 10
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("print('not json')", "not valid JSON"),
        ("print('[1, 2]')", "not an object"),
        ("print('{\"streams\": []}')", "no format information"),
    ],
)
async def test_invalid_ffprobe_output(
    sample: Path, library: Path, tmp_path: Path, body: str, message: str
) -> None:
    tools = _fake_ffprobe(tmp_path, body)
    with pytest.raises(MediaToolOutputError, match=message):
        await analyze_file(sample, allowed_roots=[library], tools=tools)


async def test_failed_ffprobe_without_json(sample: Path, library: Path, tmp_path: Path) -> None:
    tools = _fake_ffprobe(tmp_path, "sys.stderr.write('boom\\n')\nsys.exit(3)")
    with pytest.raises(MediaProbeError, match="exit status 3") as caught:
        await analyze_file(sample, allowed_roots=[library], tools=tools)
    assert caught.value.detail == "boom"


PQ_PROBE = """
import json
if "-show_entries" in sys.argv:
{frame_behaviour}
print(json.dumps({{
    "streams": [{{"index": 0, "codec_type": "video", "codec_name": "hevc",
                 "width": 3840, "height": 2160, "color_transfer": "smpte2084",
                 "color_primaries": "bt2020", "avg_frame_rate": "24000/1001"}}],
    "format": {{"format_name": "matroska,webm", "duration": "10.0"}},
}}))
"""


def _pq_probe(*frame_lines: str) -> str:
    """Stand-in that reports one PQ video stream and runs ``frame_lines`` for frame probes."""
    return PQ_PROBE.format(frame_behaviour="\n".join(f"    {line}" for line in frame_lines))


async def test_hdr_frame_probe_failure_is_a_warning(
    sample: Path, library: Path, tmp_path: Path
) -> None:
    tools = _fake_ffprobe(tmp_path, _pq_probe("sys.stderr.write('bad frame')", "sys.exit(1)"))
    analysis = await analyze_file(sample, allowed_roots=[library], tools=tools)
    video = analysis.primary_video
    assert video is not None
    assert video.hdr_format is HdrFormat.HDR10
    assert video.mastering_display is None
    assert video.frame_rate is not None
    assert str(video.frame_rate) == "24000/1001"
    assert analysis.warnings == ("HDR frame metadata could not be read: FFprobe exit status 1",)


async def test_hdr10_plus_from_first_frame(sample: Path, library: Path, tmp_path: Path) -> None:
    frame = (
        "print(json.dumps({'frames': [{'stream_index': 0, 'side_data_list': ["
        "{'side_data_type': 'HDR Dynamic Metadata SMPTE2094-40 (HDR10+)'}]}]}))"
    )
    tools = _fake_ffprobe(tmp_path, _pq_probe(frame, "sys.exit(0)"))
    analysis = await analyze_file(sample, allowed_roots=[library], tools=tools)
    video = analysis.primary_video
    assert video is not None
    assert video.hdr_format is HdrFormat.HDR10_PLUS
    assert analysis.warnings == ()


async def test_stderr_of_a_successful_probe_becomes_warnings(
    test_media: dict[str, Path], library: Path, tmp_path: Path
) -> None:
    real_ffprobe = shutil.which("ffprobe")
    if real_ffprobe is None:
        pytest.skip("ffprobe not available")
    target = library / "clip.mp4"
    shutil.copyfile(test_media["h264_aac_mp4"], target)
    body = (
        "import os\n"
        "sys.stderr.write(f'[h264 @ 0x55d0f2678740] decoding problem in {sys.argv[-1]}\\n')\n"
        f"os.execv({real_ffprobe!r}, [{real_ffprobe!r}, *sys.argv[1:]])"
    )
    tools = _fake_ffprobe(tmp_path, body)
    analysis = await analyze_file(target, allowed_roots=[library], tools=tools)
    assert analysis.warnings == ("FFprobe: [h264] decoding problem in clip.mp4",)
