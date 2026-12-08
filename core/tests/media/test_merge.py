"""Joining language versions of one film (Source Manager): command, video hash, real FFmpeg."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest

from framehall.media import (
    AudioStream,
    Disposition,
    DolbyVision,
    FfmpegCommand,
    FrameRate,
    MediaAnalysis,
    MediaCommandError,
    MediaKind,
    MediaPathError,
    MediaTools,
    MergeAudio,
    TranscodeError,
    VideoStream,
    analyze_file,
    build_audio_merge_command,
    run_ffmpeg,
    run_tool,
    stream_hash,
)
from framehall.media.commands import MAX_MERGE_AUDIO
from tests.fixtures.media.catalog import CATALOG
from tests.fixtures.media.generator import MediaFixtureCache
from tests.media.streaming.test_copies import Track, mp4_tracks

TOOLS = MediaTools(ffprobe="/opt/ffmpeg/ffprobe", ffmpeg="/opt/ffmpeg/ffmpeg")


# --------------------------------------------------------------------------
# the command, without running FFmpeg


def _video(**fields: Any) -> VideoStream:
    values: dict[str, Any] = {
        "index": 0,
        "codec": "h264",
        "width": 1920,
        "height": 1080,
        "bit_depth": 8,
        "frame_rate": FrameRate(numerator=25, denominator=1),
        "disposition": Disposition(default=True),
    }
    values.update(fields)
    return VideoStream(**values)


def _audio(index: int = 1, codec: str = "aac") -> AudioStream:
    return AudioStream(index=index, codec=codec, channels=2, sample_rate=48000)


def _media(
    videos: tuple[VideoStream, ...] = (), audios: tuple[AudioStream, ...] = ()
) -> MediaAnalysis:
    return MediaAnalysis(
        media_kind=MediaKind.VIDEO if videos else MediaKind.AUDIO,
        container="mp4",
        format_names=("mov", "mp4"),
        duration_seconds=5400.0,
        size_bytes=1000,
        video_streams=videos,
        audio_streams=audios,
    )


GERMAN = _media((_video(),), (_audio(1), _audio(2, "ac3")))
ENGLISH = _media((_video(),), (_audio(1),))


class Opened:
    """Descriptors a test holds, as the downloader holds the files it checked."""

    def __init__(self, stack: ExitStack) -> None:
        self._stack = stack

    def file(self, path: Path) -> int:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        self._stack.callback(os.close, fd)
        return fd

    def folder(self, path: Path) -> int:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
        self._stack.callback(os.close, fd)
        return fd


@pytest.fixture
def opened() -> Iterator[Opened]:
    with ExitStack() as stack:
        yield Opened(stack)


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "import"
    (root / "work").mkdir(parents=True)
    german = root / "Skyfall (2012).mp4"
    english = root / "Skyfall (Englisch) (2012).mp4"
    german.write_bytes(b"not read")
    english.write_bytes(b"not read")
    return root, german, english


def test_merge_command_layout(files: tuple[Path, Path, Path], opened: Opened) -> None:
    root, german, english = files
    german_fd, english_fd = opened.file(german), opened.file(english)
    work_fd = opened.folder(root / "work")
    command = build_audio_merge_command(
        german_fd,
        GERMAN,
        [
            MergeAudio(german_fd, GERMAN, 1, "ger"),
            MergeAudio(english_fd, ENGLISH, 1, "en"),
            MergeAudio(german_fd, GERMAN, 2, None),
        ],
        work_fd,
        "joined.mp4",
        max_file_bytes=9_000_000_000,
        tools=TOOLS,
    )
    output = f"file:/proc/self/fd/{work_fd}/joined.mp4"
    assert command.argv[:4] == ("nice", "-n", "10", "/opt/ffmpeg/ffmpeg")
    argv = list(command.argv[4:])
    assert argv[:6] == ["-nostdin", "-hide_banner", "-nostats", "-loglevel", "error", "-n"]
    # Each file is one input, read through its descriptor with the allowlists.
    assert argv.count("-i") == 2
    assert argv.count("-protocol_whitelist") == 2
    first = argv.index("-i")
    assert argv[first - 4 : first - 2] == ["-protocol_whitelist", "file"]
    assert argv[first + 1] == f"file:/proc/self/fd/{german_fd}"
    second = argv.index("-i", first + 1)
    assert argv[second + 1] == f"file:/proc/self/fd/{english_fd}"
    assert argv[second + 2 :] == [
        "-map", "0:0", "-map", "0:1", "-map", "1:1", "-map", "0:2",
        "-c", "copy", "-disposition:v:0", "default",
        "-bsf:a:0", "aac_adtstoasc",
        "-metadata:s:a:0", "language=deu", "-disposition:a:0", "default",
        "-bsf:a:1", "aac_adtstoasc",
        "-metadata:s:a:1", "language=eng", "-disposition:a:1", "0",
        "-metadata:s:a:2", "language=und", "-disposition:a:2", "0",
        "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
        "-fs", "9000000000", "-f", "mp4", output,
    ]  # fmt: skip
    assert command.pass_fds == (german_fd, english_fd, work_fd)
    assert command.output == Path(f"/proc/self/fd/{work_fd}/joined.mp4")


def test_hevc_is_tagged_for_apple_players(files: tuple[Path, Path, Path], opened: Opened) -> None:
    root, german, _ = files
    german_fd, work_fd = opened.file(german), opened.folder(root / "work")
    hevc = _media((_video(codec="hevc"),), (_audio(1),))

    def merge(analysis: MediaAnalysis) -> tuple[str, ...]:
        return build_audio_merge_command(
            german_fd,
            analysis,
            [MergeAudio(german_fd, analysis, 1, "deu")],
            work_fd,
            "joined.mp4",
            max_file_bytes=1000,
            tools=TOOLS,
        ).argv

    argv = merge(hevc)
    assert argv[argv.index("-tag:v") + 1] == "hvc1"
    assert "-strict" not in argv
    dolby = DolbyVision(profile=8, level=6, rpu_present=True, base_layer_compatibility_id=1)
    argv = merge(_media((_video(codec="hevc", dolby_vision=dolby),), (_audio(1),)))
    assert argv[argv.index("-strict") + 1] == "unofficial"
    assert argv[argv.index("-tag:v") + 1] == "hvc1"
    profile_5 = DolbyVision(profile=5, level=6, rpu_present=True, base_layer_compatibility_id=0)
    argv = merge(_media((_video(codec="hevc", dolby_vision=profile_5),), (_audio(1),)))
    assert argv[argv.index("-tag:v") + 1] == "dvh1"
    assert argv[argv.index("-strict") + 1] == "unofficial"


def test_merge_command_refusals(
    files: tuple[Path, Path, Path], opened: Opened, tmp_path: Path
) -> None:
    root, german, english = files
    german_fd, english_fd = opened.file(german), opened.file(english)
    work_fd = opened.folder(root / "work")
    audio = [MergeAudio(german_fd, GERMAN, 1, "deu"), MergeAudio(english_fd, ENGLISH, 1, "eng")]

    def merge(
        video_fd: int = german_fd,
        streams: list[MergeAudio] = audio,
        analysis: MediaAnalysis = GERMAN,
        folder: int = work_fd,
        name: str = "joined.mp4",
        limit: int = 1000,
    ) -> FfmpegCommand:
        return build_audio_merge_command(
            video_fd, analysis, streams, folder, name, max_file_bytes=limit, tools=TOOLS
        )

    with pytest.raises(MediaCommandError, match="size limit"):
        merge(limit=0)
    with pytest.raises(MediaCommandError, match="1 to 8 audio streams"):
        merge(streams=[])
    with pytest.raises(MediaCommandError, match="1 to 8 audio streams"):
        merge(streams=audio * (MAX_MERGE_AUDIO // 2 + 1))
    with pytest.raises(MediaCommandError, match="no video stream"):
        merge(analysis=_media((), (_audio(1),)))
    with pytest.raises(MediaCommandError, match="mpeg2video video cannot be joined"):
        merge(analysis=_media((_video(codec="mpeg2video"),)))
    with pytest.raises(MediaCommandError, match="stream 0 is not an audio stream"):
        merge(streams=[MergeAudio(german_fd, GERMAN, 0, "deu")])
    dts = _media((_video(),), (_audio(1, "dts"),))
    with pytest.raises(MediaCommandError, match="dts audio cannot be joined"):
        merge(streams=[MergeAudio(german_fd, dts, 1, "deu")])

    # Descriptors: regular files to read, a folder to write into.
    folder_fd = opened.folder(root)
    with pytest.raises(MediaPathError, match="not a regular file"):
        merge(video_fd=folder_fd)
    with pytest.raises(MediaPathError, match="not a regular file"):
        merge(streams=[MergeAudio(folder_fd, ENGLISH, 1, "eng")])
    closed = os.open(german, os.O_RDONLY)
    os.close(closed)
    with pytest.raises(MediaPathError, match="not open"):
        merge(video_fd=closed)
    with pytest.raises(MediaPathError, match="not a folder"):
        merge(folder=german_fd)
    with pytest.raises(MediaPathError, match="not open"):
        merge(folder=closed)

    # Names: one plain new .mp4 name in that folder.
    for name in ("joined.mkv", "../joined.mp4", "a/b.mp4", ".joined.mp4", "a%d.mp4", "a\nb.mp4"):
        with pytest.raises(MediaPathError, match=r"plain \.mp4 file name"):
            merge(name=name)
    (root / "work" / "taken.mp4").symlink_to(tmp_path / "missing")
    with pytest.raises(MediaPathError, match="must not exist yet"):
        merge(name="taken.mp4")  # a link at the name, even a dangling one


# --------------------------------------------------------------------------
# with FFmpeg


@pytest.fixture
def pair(
    tmp_path: Path, media_cache: MediaFixtureCache, media_tools: MediaTools
) -> tuple[Path, Path, Path]:
    """A German film and its English version with the same video (stream copy)."""
    [fixture] = [entry for entry in CATALOG if entry.name == "h264_aac_mp4"]
    root = tmp_path / "import"
    (root / "work").mkdir(parents=True)
    german = root / "Skyfall (2012).mp4"
    shutil.copyfile(media_cache.ensure(fixture), german)
    english = root / "Skyfall (Englisch) (2012).mp4"
    _ffmpeg(
        media_tools,
        "-i", str(german),
        "-f", "lavfi", "-i", "sine=frequency=660:duration=2:sample_rate=48000",
        "-map", "0:v:0", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "96k",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:0", "title=English Stereo",
        "-metadata", "title=Skyfall (Englisch)", "-movflags", "+faststart",
        str(english),
    )  # fmt: skip
    return root, german, english


def _ffmpeg(tools: MediaTools, *arguments: str) -> None:
    subprocess.run(  # noqa: S603 - the test's own FFmpeg arguments
        [tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", *arguments],
        check=True,
        timeout=120,
    )


async def _hash(fd: int, tools: MediaTools, stream_index: int | None = None) -> str:
    return await stream_hash(fd, time_limit=60, stream_index=stream_index, tools=tools)


async def test_identical_streams_have_the_same_hash(
    pair: tuple[Path, Path, Path], media_tools: MediaTools, opened: Opened
) -> None:
    root, german, english = pair
    german_fd, english_fd = opened.file(german), opened.file(english)
    first = await _hash(german_fd, media_tools)
    assert len(first) == 64
    assert int(first, 16) >= 0
    assert await _hash(english_fd, media_tools) == first

    # The same picture encoded again, or with another lead-in, is different video.
    encoded = root / "encoded.mp4"
    _ffmpeg(media_tools, "-i", str(german), "-c:v", "libx264", "-crf", "30", "-an", str(encoded))
    shifted = root / "shifted.mp4"
    _ffmpeg(media_tools, "-ss", "1", "-i", str(german), "-c", "copy", str(shifted))
    for other in (encoded, shifted):
        assert await _hash(opened.file(other), media_tools) != first

    # Audio: the English sound differs; German sound labelled English does not.
    german_audio = await _hash(german_fd, media_tools, stream_index=1)
    assert german_audio != first
    assert await _hash(english_fd, media_tools, stream_index=1) != german_audio
    relabelled = root / "relabelled.mp4"
    _ffmpeg(
        media_tools, "-i", str(german), "-c", "copy", "-metadata:s:a:0", "language=eng",
        str(relabelled),
    )  # fmt: skip
    assert await _hash(opened.file(relabelled), media_tools, stream_index=1) == german_audio

    sound = root / "sound.m4a"
    _ffmpeg(media_tools, "-i", str(german), "-vn", "-c:a", "copy", str(sound))
    with pytest.raises(TranscodeError):
        await _hash(opened.file(sound), media_tools)
    with pytest.raises(TranscodeError):
        await _hash(german_fd, media_tools, stream_index=7)
    with pytest.raises(MediaPathError, match="not a regular file"):
        await _hash(opened.folder(root), media_tools)


async def test_joining_two_language_versions(
    pair: tuple[Path, Path, Path], media_tools: MediaTools, opened: Opened
) -> None:
    root, german, english = pair
    german_analysis = await analyze_file(german, allowed_roots=[root], tools=media_tools)
    english_analysis = await analyze_file(english, allowed_roots=[root], tools=media_tools)
    german_fd, english_fd = opened.file(german), opened.file(english)
    work_fd = opened.folder(root / "work")
    german_video = await _hash(german_fd, media_tools)

    # Names swapped after the check change nothing: FFmpeg reads and writes
    # through the descriptors (Security C6).
    impostor = root / "impostor.mp4"
    _ffmpeg(media_tools, "-i", str(german), "-c:v", "libx264", "-crf", "35", "-c:a", "copy",
            str(impostor))  # fmt: skip
    command = build_audio_merge_command(
        german_fd,
        german_analysis,
        [
            MergeAudio(german_fd, german_analysis, german_analysis.audio_streams[0].index, "deu"),
            MergeAudio(english_fd, english_analysis, english_analysis.audio_streams[0].index, "en"),
        ],
        work_fd,
        "joined.mp4",
        max_file_bytes=100_000_000,
        tools=media_tools,
    )
    os.replace(impostor, german)
    (root / "work").rename(root / "work-held")
    (root / "work").mkdir()
    await run_ffmpeg(command, time_limit=60)
    assert os.listdir(root / "work") == []
    output = root / "work-held" / "joined.mp4"

    joined = await analyze_file(output, allowed_roots=[root], tools=media_tools)
    assert (len(joined.video_streams), len(joined.audio_streams)) == (1, 2)
    assert [stream.language for stream in joined.audio_streams] == ["deu", "eng"]
    assert [stream.disposition.default for stream in joined.audio_streams] == [True, False]
    assert joined.primary_audio == joined.audio_streams[0]
    assert german_analysis.duration_seconds is not None
    assert joined.duration_seconds is not None
    assert abs(joined.duration_seconds - german_analysis.duration_seconds) <= 0.5
    # The picture is the checked German file's, bit for bit, not the impostor's.
    assert await _hash(opened.file(output), media_tools) == german_video

    top, tracks = mp4_tracks(output)
    assert top.index("moov") < top.index("mdat")
    assert tracks == [
        Track("vide", True, "avc1", "und", None),
        # One alternate group: players enable the default track only.
        Track("soun", True, "mp4a", "deu", None),
        Track("soun", False, "mp4a", "eng", None),
    ]
    data = output.read_bytes()
    for tag in (b"English Stereo", b"Skyfall", b"FRAMEHALL H.264 sample"):
        assert tag not in data

    # FFmpeg never replaces a file that took the name meanwhile.
    held_fd = opened.folder(root / "work-held")
    with pytest.raises(MediaPathError, match="must not exist yet"):
        build_audio_merge_command(
            german_fd,
            german_analysis,
            [MergeAudio(english_fd, english_analysis, 1, "eng")],
            held_fd,
            "joined.mp4",
            max_file_bytes=100_000_000,
            tools=media_tools,
        )
    late = build_audio_merge_command(
        german_fd,
        german_analysis,
        [MergeAudio(english_fd, english_analysis, 1, "eng")],
        held_fd,
        "late.mp4",
        max_file_bytes=100_000_000,
        tools=media_tools,
    )
    planted = root / "work-held" / "late.mp4"
    planted.write_bytes(b"someone else's")
    # FFmpeg 6.1 then exits with status 0 without writing: callers check the
    # joined file with analyze_file, which refuses this one.
    await run_ffmpeg(late, time_limit=60)
    assert planted.read_bytes() == b"someone else's"


async def test_audio_from_mpeg_ts_is_joined(
    pair: tuple[Path, Path, Path], media_tools: MediaTools, opened: Opened
) -> None:
    """AAC in MPEG-TS has ADTS headers; the bitstream filter removes them for MP4."""
    root, german, english = pair
    transport = root / "english.ts"
    _ffmpeg(media_tools, "-i", str(english), "-c", "copy", "-f", "mpegts", str(transport))
    german_analysis = await analyze_file(german, allowed_roots=[root], tools=media_tools)
    ts_analysis = await analyze_file(transport, allowed_roots=[root], tools=media_tools)
    german_fd, ts_fd = opened.file(german), opened.file(transport)
    command = build_audio_merge_command(
        german_fd,
        german_analysis,
        [
            MergeAudio(german_fd, german_analysis, german_analysis.audio_streams[0].index, "deu"),
            MergeAudio(ts_fd, ts_analysis, ts_analysis.audio_streams[0].index, "eng"),
        ],
        opened.folder(root / "work"),
        "joined.mp4",
        max_file_bytes=100_000_000,
        tools=media_tools,
    )
    await run_ffmpeg(command, time_limit=60)
    output = root / "work" / "joined.mp4"
    joined = await analyze_file(output, allowed_roots=[root], tools=media_tools)
    assert [stream.codec for stream in joined.audio_streams] == ["aac", "aac"]
    assert [stream.language for stream in joined.audio_streams] == ["deu", "eng"]


async def test_tools_inherit_only_the_descriptors_they_are_given(
    tmp_path: Path, opened: Opened
) -> None:
    held = tmp_path / "held.txt"
    held.write_text("held")
    fd = opened.file(held)
    other = opened.file(held)
    os.set_inheritable(other, True)  # even an inheritable one stays behind
    script = "import os, sys; print(*(os.path.exists(f'/proc/self/fd/{n}') for n in sys.argv[1:]))"
    result = await run_tool(
        [sys.executable, "-c", script, str(fd), str(other)], time_limit=30, pass_fds=(fd,)
    )
    assert result.stdout.decode().split() == ["True", "False"]
