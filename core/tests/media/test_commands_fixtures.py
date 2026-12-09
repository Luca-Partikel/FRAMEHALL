"""Work package M4 on real files: HLS output from generated media, checked with FFprobe.

Each test analyses a fixture, takes a playback decision, runs the FFmpeg
command built from it and validates the result: the playlist (RFC 8216
rules FRAMEHALL relies on), the streams FFprobe reads through the playlist,
and the joined init segment plus media segments analysed like any library
file. Frames are compared as grey-scale pixels where burned-in subtitles or
picture changes matter.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from framehall.media import (
    BASELINE_CAPABILITIES,
    HLS_INIT_SEGMENT,
    HLS_PLAYLIST,
    HLS_TIMELINE_OFFSET,
    AudioCodecSupport,
    ClientCapabilities,
    CodecStrings,
    FfmpegCommand,
    HdrFormat,
    HlsOptions,
    MediaAnalysis,
    MediaCommandError,
    MediaTools,
    PlaybackDecision,
    PlaybackMode,
    PlaybackRequest,
    ProgressParser,
    StreamAction,
    SubtitleDelivery,
    ToolResult,
    TranscodeSettings,
    VideoCodecSupport,
    analyze_file,
    build_hls_command,
    build_subtitle_command,
    codec_strings,
    decide_playback,
    hls_segment_name,
    run_ffmpeg,
    run_tool,
)
from tests.media.mp4boxes import add_dolby_vision_config

TIME_LIMIT = 120.0
WIDTH, HEIGHT = 320, 180
# FFprobe reports the end time as the duration of fragmented MP4 output, and
# output timestamps start at HLS_TIMELINE_OFFSET: a 2-second clip ends at 3.
LENGTH = 2.0 + HLS_TIMELINE_OFFSET

H264_BROWSER = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(VideoCodecSupport(codec="h264"),),
    audio_codecs=(AudioCodecSupport(codec="aac"),),
    subtitle_formats=("webvtt",),
)
NO_SUBTITLES = H264_BROWSER.model_copy(update={"subtitle_formats": ()})
HDR_TV = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(
        VideoCodecSupport(
            codec="hevc",
            max_bit_depth=10,
            dynamic_ranges=(HdrFormat.SDR, HdrFormat.HDR10, HdrFormat.HLG),
        ),
        VideoCodecSupport(codec="h264"),
    ),
    audio_codecs=(
        AudioCodecSupport(codec="aac", max_channels=8),
        AudioCodecSupport(codec="ac3", max_channels=6),
    ),
)
DOLBY_VISION_TV = HDR_TV.model_copy(
    update={
        "video_codecs": (
            VideoCodecSupport(
                codec="hevc",
                max_bit_depth=10,
                dynamic_ranges=(HdrFormat.SDR, HdrFormat.HDR10, HdrFormat.DOLBY_VISION),
            ),
        )
    }
)
HEVC_ENCODING = TranscodeSettings(video_encoders=("hevc", "h264"))


@dataclass(frozen=True)
class Run:
    analysis: MediaAnalysis
    decision: PlaybackDecision
    command: FfmpegCommand
    result: ToolResult
    output: Path


async def _stream(
    source: Path,
    library: Path,
    output: Path,
    tools: MediaTools,
    client: ClientCapabilities,
    request: PlaybackRequest | None = None,
    *,
    settings: TranscodeSettings | None = None,
    hls: HlsOptions | None = None,
    renditions: bool = False,
) -> Run:
    analysis = await analyze_file(source, allowed_roots=[library], tools=tools)
    # One audio stream unless a test asks for the renditions (they add tracks).
    request = (request or PlaybackRequest()).model_copy(update={"audio_renditions": renditions})
    decision = decide_playback(analysis, client, request, settings)
    _make_directory(output)
    command = build_hls_command(
        source,
        analysis,
        decision,
        output,
        allowed_roots=[library],
        tools=tools,
        hls=hls or HlsOptions(segment_seconds=1),
    )
    result = await run_ffmpeg(command, time_limit=TIME_LIMIT)
    return Run(analysis, decision, command, result, output)


def _segments(output: Path, *, first: int = 0, video: bool = True) -> list[Path]:
    """Check the playlist and return its segment files."""
    lines = (output / HLS_PLAYLIST).read_text(encoding="utf-8").splitlines()
    assert lines[0] == "#EXTM3U"
    assert "#EXT-X-VERSION:7" in lines
    # FFmpeg states it for video only; audio segments are always independent.
    assert ("#EXT-X-INDEPENDENT-SEGMENTS" in lines) is video
    assert f'#EXT-X-MAP:URI="{HLS_INIT_SEGMENT}"' in lines
    assert f"#EXT-X-MEDIA-SEQUENCE:{first}" in lines
    assert lines[-1] == "#EXT-X-ENDLIST"
    target = int(next(line for line in lines if line.startswith("#EXT-X-TARGETDURATION:"))[22:])
    durations = [float(line[8:].rstrip(",")) for line in lines if line.startswith("#EXTINF:")]
    names = [line for line in lines if line and not line.startswith("#")]
    assert names == [hls_segment_name(first + offset) for offset in range(len(names))]
    assert len(durations) == len(names) >= 1
    # RFC 8216 4.3.3.1: each duration, rounded, must not exceed the target.
    assert all(round(duration) <= target for duration in durations)
    assert not list(output.glob("*.tmp"))
    assert (output / HLS_INIT_SEGMENT).stat().st_size > 0
    segments = [output / name for name in names]
    assert all(segment.stat().st_size > 0 for segment in segments)
    return segments


def _join(output: Path, segments: list[Path]) -> Path:
    """The init segment and all media segments as one fragmented MP4 file."""
    joined = output / "joined.mp4"
    parts = [output / HLS_INIT_SEGMENT, *segments]
    joined.write_bytes(b"".join(part.read_bytes() for part in parts))
    return joined


async def _analyze_output(
    run: Run, tools: MediaTools, *, first: int = 0, video: bool = True
) -> MediaAnalysis:
    joined = _join(run.output, _segments(run.output, first=first, video=video))
    return await analyze_file(joined, allowed_roots=[run.output], tools=tools)


async def _ffprobe(tools: MediaTools, path: Path, *extra: str) -> dict[str, Any]:
    """FFprobe JSON for an output file or playlist (HLS input allowed here)."""
    argv = [
        tools.ffprobe,
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        *extra,
        str(path),
    ]
    result = await run_tool(argv, time_limit=TIME_LIMIT)
    assert result.returncode == 0, result.stderr_text()
    data: dict[str, Any] = json.loads(result.stdout)
    return data


async def _streams(tools: MediaTools, playlist: Path) -> dict[str, dict[str, Any]]:
    data = await _ffprobe(tools, playlist)
    return {stream["codec_type"]: stream for stream in data["streams"]}


def _make_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _single_segment_file(output: Path, segment: Path) -> Path:
    single = output / f"{segment.stem}.mp4"
    single.write_bytes((output / HLS_INIT_SEGMENT).read_bytes() + segment.read_bytes())
    return single


async def _first_frame_is_key(tools: MediaTools, output: Path, segment: Path) -> bool:
    single = _single_segment_file(output, segment)
    data = await _ffprobe(
        tools,
        single,
        "-select_streams",
        "v:0",
        "-read_intervals",
        "%+#1",
        "-show_entries",
        "frame=key_frame",
    )
    frames = data.get("frames", [])
    return bool(frames) and frames[0]["key_frame"] == 1


async def _grey_frame(
    tools: MediaTools, path: Path, seconds: float, size: tuple[int, int] = (WIDTH, HEIGHT)
) -> bytes:
    """One decoded frame as 8-bit luma, ``seconds`` after the start of ``path``."""
    argv = [
        tools.ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-ss",
        str(seconds),
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    result = await run_tool(argv, time_limit=TIME_LIMIT)
    assert result.returncode == 0, result.stderr_text()
    assert len(result.stdout) == size[0] * size[1]
    return result.stdout


def _region(frame: bytes, x0: int, y0: int, x1: int, y1: int) -> list[int]:
    return [frame[y * WIDTH + x] for y in range(y0, y1) for x in range(x0, x1)]


def _changed(a: bytes, b: bytes, x0: int, y0: int, x1: int, y1: int) -> int:
    pairs = zip(_region(a, x0, y0, x1, y1), _region(b, x0, y0, x1, y1), strict=True)
    return sum(abs(left - right) > 40 for left, right in pairs)


# --------------------------------------------------------------------------
# remux and direct stream


async def test_remux_copies_hevc_and_ac3(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["hevc_multi_mkv"], media_root, tmp_path / "hls", media_tools, HDR_TV
    )
    assert run.decision.mode is PlaybackMode.REMUX
    streams = await _streams(media_tools, run.output / HLS_PLAYLIST)
    assert streams["video"]["codec_name"] == "hevc"
    assert streams["video"]["codec_tag_string"] == "hvc1"
    assert streams["audio"]["codec_name"] == "ac3"
    assert streams["audio"]["channels"] == 6
    assert "subtitle" not in streams

    output = await _analyze_output(run, media_tools)
    assert output.duration_seconds == pytest.approx(LENGTH, abs=0.15)
    assert output.title is None  # source tags are not copied into segments
    video = output.primary_video
    assert video is not None
    assert (video.width, video.height) == (WIDTH, HEIGHT)
    assert [stream.codec for stream in output.audio_streams] == ["ac3"]
    for segment in _segments(run.output):
        assert await _first_frame_is_key(media_tools, run.output, segment)


async def test_remux_of_mpeg_ts_aac(
    test_media: dict[str, Path], media_tools: MediaTools, tmp_path: Path
) -> None:
    """AAC from MPEG-TS has ADTS headers, which the fMP4 muxer refuses unfiltered."""
    library = tmp_path / "library"
    library.mkdir()
    source = library / "h264_aac.ts"
    remux = [
        media_tools.ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(test_media["h264_aac_mp4"]),
        "-c",
        "copy",
        "-f",
        "mpegts",
        str(source),
    ]
    assert (await run_tool(remux, time_limit=TIME_LIMIT)).returncode == 0
    client = H264_BROWSER.model_copy(update={"containers": ("mp4",)})
    run = await _stream(source, library, tmp_path / "hls", media_tools, client)
    assert run.decision.mode is PlaybackMode.REMUX
    assert run.decision.audio is not None
    assert run.decision.audio.action is StreamAction.COPY
    streams = await _streams(media_tools, run.output / HLS_PLAYLIST)
    assert (streams["video"]["codec_name"], streams["audio"]["codec_name"]) == ("h264", "aac")


async def test_direct_stream_reencodes_audio_only(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    client = HDR_TV.model_copy(update={"audio_codecs": (AudioCodecSupport(codec="aac"),)})
    run = await _stream(
        test_media["hevc_multi_mkv"], media_root, tmp_path / "hls", media_tools, client
    )
    assert run.decision.mode is PlaybackMode.DIRECT_STREAM
    streams = await _streams(media_tools, run.output / HLS_PLAYLIST)
    assert streams["video"]["codec_name"] == "hevc"
    assert (streams["audio"]["codec_name"], streams["audio"]["channels"]) == ("aac", 2)
    assert int(streams["audio"]["sample_rate"]) == 48000


@pytest.mark.parametrize(
    ("codec", "source_stream", "channels", "codec_string"),
    [
        ("aac", 1, 6, "mp4a.40.2"),
        ("opus", 1, 6, "opus"),
        ("mp3", 1, 2, "mp4a.40.34"),
        ("ac3", 2, 2, "ac-3"),  # stream 1 is AC-3 already and would be copied
        ("eac3", 1, 6, "ec-3"),
        ("flac", 1, 6, "fLaC"),
    ],
)
async def test_audio_encoders(
    codec: str,
    source_stream: int,
    channels: int,
    codec_string: str,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    """Stream 1 is AC-3 5.1(side), a layout the Opus encoder refuses without help."""
    client = HDR_TV.model_copy(
        update={
            "audio_codecs": (AudioCodecSupport(codec=codec, max_channels=8),),
            "audio_track_selection": True,
        }
    )
    settings = TranscodeSettings(audio_encoders=(codec,))
    run = await _stream(
        test_media["hevc_multi_mkv"],
        media_root,
        tmp_path / "hls",
        media_tools,
        client,
        PlaybackRequest(audio_stream_index=source_stream),
        settings=settings,
    )
    assert run.decision.mode is PlaybackMode.DIRECT_STREAM
    audio = (await _streams(media_tools, run.output / HLS_PLAYLIST))["audio"]
    assert (audio["codec_name"], audio["channels"]) == (codec, channels)
    # Decoders name the surround pair "side" or "back"; both are 5.1.
    expected = {"5.1", "5.1(side)"} if channels == 6 else {"stereo"}
    assert audio["channel_layout"] in expected
    strings = codec_strings((run.output / HLS_INIT_SEGMENT).read_bytes())
    assert strings.codecs[1] == codec_string


# --------------------------------------------------------------------------
# video transcodes


@pytest.mark.parametrize(
    ("encoder", "tag", "codec_string"),
    [
        # High profile from libx264; x265 Main (progressive, frame-only); 8-bit AV1 and VP9.
        ("h264", "avc1", r"avc1\.6400[0-9a-f]{2}"),
        ("hevc", "hvc1", r"hvc1\.1\.6\.L\d+\.90"),
        ("av1", "av01", r"av01\.0\.\d{2}M\.08"),
        ("vp9", "vp09", r"vp09\.00\.\d{2}\.08"),
    ],
)
async def test_video_encoders(
    encoder: str,
    tag: str,
    codec_string: str,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    client = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec=encoder),),
        audio_codecs=(AudioCodecSupport(codec="aac"),),
    )
    settings = TranscodeSettings(video_encoders=(encoder,))
    run = await _stream(
        test_media["h264_aac_mp4"],
        media_root,
        tmp_path / "hls",
        media_tools,
        client,
        PlaybackRequest(max_height=144),
        settings=settings,
    )
    assert run.decision.mode is PlaybackMode.TRANSCODE
    streams = await _streams(media_tools, run.output / HLS_PLAYLIST)
    video = streams["video"]
    assert (video["codec_name"], video["codec_tag_string"]) == (encoder, tag)
    assert (video["width"], video["height"]) == (256, 144)
    assert run.command.video_size == (256, 144)
    assert streams["audio"]["codec_name"] == "aac"

    segments = _segments(run.output)
    assert len(segments) == 2  # 2 s cut into 1 s segments at forced keyframes
    for segment in segments:
        assert await _first_frame_is_key(media_tools, run.output, segment)
    output = await _analyze_output(run, media_tools)
    assert output.duration_seconds == pytest.approx(LENGTH, abs=0.15)
    strings = codec_strings((run.output / HLS_INIT_SEGMENT).read_bytes())
    assert re.fullmatch(codec_string, strings.codecs[0])
    assert strings.codecs[1] == "mp4a.40.2"
    video_output = output.primary_video
    assert video_output is not None
    if encoder in ("h264", "hevc"):
        # The level in the string is the one FFprobe reports for the stream.
        level = video_output.level
        assert level is not None
        expected_level = f"{level:02x}" if encoder == "h264" else f"L{level}"
        assert expected_level in strings.codecs[0]


async def test_transcode_from_vp9_webm_for_a_browser(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["vp9_opus_webm"], media_root, tmp_path / "hls", media_tools, H264_BROWSER
    )
    assert run.decision.mode is PlaybackMode.TRANSCODE
    streams = await _streams(media_tools, run.output / HLS_PLAYLIST)
    assert streams["video"]["codec_name"] == "h264"
    assert streams["video"]["pix_fmt"] == "yuv420p"
    assert streams["audio"]["codec_name"] == "aac"


async def test_progress_is_reported(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["h264_aac_mp4"],
        media_root,
        tmp_path / "hls",
        media_tools,
        H264_BROWSER,
        PlaybackRequest(max_height=144),
        hls=HlsOptions(segment_seconds=1, progress=True),
    )
    parser = ProgressParser()
    snapshots = [
        snapshot
        for line in run.result.stdout.decode().splitlines()
        if (snapshot := parser.feed(line)) is not None
    ]
    assert snapshots
    assert snapshots[-1].finished
    assert not any(snapshot.finished for snapshot in snapshots[:-1])
    assert snapshots[-1].frame == 50
    assert snapshots[-1].out_time_seconds == pytest.approx(2.0, abs=0.1)


async def test_deinterlacing_mpeg2(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["mpeg2_interlaced_ts"], media_root, tmp_path / "hls", media_tools, H264_BROWSER
    )
    assert run.decision.video is not None
    assert run.decision.video.deinterlace
    output = await _analyze_output(run, media_tools)
    video = output.primary_video
    assert video is not None
    assert video.interlaced is False
    data = await _ffprobe(media_tools, run.output / "joined.mp4", "-count_frames")
    assert int(data["streams"][0]["nb_read_frames"]) == 50  # one frame per source frame
    assert data["streams"][0]["field_order"] == "progressive"


@pytest.mark.parametrize("fixture", ["hdr10_hevc_mkv", "hlg_hevc_mkv"])
async def test_tone_mapping_to_sdr(
    fixture: str,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    run = await _stream(
        test_media[fixture], media_root, tmp_path / "hls", media_tools, H264_BROWSER
    )
    assert run.decision.video is not None
    assert run.decision.video.tone_map
    video = (await _streams(media_tools, run.output / HLS_PLAYLIST))["video"]
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["color_transfer"], video["color_primaries"]) == ("bt709", "bt709")
    output = await _analyze_output(run, media_tools)
    assert output.primary_video is not None
    assert output.primary_video.hdr_format is HdrFormat.SDR


async def test_hdr10_is_kept_when_reencoding_hevc(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["hdr10_hevc_mkv"],
        media_root,
        tmp_path / "hls",
        media_tools,
        HDR_TV,
        PlaybackRequest(max_height=144),
        settings=HEVC_ENCODING,
    )
    assert run.decision.video is not None
    assert run.decision.video.action is StreamAction.TRANSCODE
    assert run.decision.video.dynamic_range is HdrFormat.HDR10
    output = await _analyze_output(run, media_tools)
    video, source = output.primary_video, run.analysis.primary_video
    assert video is not None
    assert source is not None
    assert (video.codec, video.codec_tag, video.bit_depth) == ("hevc", "hvc1", 10)
    assert (video.width, video.height) == (256, 144)
    assert video.hdr_format is HdrFormat.HDR10
    assert video.mastering_display == source.mastering_display
    assert video.content_light_level == source.content_light_level


@pytest.mark.parametrize(("encoder", "tag"), [("av1", "av01"), ("vp9", "vp09")])
async def test_hdr10_is_kept_when_reencoding_av1_and_vp9(
    encoder: str,
    tag: str,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    client = HDR_TV.model_copy(
        update={
            "video_codecs": (
                VideoCodecSupport(
                    codec=encoder, max_bit_depth=10, dynamic_ranges=(HdrFormat.SDR, HdrFormat.HDR10)
                ),
            )
        }
    )
    run = await _stream(
        test_media["hdr10_hevc_mkv"],
        media_root,
        tmp_path / "hls",
        media_tools,
        client,
        settings=TranscodeSettings(video_encoders=(encoder,)),
    )
    assert run.decision.video is not None
    assert run.decision.video.dynamic_range is HdrFormat.HDR10
    output = await _analyze_output(run, media_tools)
    video = output.primary_video
    assert video is not None
    assert (video.codec, video.codec_tag, video.bit_depth) == (encoder, tag, 10)
    assert video.hdr_format is HdrFormat.HDR10
    assert (video.color_primaries, video.color_transfer) == ("bt2020", "smpte2084")


async def test_hlg_is_kept_when_reencoding_hevc(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["hlg_hevc_mkv"],
        media_root,
        tmp_path / "hls",
        media_tools,
        HDR_TV,
        PlaybackRequest(max_height=144),
        settings=HEVC_ENCODING,
    )
    output = await _analyze_output(run, media_tools)
    video = output.primary_video
    assert video is not None
    assert (video.codec, video.bit_depth, video.hdr_format) == ("hevc", 10, HdrFormat.HLG)
    assert video.color_transfer == "arib-std-b67"


async def test_audio_only_file(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(test_media["flac"], media_root, tmp_path / "hls", media_tools, H264_BROWSER)
    assert run.decision.mode is PlaybackMode.TRANSCODE
    assert run.command.video_size is None
    streams = await _streams(media_tools, run.output / HLS_PLAYLIST)
    assert set(streams) == {"audio"}
    assert streams["audio"]["codec_name"] == "aac"
    output = await _analyze_output(run, media_tools, video=False)
    assert output.duration_seconds == pytest.approx(LENGTH, abs=0.15)


# --------------------------------------------------------------------------
# rotation and Dolby Vision


async def test_rotated_video(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["h264_rotated_mp4"]
    transcoded = await _stream(
        source,
        media_root,
        tmp_path / "transcode",
        media_tools,
        H264_BROWSER,
        PlaybackRequest(max_height=144),
    )
    assert transcoded.command.video_size == (144, 256)
    output = await _analyze_output(transcoded, media_tools)
    video = output.primary_video
    assert video is not None
    assert (video.width, video.height, video.rotation) == (144, 256, 0)

    copied = await _stream(
        source,
        media_root,
        tmp_path / "remux",
        media_tools,
        BASELINE_CAPABILITIES,
        PlaybackRequest(allow_direct_play=False),
    )
    assert copied.command.video_size == (180, 320)
    output = await _analyze_output(copied, media_tools)
    video = output.primary_video
    assert video is not None
    assert (video.width, video.height, video.rotation) == (320, 180, 90)


@pytest.mark.parametrize(
    ("profile", "compatibility", "tag", "codecs", "supplemental"),
    [
        (8, 1, "hvc1", "hvc1.2.4.L60.90", ("dvh1.08.06/db1p",)),
        (5, 0, "dvh1", "dvh1.05.06", ()),
    ],
)
async def test_dolby_vision_signalling_is_kept(
    profile: int,
    compatibility: int,
    tag: str,
    codecs: str,
    supplemental: tuple[str, ...],
    test_media: dict[str, Path],
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    plain = tmp_path / "hdr10.mp4"
    remux = [
        media_tools.ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(test_media["hdr10_hevc_mkv"]),
        "-map",
        "0:v",
        "-c",
        "copy",
        "-tag:v",
        "hvc1",
        str(plain),
    ]
    assert (await run_tool(remux, time_limit=TIME_LIMIT)).returncode == 0
    source = library / "dolby_vision.mp4"
    add_dolby_vision_config(plain, source, profile=profile, level=6, compatibility_id=compatibility)

    run = await _stream(
        source,
        library,
        tmp_path / "hls",
        media_tools,
        DOLBY_VISION_TV,
        PlaybackRequest(allow_direct_play=False),
    )
    assert run.analysis.primary_video is not None
    assert run.analysis.primary_video.hdr_format is HdrFormat.DOLBY_VISION
    assert run.decision.mode is PlaybackMode.REMUX
    output = await _analyze_output(run, media_tools)
    video = output.primary_video
    assert video is not None
    assert video.codec_tag == tag
    assert video.hdr_format is HdrFormat.DOLBY_VISION
    assert video.dolby_vision is not None
    assert video.dolby_vision.profile == profile
    assert video.dolby_vision.base_layer_compatibility_id == compatibility
    strings = codec_strings((run.output / HLS_INIT_SEGMENT).read_bytes())
    assert strings == CodecStrings(codecs=(codecs,), supplemental=supplemental)


# --------------------------------------------------------------------------
# seeking


async def test_seek_in_a_remux(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["h264_aac_mp4"],
        media_root,
        tmp_path / "hls",
        media_tools,
        BASELINE_CAPABILITIES,
        PlaybackRequest(allow_direct_play=False),
        hls=HlsOptions(segment_seconds=1, start_segment=1),
    )
    assert run.decision.mode is PlaybackMode.REMUX
    await _check_seek(run, media_tools)


async def test_seek_in_a_transcode(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["h264_aac_mp4"],
        media_root,
        tmp_path / "hls",
        media_tools,
        H264_BROWSER,
        PlaybackRequest(max_height=144),
        hls=HlsOptions(segment_seconds=1, start_segment=1),
    )
    segments = _segments(run.output, first=1)
    assert [segment.name for segment in segments] == ["segment_00001.m4s"]
    await _check_seek(run, media_tools)


async def _check_seek(run: Run, tools: MediaTools) -> None:
    """Output time continues the film's time from the first segment written."""
    joined = _join(run.output, _segments(run.output, first=1))
    streams = {s["codec_type"]: s for s in (await _ffprobe(tools, joined))["streams"]}
    start = 1.0 + HLS_TIMELINE_OFFSET
    assert float(streams["video"]["start_time"]) == pytest.approx(start, abs=0.01)
    # FFprobe gives the end time as duration here: the film's end.
    assert float(streams["video"]["duration"]) == pytest.approx(LENGTH, abs=0.05)
    # Copied audio starts with the packet stored next to the video keyframe.
    assert start - 0.2 <= float(streams["audio"]["start_time"]) <= start + 0.01


# --------------------------------------------------------------------------
# subtitles


@pytest.mark.parametrize("subtitle_index", [3, 4], ids=["srt", "ass"])
async def test_text_subtitles_are_burned_in(
    subtitle_index: int,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    source = test_media["hevc_multi_mkv"]
    burned = await _stream(
        source,
        media_root,
        tmp_path / "burned",
        media_tools,
        NO_SUBTITLES,
        PlaybackRequest(subtitle_stream_index=subtitle_index),
    )
    assert burned.decision.subtitle is not None
    assert burned.decision.subtitle.delivery is SubtitleDelivery.BURN_IN
    plain = await _stream(source, media_root, tmp_path / "plain", media_tools, NO_SUBTITLES)

    with_text = await _grey_frame(media_tools, _join(burned.output, _segments(burned.output)), 0.5)
    without = await _grey_frame(media_tools, _join(plain.output, _segments(plain.output)), 0.5)
    assert _changed(with_text, without, 0, 120, WIDTH, HEIGHT) > 200  # text near the bottom
    assert _changed(with_text, without, 0, 0, WIDTH, 90) < 100


async def test_text_subtitles_keep_their_timing_after_a_seek(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["hevc_multi_mkv"]
    request = PlaybackRequest(subtitle_stream_index=4)
    from_start = await _stream(
        source, media_root, tmp_path / "start", media_tools, NO_SUBTITLES, request
    )
    seeked = await _stream(
        source,
        media_root,
        tmp_path / "seek",
        media_tools,
        NO_SUBTITLES,
        request,
        hls=HlsOptions(segment_seconds=1, start_segment=1),
    )
    plain = await _stream(
        source,
        media_root,
        tmp_path / "plain",
        media_tools,
        NO_SUBTITLES,
        hls=HlsOptions(segment_seconds=1, start_segment=1),
    )
    # 1.5 s into the film: the second cue, in all three outputs at the same time
    reference = await _grey_frame(
        media_tools, _join(from_start.output, _segments(from_start.output)), 1.5
    )
    after_seek = await _grey_frame(
        media_tools, _join(seeked.output, _segments(seeked.output, first=1)), 0.5
    )
    no_text = await _grey_frame(
        media_tools, _join(plain.output, _segments(plain.output, first=1)), 0.5
    )
    assert _changed(after_seek, no_text, 0, 120, WIDTH, HEIGHT) > 200
    assert _changed(after_seek, reference, 0, 120, WIDTH, HEIGHT) < 100


async def test_picture_subtitles_are_burned_in(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    run = await _stream(
        test_media["h264_pgs_mkv"],
        media_root,
        tmp_path / "hls",
        media_tools,
        H264_BROWSER,
        PlaybackRequest(subtitle_stream_index=1),
    )
    assert run.decision.subtitle is not None
    assert run.decision.subtitle.delivery is SubtitleDelivery.BURN_IN
    joined = _join(run.output, _segments(run.output))
    first = await _grey_frame(media_tools, joined, 0.5)
    second = await _grey_frame(media_tools, joined, 1.5)
    # Cue 1: white box at x 80-240, y 140-164; cue 2: grey box at x 40-104, y 10-30.
    assert min(_region(first, 84, 144, 236, 160)) > 200
    assert min(_region(second, 84, 144, 236, 160)) < 200
    grey = _region(second, 44, 13, 100, 27)
    assert max(grey) - min(grey) < 30
    assert 100 < sum(grey) / len(grey) < 160


async def test_awkward_names_reach_ffmpeg_intact(
    test_media: dict[str, Path], media_tools: MediaTools, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    source = library / 'Film: "Teil" 2 [it\'s], 100%; ok' / "Film, it's [2] a=b;c\\d%.mkv"
    source.parent.mkdir(parents=True)
    shutil.copyfile(test_media["hevc_multi_mkv"], source)
    output = tmp_path / "out [x]; it's, a=b"
    run = await _stream(
        source, library, output, media_tools, NO_SUBTITLES, PlaybackRequest(subtitle_stream_index=4)
    )
    assert run.decision.mode is PlaybackMode.TRANSCODE
    analysis = await _analyze_output(run, media_tools)
    assert analysis.duration_seconds == pytest.approx(LENGTH, abs=0.15)


@pytest.mark.parametrize(
    ("fixture", "stream", "output_format", "header", "text"),
    [
        ("hevc_multi_mkv", 3, "webvtt", "WEBVTT", "Hello from FRAMEHALL."),
        ("hevc_multi_mkv", 4, "webvtt", "WEBVTT", "Grüße von FRAMEHALL."),
        ("hevc_multi_mkv", 4, "ass", "[Script Info]", "Zweite Zeile."),
        ("h264_mov_text_m4v", 2, "webvtt", "WEBVTT", "Your Personal Cinema."),
        ("vp9_opus_webm", 2, "srt", "1\n00:00:00,0", "Bonjour de FRAMEHALL."),
        ("srt", 0, "webvtt", "WEBVTT", "Your Personal Cinema."),
        ("vtt", 0, "srt", "1\n", "Deuxième réplique."),
        ("ass", 0, "webvtt", "WEBVTT", "Grüße von FRAMEHALL."),
    ],
)
async def test_subtitle_conversion(
    fixture: str,
    stream: int,
    output_format: str,
    header: str,
    text: str,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    source = test_media[fixture]
    analysis = await analyze_file(source, allowed_roots=[media_root], tools=media_tools)
    target = tmp_path / f"subtitles.{output_format}"
    command = build_subtitle_command(
        source,
        analysis,
        stream,
        target,
        allowed_roots=[media_root],
        output_format=output_format,
        tools=media_tools,
    )
    await run_ffmpeg(command, time_limit=TIME_LIMIT)
    content = target.read_text(encoding="utf-8")
    assert content.startswith(header)
    assert text in content


async def test_picture_subtitles_cannot_become_text(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["h264_pgs_mkv"]
    analysis = await analyze_file(source, allowed_roots=[media_root], tools=media_tools)
    with pytest.raises(MediaCommandError, match="pictures"):
        build_subtitle_command(
            source, analysis, 1, tmp_path / "x.vtt", allowed_roots=[media_root], tools=media_tools
        )


async def test_originals_are_not_modified(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["hevc_multi_mkv"]
    before = (source.read_bytes(), source.stat().st_mtime_ns)
    await _stream(source, media_root, tmp_path / "remux", media_tools, HDR_TV)
    await _stream(
        source,
        media_root,
        tmp_path / "burn",
        media_tools,
        NO_SUBTITLES,
        PlaybackRequest(subtitle_stream_index=4),
    )
    analysis = await analyze_file(source, allowed_roots=[media_root], tools=media_tools)
    command = build_subtitle_command(
        source, analysis, 3, tmp_path / "eng.vtt", allowed_roots=[media_root], tools=media_tools
    )
    await run_ffmpeg(command, time_limit=TIME_LIMIT)
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before
