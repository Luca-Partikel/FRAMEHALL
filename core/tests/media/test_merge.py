"""Joining language versions of one film (Source Manager): command, video hash, real FFmpeg."""

from __future__ import annotations

import shutil
import subprocess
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
    video_stream_hash,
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


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "import"
    (root / "work").mkdir(parents=True)
    german = root / "Skyfall (2012).mp4"
    english = root / "Skyfall (Englisch) (2012).mp4"
    german.write_bytes(b"not read")
    english.write_bytes(b"not read")
    return root, german, english


def _merge(
    root: Path,
    video_file: Path,
    audio: list[MergeAudio],
    output: Path | str | None = None,
    video_analysis: MediaAnalysis = GERMAN,
    max_file_bytes: int = 9_000_000_000,
) -> FfmpegCommand:
    return build_audio_merge_command(
        video_file,
        video_analysis,
        audio,
        root / "work" / "joined.mp4" if output is None else output,
        input_root=root,
        max_file_bytes=max_file_bytes,
        tools=TOOLS,
    )


def test_merge_command_layout(files: tuple[Path, Path, Path]) -> None:
    root, german, english = files
    command = _merge(
        root,
        german,
        [
            MergeAudio(german, GERMAN, 1, "ger"),
            MergeAudio(english, ENGLISH, 1, "en"),
            MergeAudio(german, GERMAN, 2, None),
        ],
    )
    output = root / "work" / "joined.mp4"
    assert command.argv[:4] == ("nice", "-n", "10", "/opt/ffmpeg/ffmpeg")
    argv = list(command.argv[4:])
    assert argv[:6] == ["-nostdin", "-hide_banner", "-nostats", "-loglevel", "error", "-n"]
    # Each file is one input, read with the allowlists.
    assert argv.count("-i") == 2
    assert argv.count("-protocol_whitelist") == 2
    first = argv.index("-i")
    assert argv[first - 4 : first - 2] == ["-protocol_whitelist", "file"]
    assert argv[first + 1] == f"file:{german}"
    assert argv[argv.index("-i", first + 1) + 1] == f"file:{english}"
    after_inputs = argv[argv.index("-i", first + 1) + 2 :]
    assert after_inputs == [
        "-map", "0:0", "-map", "0:1", "-map", "1:1", "-map", "0:2",
        "-c", "copy", "-disposition:v:0", "default",
        "-bsf:a:0", "aac_adtstoasc",
        "-metadata:s:a:0", "language=deu", "-disposition:a:0", "default",
        "-bsf:a:1", "aac_adtstoasc",
        "-metadata:s:a:1", "language=eng", "-disposition:a:1", "0",
        "-metadata:s:a:2", "language=und", "-disposition:a:2", "0",
        "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
        "-fs", "9000000000", "-f", "mp4", f"file:{output}",
    ]  # fmt: skip
    assert command.source == german
    assert command.output == output


def test_hevc_is_tagged_for_apple_players(files: tuple[Path, Path, Path]) -> None:
    root, german, english = files
    hevc = _media((_video(codec="hevc"),), (_audio(1),))
    argv = _merge(root, german, [MergeAudio(english, ENGLISH, 1, "eng")], video_analysis=hevc).argv
    assert argv[argv.index("-tag:v") + 1] == "hvc1"
    assert "-strict" not in argv
    dolby = DolbyVision(profile=8, level=6, rpu_present=True, base_layer_compatibility_id=1)
    vision = _media((_video(codec="hevc", dolby_vision=dolby),), (_audio(1),))
    argv = _merge(root, german, [MergeAudio(german, vision, 1, "deu")], video_analysis=vision).argv
    assert argv[argv.index("-strict") + 1] == "unofficial"


def test_merge_command_refusals(files: tuple[Path, Path, Path], tmp_path: Path) -> None:
    root, german, english = files
    audio = [MergeAudio(german, GERMAN, 1, "deu"), MergeAudio(english, ENGLISH, 1, "eng")]
    with pytest.raises(MediaCommandError, match="size limit"):
        _merge(root, german, audio, max_file_bytes=0)
    with pytest.raises(MediaCommandError, match="1 to 8 audio streams"):
        _merge(root, german, [])
    with pytest.raises(MediaCommandError, match="1 to 8 audio streams"):
        _merge(root, german, audio * (MAX_MERGE_AUDIO // 2 + 1))
    with pytest.raises(MediaCommandError, match="no video stream"):
        _merge(root, german, audio, video_analysis=_media((), (_audio(1),)))
    with pytest.raises(MediaCommandError, match="mpeg2video video cannot be joined"):
        _merge(root, german, audio, video_analysis=_media((_video(codec="mpeg2video"),)))
    with pytest.raises(MediaCommandError, match="stream 0 is not an audio stream"):
        _merge(root, german, [MergeAudio(german, GERMAN, 0, "deu")])
    dts = _media((_video(),), (_audio(1, "dts"),))
    with pytest.raises(MediaCommandError, match="dts audio cannot be joined"):
        _merge(root, german, [MergeAudio(german, dts, 1, "deu")])

    with pytest.raises(MediaPathError, match="absolute path"):
        _merge(root, german, audio, output="joined.mp4")
    with pytest.raises(MediaCommandError, match=r"is an \.mp4 file"):
        _merge(root, german, audio, output=root / "work" / "joined.mkv")
    with pytest.raises(MediaPathError, match="does not exist"):
        _merge(root, german, audio, output=root / "missing" / "joined.mp4")
    taken = root / "work" / "joined.mp4"
    taken.symlink_to(german)
    with pytest.raises(MediaPathError, match="must not exist yet"):
        _merge(root, german, audio)  # a link at the name is never written through
    percent = root / "100%"
    percent.mkdir()
    with pytest.raises(MediaPathError, match="'%'"):
        _merge(root, german, audio, output=percent / "joined.mp4")

    elsewhere = tmp_path / "elsewhere.mp4"
    elsewhere.write_bytes(b"not read")
    output = root / "work" / "other.mp4"
    with pytest.raises(MediaPathError):
        _merge(root, elsewhere, audio, output=output)
    with pytest.raises(MediaPathError):
        _merge(root, german, [MergeAudio(elsewhere, ENGLISH, 1, "eng")], output=output)
    link = root / "link.mp4"
    link.symlink_to(elsewhere)
    with pytest.raises(MediaPathError):
        _merge(root, link, audio, output=output)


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


async def test_identical_video_has_the_same_hash(
    pair: tuple[Path, Path, Path], media_tools: MediaTools
) -> None:
    root, german, english = pair
    first = await video_stream_hash(german, input_root=root, time_limit=60, tools=media_tools)
    assert len(first) == 64
    assert int(first, 16) >= 0
    assert await video_stream_hash(english, input_root=root, time_limit=60, tools=media_tools) == (
        first
    )

    # The same picture encoded again, or with another lead-in, is different video.
    encoded = root / "encoded.mp4"
    _ffmpeg(media_tools, "-i", str(german), "-c:v", "libx264", "-crf", "30", "-an", str(encoded))
    shifted = root / "shifted.mp4"
    _ffmpeg(media_tools, "-ss", "1", "-i", str(german), "-c", "copy", str(shifted))
    for other in (encoded, shifted):
        assert (
            await video_stream_hash(other, input_root=root, time_limit=60, tools=media_tools)
            != first
        )

    sound = root / "sound.m4a"
    _ffmpeg(media_tools, "-i", str(german), "-vn", "-c:a", "copy", str(sound))
    with pytest.raises(TranscodeError):
        await video_stream_hash(sound, input_root=root, time_limit=60, tools=media_tools)
    with pytest.raises(MediaPathError):
        await video_stream_hash(german, input_root=root / "work", time_limit=60, tools=media_tools)


async def test_joining_two_language_versions(
    pair: tuple[Path, Path, Path], media_tools: MediaTools
) -> None:
    root, german, english = pair
    german_analysis = await analyze_file(german, allowed_roots=[root], tools=media_tools)
    english_analysis = await analyze_file(english, allowed_roots=[root], tools=media_tools)
    output = root / "work" / "joined.mp4"
    command = build_audio_merge_command(
        german,
        german_analysis,
        [
            MergeAudio(german, german_analysis, german_analysis.audio_streams[0].index, "deu"),
            MergeAudio(english, english_analysis, english_analysis.audio_streams[0].index, "eng"),
        ],
        output,
        input_root=root,
        max_file_bytes=100_000_000,
        tools=media_tools,
    )
    await run_ffmpeg(command, time_limit=60)

    joined = await analyze_file(output, allowed_roots=[root], tools=media_tools)
    assert (len(joined.video_streams), len(joined.audio_streams)) == (1, 2)
    assert [stream.language for stream in joined.audio_streams] == ["deu", "eng"]
    assert [stream.disposition.default for stream in joined.audio_streams] == [True, False]
    assert joined.primary_audio == joined.audio_streams[0]
    assert german_analysis.duration_seconds is not None
    assert joined.duration_seconds is not None
    assert abs(joined.duration_seconds - german_analysis.duration_seconds) <= 0.5
    # The picture is the German file's, bit for bit.
    assert await video_stream_hash(
        output, input_root=root, time_limit=60, tools=media_tools
    ) == await video_stream_hash(german, input_root=root, time_limit=60, tools=media_tools)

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
    with pytest.raises(MediaPathError, match="must not exist yet"):
        build_audio_merge_command(
            german,
            german_analysis,
            [MergeAudio(english, english_analysis, 1, "eng")],
            output,
            input_root=root,
            max_file_bytes=100_000_000,
            tools=media_tools,
        )
    planted = root / "work" / "late.mp4"
    late = build_audio_merge_command(
        german,
        german_analysis,
        [MergeAudio(english, english_analysis, 1, "eng")],
        planted,
        input_root=root,
        max_file_bytes=100_000_000,
        tools=media_tools,
    )
    planted.write_bytes(b"someone else's")
    # FFmpeg 6.1 then exits with status 0 without writing: callers check the
    # joined file with analyze_file, which refuses this one.
    await run_ffmpeg(late, time_limit=60)
    assert planted.read_bytes() == b"someone else's"


async def test_audio_from_mpeg_ts_is_joined(
    pair: tuple[Path, Path, Path], media_tools: MediaTools
) -> None:
    """AAC in MPEG-TS has ADTS headers; the bitstream filter removes them for MP4."""
    root, german, english = pair
    transport = root / "english.ts"
    _ffmpeg(media_tools, "-i", str(english), "-c", "copy", "-f", "mpegts", str(transport))
    german_analysis = await analyze_file(german, allowed_roots=[root], tools=media_tools)
    ts_analysis = await analyze_file(transport, allowed_roots=[root], tools=media_tools)
    output = root / "work" / "joined.mp4"
    command = build_audio_merge_command(
        german,
        german_analysis,
        [
            MergeAudio(german, german_analysis, german_analysis.audio_streams[0].index, "deu"),
            MergeAudio(transport, ts_analysis, ts_analysis.audio_streams[0].index, "eng"),
        ],
        output,
        input_root=root,
        max_file_bytes=100_000_000,
        tools=media_tools,
    )
    await run_ffmpeg(command, time_limit=60)
    joined = await analyze_file(output, allowed_roots=[root], tools=media_tools)
    assert [stream.codec for stream in joined.audio_streams] == ["aac", "aac"]
    assert [stream.language for stream in joined.audio_streams] == ["deu", "eng"]
