"""Work package M2: FFprobe analysis of every generated test file."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from framehall.media import (
    HdrFormat,
    MediaAnalysis,
    MediaKind,
    MediaTools,
    analyze_file,
)
from tests.fixtures.media import CATALOG, names_with_tag


@dataclass(frozen=True)
class Video:
    codec: str
    width: int
    height: int
    frame_rate: str
    bit_depth: int
    hdr: HdrFormat = HdrFormat.SDR
    interlaced: bool | None = False
    codec_tag: str | None = None
    rotation: int = 0


@dataclass(frozen=True)
class Audio:
    codec: str
    channels: int
    language: str | None = None
    default: bool = False
    title: str | None = None
    sample_rate: int = 48000
    bit_depth: int | None = None


@dataclass(frozen=True)
class Subtitle:
    codec: str
    language: str | None
    forced: bool = False
    title: str | None = None
    text_based: bool = True


@dataclass(frozen=True)
class Expected:
    kind: MediaKind
    container: str
    video: tuple[Video, ...] = ()
    audio: tuple[Audio, ...] = ()
    subtitles: tuple[Subtitle, ...] = ()
    chapters: tuple[str, ...] = ()
    attached_pictures: int = 0
    title: str | None = None
    duration: float | None = 2.0
    format_names: tuple[str, ...] = field(default=())


EXPECTED: dict[str, Expected] = {
    "h264_aac_mp4": Expected(
        kind=MediaKind.VIDEO,
        container="mp4",
        video=(Video("h264", 320, 180, "25/1", 8, codec_tag="avc1"),),
        audio=(Audio("aac", 2, "eng", default=True),),
        title="FRAMEHALL H.264 sample",
    ),
    "h264_pgs_mkv": Expected(
        kind=MediaKind.VIDEO,
        container="matroska",
        video=(Video("h264", 320, 180, "25/1", 8),),
        subtitles=(Subtitle("hdmv_pgs_subtitle", "eng", text_based=False),),
    ),
    "h264_bframes_gop_mp4": Expected(
        kind=MediaKind.VIDEO,
        container="mp4",
        video=(Video("h264", 160, 90, "50/1", 8, codec_tag="avc1"),),
        audio=(Audio("aac", 1, default=True),),
        duration=32.0,
    ),
    "h264_irregular_gop_mkv": Expected(
        kind=MediaKind.VIDEO,
        container="matroska",
        video=(Video("h264", 160, 90, "50/1", 8),),
        audio=(Audio("aac", 1),),
        duration=32.0,
    ),
    "h264_rotated_mp4": Expected(
        kind=MediaKind.VIDEO,
        container="mp4",
        video=(Video("h264", 320, 180, "25/1", 8, codec_tag="avc1", rotation=90),),
    ),
    "hevc_multi_mkv": Expected(
        kind=MediaKind.VIDEO,
        container="matroska",
        video=(Video("hevc", 320, 180, "24/1", 8),),
        audio=(
            Audio("ac3", 6, "eng", default=True, title="English 5.1"),
            Audio("aac", 2, "deu", default=False, title="Deutsch Stereo"),
        ),
        subtitles=(
            Subtitle("subrip", "eng"),
            Subtitle("ass", "deu", forced=True, title="Deutsch (forced)"),
        ),
        chapters=("Opening", "Ending"),
        title="FRAMEHALL HEVC sample",
    ),
    "vp9_opus_webm": Expected(
        kind=MediaKind.VIDEO,
        container="webm",
        video=(Video("vp9", 320, 180, "25/1", 8),),
        audio=(Audio("opus", 2, "fra"),),
        subtitles=(Subtitle("webvtt", "fra"),),
    ),
    "prores_pcm_mov": Expected(
        kind=MediaKind.VIDEO,
        container="mov",
        video=(Video("prores", 320, 180, "25/1", 10, codec_tag="apco"),),
        audio=(Audio("pcm_s16le", 2, default=True, bit_depth=16),),
    ),
    "h264_mov_text_m4v": Expected(
        kind=MediaKind.VIDEO,
        container="m4v",
        video=(Video("h264", 320, 180, "25/1", 8, codec_tag="avc1"),),
        audio=(Audio("aac", 2, "eng", default=True),),
        subtitles=(Subtitle("mov_text", "eng"),),
    ),
    "mpeg2_interlaced_ts": Expected(
        kind=MediaKind.VIDEO,
        container="mpegts",
        video=(Video("mpeg2video", 320, 180, "25/1", 8, interlaced=True),),
        audio=(Audio("mp2", 2, "deu"),),
    ),
    "mpeg4_mp3_avi": Expected(
        kind=MediaKind.VIDEO,
        container="avi",
        video=(Video("mpeg4", 320, 180, "25/1", 8, interlaced=None, codec_tag="XVID"),),
        audio=(Audio("mp3", 2),),
    ),
    "hdr10_hevc_mkv": Expected(
        kind=MediaKind.VIDEO,
        container="matroska",
        video=(Video("hevc", 320, 180, "24/1", 10, hdr=HdrFormat.HDR10),),
        audio=(Audio("eac3", 6, "eng"),),
    ),
    "hlg_hevc_mkv": Expected(
        kind=MediaKind.VIDEO,
        container="matroska",
        video=(Video("hevc", 320, 180, "50/1", 10, hdr=HdrFormat.HLG),),
    ),
    "mp3_cover": Expected(
        kind=MediaKind.AUDIO,
        container="mp3",
        audio=(Audio("mp3", 2, sample_rate=44100),),
        attached_pictures=1,
        title="FRAMEHALL Tone",
    ),
    "flac": Expected(
        kind=MediaKind.AUDIO,
        container="flac",
        audio=(Audio("flac", 2, sample_rate=44100, bit_depth=16),),
    ),
    "alac_m4a": Expected(
        kind=MediaKind.AUDIO,
        container="m4a",
        audio=(Audio("alac", 2, default=True, sample_rate=44100, bit_depth=16),),
    ),
    "wav_pcm24": Expected(
        kind=MediaKind.AUDIO,
        container="wav",
        audio=(Audio("pcm_s24le", 2, bit_depth=24),),
    ),
    "aac_m4a": Expected(
        kind=MediaKind.AUDIO,
        container="m4a",
        audio=(Audio("aac", 2, default=True),),
    ),
    "opus_ogg": Expected(
        kind=MediaKind.AUDIO,
        container="ogg",
        audio=(Audio("opus", 2),),
    ),
    "srt": Expected(
        kind=MediaKind.SUBTITLE,
        container="srt",
        subtitles=(Subtitle("subrip", None),),
        duration=None,
    ),
    "vtt": Expected(
        kind=MediaKind.SUBTITLE,
        container="webvtt",
        subtitles=(Subtitle("webvtt", None),),
        duration=None,
    ),
    "ass": Expected(
        kind=MediaKind.SUBTITLE,
        container="ass",
        subtitles=(Subtitle("ass", None),),
        duration=None,
    ),
}


def test_every_readable_fixture_has_expectations() -> None:
    readable = {fixture.name for fixture in CATALOG} - set(names_with_tag("corrupt"))
    assert set(EXPECTED) == readable


async def _analyze(path: Path, root: Path, tools: MediaTools) -> MediaAnalysis:
    return await analyze_file(path, allowed_roots=[root], tools=tools)


@pytest.mark.parametrize("name", sorted(EXPECTED))
async def test_fixture_analysis(
    name: str, test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    expected = EXPECTED[name]
    path = test_media[name]
    analysis = await _analyze(path, media_root, media_tools)

    assert analysis.media_kind is expected.kind
    assert analysis.container == expected.container
    assert analysis.size_bytes == path.stat().st_size
    assert analysis.title == expected.title
    assert analysis.warnings == ()
    assert analysis.format_names
    if expected.duration is None:
        assert analysis.duration_seconds is None
    else:
        assert analysis.duration_seconds == pytest.approx(expected.duration, abs=0.1)
        assert analysis.bitrate is not None
        assert analysis.bitrate > 0

    assert len(analysis.video_streams) == len(expected.video)
    for stream, video in zip(analysis.video_streams, expected.video, strict=True):
        assert stream.codec == video.codec
        assert (stream.width, stream.height) == (video.width, video.height)
        assert str(stream.frame_rate) == video.frame_rate
        assert stream.bit_depth == video.bit_depth
        assert stream.hdr_format is video.hdr
        assert stream.interlaced is video.interlaced
        assert stream.codec_tag == video.codec_tag
        assert stream.rotation == video.rotation
        assert stream.dolby_vision is None

    assert len(analysis.audio_streams) == len(expected.audio)
    for audio_stream, audio in zip(analysis.audio_streams, expected.audio, strict=True):
        assert audio_stream.codec == audio.codec
        assert audio_stream.channels == audio.channels
        assert audio_stream.language == audio.language
        assert audio_stream.title == audio.title
        assert audio_stream.disposition.default is audio.default
        assert audio_stream.sample_rate == audio.sample_rate
        assert audio_stream.bit_depth == audio.bit_depth

    assert len(analysis.subtitle_streams) == len(expected.subtitles)
    for subtitle_stream, subtitle in zip(
        analysis.subtitle_streams, expected.subtitles, strict=True
    ):
        assert subtitle_stream.codec == subtitle.codec
        assert subtitle_stream.language == subtitle.language
        assert subtitle_stream.disposition.forced is subtitle.forced
        assert subtitle_stream.title == subtitle.title
        assert subtitle_stream.text_based is subtitle.text_based

    assert tuple(chapter.title for chapter in analysis.chapters) == expected.chapters
    assert len(analysis.attached_pictures) == expected.attached_pictures


async def test_stream_indexes_follow_the_file(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    analysis = await _analyze(test_media["hevc_multi_mkv"], media_root, media_tools)
    assert [s.index for s in analysis.video_streams] == [0]
    assert [s.index for s in analysis.audio_streams] == [1, 2]
    assert [s.index for s in analysis.subtitle_streams] == [3, 4]
    assert analysis.primary_audio is not None
    assert analysis.primary_audio.index == 1
    assert analysis.audio_streams[0].channel_layout is not None
    assert analysis.audio_streams[0].channel_layout.startswith("5.1")
    chapters = analysis.chapters
    assert [(c.start_seconds, c.end_seconds) for c in chapters] == [(0.0, 1.0), (1.0, 2.0)]


async def test_hdr10_static_metadata(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    analysis = await _analyze(test_media["hdr10_hevc_mkv"], media_root, media_tools)
    video = analysis.primary_video
    assert video is not None
    assert analysis.is_hdr
    assert video.color_primaries == "bt2020"
    assert video.color_transfer == "smpte2084"
    assert video.color_space == "bt2020nc"
    assert video.pixel_format == "yuv420p10le"
    assert video.profile == "Main 10"
    assert video.mastering_display is not None
    assert video.mastering_display.max_luminance == pytest.approx(1000.0)
    assert video.mastering_display.min_luminance == pytest.approx(0.0001)
    assert video.mastering_display.red_x == pytest.approx(0.68)
    assert video.mastering_display.white_point_y == pytest.approx(0.329)
    assert video.content_light_level is not None
    assert video.content_light_level.max_content == 1000
    assert video.content_light_level.max_average == 400


async def test_hlg_has_no_static_metadata_probe(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    analysis = await _analyze(test_media["hlg_hevc_mkv"], media_root, media_tools)
    video = analysis.primary_video
    assert video is not None
    assert video.hdr_format is HdrFormat.HLG
    assert video.color_transfer == "arib-std-b67"
    assert video.mastering_display is None
    assert analysis.audio_streams == ()


async def test_cover_art_is_not_a_video_stream(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    analysis = await _analyze(test_media["mp3_cover"], media_root, media_tools)
    assert analysis.media_kind is MediaKind.AUDIO
    assert analysis.video_streams == ()
    (cover,) = analysis.attached_pictures
    assert cover.codec == "mjpeg"
    assert cover.disposition.attached_picture
    assert analysis.tags["artist"] == "FRAMEHALL"
    assert analysis.tags["album"] == "Test Media"


async def test_unusual_file_names_are_read_as_files(
    test_media: dict[str, Path], media_tools: MediaTools, tmp_path: Path
) -> None:
    """Names with a leading dash, a colon, spaces and non-ASCII text are not options or URLs."""
    for name in ("-i.mp4", "http:example.mp4", "concat:a|b.mp4", "Fïlm (2026) \u2013 Teil 1.mp4"):
        target = tmp_path / name
        shutil.copyfile(test_media["h264_aac_mp4"], target)
        analysis = await analyze_file(target, allowed_roots=[tmp_path], tools=media_tools)
        assert analysis.container == "mp4", name
        assert analysis.primary_video is not None


async def test_analysis_does_not_modify_the_file(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    path = test_media["hevc_multi_mkv"]
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    await _analyze(path, media_root, media_tools)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


async def test_analysis_round_trips_through_json(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    for name in ("hevc_multi_mkv", "hdr10_hevc_mkv", "mp3_cover"):
        analysis = await _analyze(test_media[name], media_root, media_tools)
        restored = MediaAnalysis.model_validate_json(analysis.model_dump_json())
        assert restored == analysis
