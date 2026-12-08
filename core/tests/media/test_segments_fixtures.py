"""Segment plans, playlists and codec strings against what FFmpeg really writes.

The plans must predict FFmpeg's segments exactly: a player that loads the
full-length playlist asks for segment N and expects the time the playlist
promised. Each test runs the M4 command on a fixture and compares.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from framehall.media import (
    HLS_INIT_SEGMENT,
    HLS_PLAYLIST,
    AudioCodecSupport,
    ClientCapabilities,
    HdrFormat,
    HlsOptions,
    KeyframeIndex,
    KeyframeSource,
    MediaAnalysis,
    MediaTools,
    PlaybackDecision,
    PlaybackMode,
    PlaybackRequest,
    SegmentPlan,
    TranscodeSettings,
    VideoCodecSupport,
    analyze_file,
    build_hls_command,
    codec_strings,
    decide_playback,
    fixed_segment_plan,
    keyframe_segment_plan,
    media_playlist,
    read_keyframes,
    run_ffmpeg,
    run_tool,
)
from framehall.media import segments as segments_module
from framehall.media.containers import index_keyframe_times
from tests.fixtures.media import IRREGULAR_KEYFRAMES

TIME_LIMIT = 120.0
H264_CLIENT = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(VideoCodecSupport(codec="h264"),),
    audio_codecs=(AudioCodecSupport(codec="aac"),),
)
HEVC_CLIENT = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(
        VideoCodecSupport(
            codec="hevc", max_bit_depth=10, dynamic_ranges=(HdrFormat.SDR, HdrFormat.HDR10)
        ),
    ),
    audio_codecs=(
        AudioCodecSupport(codec="aac", max_channels=8),
        AudioCodecSupport(codec="ac3", max_channels=6),
        AudioCodecSupport(codec="eac3", max_channels=8),
    ),
)


async def _run(
    source: Path,
    library: Path,
    output: Path,
    tools: MediaTools,
    client: ClientCapabilities,
    *,
    seconds: int,
    settings: TranscodeSettings | None = None,
) -> tuple[MediaAnalysis, PlaybackDecision]:
    analysis = await analyze_file(source, allowed_roots=[library], tools=tools)
    decision = decide_playback(analysis, client, PlaybackRequest(), settings)
    _make_directory(output)
    command = build_hls_command(
        source,
        analysis,
        decision,
        output,
        allowed_roots=[library],
        tools=tools,
        hls=HlsOptions(segment_seconds=seconds),
    )
    await run_ffmpeg(command, time_limit=TIME_LIMIT)
    return analysis, decision


def _make_directory(path: Path) -> None:
    path.mkdir()


def _ffmpeg_durations(output: Path) -> list[float]:
    lines = (output / HLS_PLAYLIST).read_text(encoding="utf-8").splitlines()
    return [float(line[8:].rstrip(",")) for line in lines if line.startswith("#EXTINF:")]


def _assert_plan_matches(plan: SegmentPlan, output: Path, tolerance: float) -> None:
    written = _ffmpeg_durations(output)
    assert len(written) == plan.count
    assert list(plan.durations[:-1]) == pytest.approx(written[:-1], abs=tolerance)
    # FFmpeg sums packet durations for the last one; the plan uses the file's end.
    assert plan.durations[-1] == pytest.approx(written[-1], abs=0.1)


def _end(analysis: MediaAnalysis) -> float:
    """End of the streams on the timeline of the keyframes."""
    assert analysis.duration_seconds is not None
    return (analysis.start_time_seconds or 0.0) + analysis.duration_seconds


async def _read_through(tools: MediaTools, playlist: Path) -> dict[str, float]:
    """Duration and packet count FFprobe reads through ``playlist`` and its segments."""
    result = await run_tool(
        [
            tools.ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-count_packets",
            "-show_entries",
            "stream=index,nb_read_packets",
            "-of",
            "json",
            str(playlist),
        ],
        time_limit=TIME_LIMIT,
    )
    assert result.returncode == 0, result.stderr_text()
    data = json.loads(result.stdout)
    packets = sum(int(stream["nb_read_packets"]) for stream in data["streams"])
    return {"duration": float(data["format"]["duration"]), "packets": float(packets)}


async def test_keyframes_are_read(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    index = await read_keyframes(
        test_media["h264_irregular_gop_mkv"], 0, allowed_roots=[media_root], tools=media_tools
    )
    assert index.stream_index == 0
    assert index.times == pytest.approx(IRREGULAR_KEYFRAMES, abs=0.001)
    # AAC's encoder delay (1024 samples at 48 kHz) starts the audio before the video.
    assert index.stream_starts[0] == 0.0
    assert index.stream_starts[1] == pytest.approx(-0.021, abs=0.001)


@pytest.mark.parametrize(
    "fixture",
    [
        "h264_irregular_gop_mkv",
        "hevc_multi_mkv",
        "hdr10_hevc_mkv",
        "h264_pgs_mkv",
        "vp9_opus_webm",
        "h264_aac_mp4",
        "h264_rotated_mp4",
        "h264_mov_text_m4v",
        "prores_pcm_mov",
    ],
)
async def test_container_index_matches_the_packets(
    fixture: str, test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    source = test_media[fixture]
    fast = await read_keyframes(source, 0, allowed_roots=[media_root], tools=media_tools)
    full = await read_keyframes(
        source, 0, allowed_roots=[media_root], tools=media_tools, use_index=False
    )
    assert fast.source is KeyframeSource.INDEX
    assert full.source is KeyframeSource.PACKETS
    assert fast.times == full.times
    assert fast.stream_starts == full.stream_starts


@pytest.mark.parametrize("fixture", ["mpeg2_interlaced_ts", "mpeg4_mp3_avi"])
async def test_containers_without_index_read_the_packets(
    fixture: str, test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    index = await read_keyframes(
        test_media[fixture], 0, allowed_roots=[media_root], tools=media_tools
    )
    assert index.source is KeyframeSource.PACKETS
    assert len(index.times) >= 1


@pytest.mark.parametrize(
    "wrong",
    [
        pytest.param(lambda times: times[::2], id="sparse-cues"),
        pytest.param(lambda times: tuple(t + 0.04 for t in times), id="shifted"),
        pytest.param(lambda times: (*times[:3], times[3] + 0.5, *times[4:]), id="one-off"),
    ],
)
async def test_index_that_disagrees_with_the_packets_is_not_used(
    wrong: Callable[[tuple[float, ...]], tuple[float, ...]],
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = test_media["h264_irregular_gop_mkv"]
    assert len(IRREGULAR_KEYFRAMES) > 4
    real = index_keyframe_times

    def wrong_index(*args: object, **kwargs: object) -> tuple[float, ...] | None:
        times = real(*args, **kwargs)  # type: ignore[arg-type]
        assert times is not None
        return wrong(times)

    monkeypatch.setattr(segments_module, "index_keyframe_times", wrong_index)
    index: KeyframeIndex = await read_keyframes(
        source, 0, allowed_roots=[media_root], tools=media_tools
    )
    assert index.source is KeyframeSource.PACKETS
    assert index.times == pytest.approx(IRREGULAR_KEYFRAMES, abs=0.001)


async def test_keyframe_plan_matches_ffmpeg_remux(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["h264_irregular_gop_mkv"]
    output = tmp_path / "hls"
    analysis, decision = await _run(source, media_root, output, media_tools, H264_CLIENT, seconds=6)
    assert decision.mode is PlaybackMode.REMUX
    assert decision.audio is not None
    end = _end(analysis)
    assert end == pytest.approx(32.0)

    index = await read_keyframes(source, 0, allowed_roots=[media_root], tools=media_tools)
    plan = keyframe_segment_plan(
        index, end=end, segment_seconds=6, with_streams=(decision.audio.stream_index,)
    )
    # Cut just before 6 s (thanks to the earlier audio), after a 12 s GOP at
    # once again, and never at 27 or 29 s.
    assert plan.starts == pytest.approx((0.0, 5.98, 13.0, 25.0, 25.5), abs=0.001)
    _assert_plan_matches(plan, output, tolerance=0.002)

    # Without the audio's start the first boundary would be wrong.
    video_only = keyframe_segment_plan(index, end=end, segment_seconds=6)
    assert video_only.starts[1] == pytest.approx(7.0)

    # FFmpeg reads FRAMEHALL's full-length playlist with the segments FFmpeg wrote.
    vod = output / "vod.m3u8"
    vod.write_text(media_playlist(plan), encoding="utf-8")
    ours = await _read_through(media_tools, vod)
    theirs = await _read_through(media_tools, output / HLS_PLAYLIST)
    assert ours == theirs
    assert ours["duration"] == pytest.approx(32.0, abs=0.05)


async def test_keyframe_plan_matches_ffmpeg_remux_of_hevc(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["hevc_multi_mkv"]
    output = tmp_path / "hls"
    analysis, decision = await _run(source, media_root, output, media_tools, HEVC_CLIENT, seconds=1)
    assert decision.mode is PlaybackMode.REMUX
    assert decision.audio is not None
    index = await read_keyframes(source, 0, allowed_roots=[media_root], tools=media_tools)
    plan = keyframe_segment_plan(
        index,
        end=_end(analysis),
        segment_seconds=1,
        with_streams=(decision.audio.stream_index,),
    )
    _assert_plan_matches(plan, output, tolerance=0.002)
    assert codec_strings((output / HLS_INIT_SEGMENT).read_bytes()).codecs == (
        "hvc1.1.6.L60.90",
        "ac-3",
    )


async def test_fixed_plan_matches_ffmpeg_transcode(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    client = H264_CLIENT.model_copy(update={"video_codecs": (VideoCodecSupport(codec="hevc"),)})
    output = tmp_path / "hls"
    analysis, decision = await _run(
        test_media["h264_irregular_gop_mkv"],
        media_root,
        output,
        media_tools,
        client,
        seconds=6,
        settings=TranscodeSettings(video_encoders=("hevc",)),
    )
    assert decision.mode is PlaybackMode.TRANSCODE
    assert analysis.duration_seconds is not None
    plan = fixed_segment_plan(analysis.duration_seconds, 6)
    # Encoded segments end on the forced keyframes, within one frame (20 ms).
    _assert_plan_matches(plan, output, tolerance=0.021)


async def test_codec_strings_of_a_remux(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    """For H.264 and AAC, FFmpeg's own master playlist reads the same records."""
    source = test_media["h264_irregular_gop_mkv"]
    output = tmp_path / "hls"
    await _run(source, media_root, output, media_tools, H264_CLIENT, seconds=6)
    strings = codec_strings((output / HLS_INIT_SEGMENT).read_bytes())

    reference = tmp_path / "reference"
    reference.mkdir()
    result = await run_tool(
        [
            media_tools.ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-c",
            "copy",
            # Without bitrates FFmpeg leaves the variant out of its master playlist.
            "-b:v",
            "300k",
            "-b:a",
            "64k",
            "-f",
            "hls",
            "-hls_segment_type",
            "fmp4",
            "-master_pl_name",
            "master.m3u8",
            str(reference / "index.m3u8"),
        ],
        time_limit=TIME_LIMIT,
    )
    assert result.returncode == 0, result.stderr_text()
    master = (reference / "master.m3u8").read_text(encoding="utf-8")
    codecs = master.split('CODECS="', 1)[1].split('"', 1)[0]
    assert strings.codecs == tuple(codecs.split(","))
    assert strings.codecs[0].startswith("avc1.42")  # x264 ultrafast: Constrained Baseline
    assert strings.supplemental == ()
