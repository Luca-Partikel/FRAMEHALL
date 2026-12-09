"""Segment plans, playlists and codec strings against what FFmpeg really writes.

The plans must predict FFmpeg's segments exactly: a player that loads the
full-length playlist asks for segment N and expects the time the playlist
promised. Each test runs the M4 command on a fixture and compares.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from framehall.media import (
    HLS_INIT_SEGMENT,
    HLS_PLAYLIST,
    HLS_TIMELINE_OFFSET,
    AudioCodecSupport,
    ClientCapabilities,
    HdrFormat,
    HlsOptions,
    KeyframeIndex,
    KeyframeSource,
    MediaAnalysis,
    MediaTools,
    PieceKind,
    PlaybackDecision,
    PlaybackMode,
    PlaybackRequest,
    RunStart,
    SegmentPlan,
    StreamLayout,
    TranscodeSettings,
    VideoCodecSupport,
    analyze_file,
    build_hls_command,
    codec_strings,
    decide_playback,
    fixed_segment_plan,
    hls_gop_name,
    hls_segment_name,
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


async def _copy_run(
    source: Path,
    library: Path,
    layout: StreamLayout,
    run: RunStart,
    tools: MediaTools,
    keyframes: tuple[float, ...],
) -> None:
    """Run the copy command of ``run`` into its directory (made by ``create_run``)."""
    analysis = await analyze_file(source, allowed_roots=[library], tools=tools)
    decision = decide_playback(analysis, H264_CLIENT, PlaybackRequest(allow_direct_play=False))
    assert decision.mode is PlaybackMode.REMUX
    directory = layout.run_directory(run)
    command = build_hls_command(
        source,
        analysis,
        decision,
        directory,
        allowed_roots=[library],
        tools=tools,
        hls=run.hls_options(PieceKind.GOP, segment_seconds=6, keyframes=keyframes),
    )
    await run_ffmpeg(command, time_limit=TIME_LIMIT)


async def _packets(tools: MediaTools, init: Path, *pieces: Path) -> list[list[str]]:
    """Packets of ``init`` joined with ``pieces``.

    Fields: stream, pts, pts_time, dts, duration, size, flags.
    """
    joined = pieces[0].with_name(f"joined-{pieces[0].name}.mp4")
    joined.write_bytes(b"".join(path.read_bytes() for path in (init, *pieces)))
    entries = "packet=stream_index,pts,pts_time,dts,duration,size,flags"
    argv = [tools.ffprobe, "-v", "error", "-show_entries", entries, "-of", "csv=p=0", str(joined)]
    result = await run_tool(argv, time_limit=TIME_LIMIT)
    assert result.returncode == 0, result.stderr_text()
    joined.unlink()
    return [line.split(",") for line in result.stdout.decode().splitlines()]


async def test_copy_run_writes_one_piece_per_keyframe(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools, tmp_path: Path
) -> None:
    source = test_media["h264_irregular_gop_mkv"]
    analysis = await analyze_file(source, allowed_roots=[media_root], tools=media_tools)
    index = await read_keyframes(source, 0, allowed_roots=[media_root], tools=media_tools)
    layout = StreamLayout(tmp_path / "stream", PieceKind.GOP)
    layout.directory.mkdir()
    run = layout.create_run(0)
    await _copy_run(source, media_root, layout, run, media_tools, index.times)

    names = sorted(path.name for path in layout.run_directory(run).glob("*.m4s"))
    assert names == [hls_gop_name(n) for n in range(len(IRREGULAR_KEYFRAMES))]
    assert layout.publish_init(run)
    # Every piece holds exactly one keyframe, first, at its time in the file
    # moved to the output timeline (-copyts -start_at_zero, plus the offset).
    shift = HLS_TIMELINE_OFFSET - (analysis.start_time_seconds or 0.0)
    for ordinal, time in enumerate(index.times):
        packets = await _packets(media_tools, layout.init_path, layout.piece_path(run, ordinal))
        video = [packet for packet in packets if packet[0] == "0"]
        assert [packet[6].startswith("K") for packet in video] == [True] + [False] * (
            len(video) - 1
        )
        assert float(video[0][2]) == pytest.approx(time + shift, abs=0.001)

    # A planned segment is its pieces joined; FFmpeg reads FRAMEHALL's
    # full-length playlist of joined segments as it reads its own playlist
    # of pieces: same packets, same duration.
    plan = keyframe_segment_plan(index, end=_end(analysis), segment_seconds=6)
    assert plan.starts == pytest.approx((0.0, 7.0, 13.0, 25.0, 25.5), abs=0.001)
    served = tmp_path / "served"
    served.mkdir()
    (served / HLS_INIT_SEGMENT).write_bytes(layout.init_path.read_bytes())
    for segment in range(plan.count):
        files = layout.open_pieces(layout.segment_pieces(plan, segment, index.times))
        assert not isinstance(files, int)
        with contextlib.ExitStack() as stack:
            for file in files:
                stack.enter_context(file)
            data = b"".join(os.pread(file.fd, file.size, 0) for file in files)
        (served / hls_segment_name(segment)).write_bytes(data)
    (served / "vod.m3u8").write_text(media_playlist(plan), encoding="utf-8")
    ours = await _read_through(media_tools, served / "vod.m3u8")
    theirs = await _read_through(media_tools, layout.run_directory(run) / HLS_PLAYLIST)
    assert ours == theirs
    assert ours["duration"] == pytest.approx(32.0, abs=0.05)  # the playlists' durations


def _assert_same_packets(first: list[list[str]], second: list[list[str]], tolerance: float) -> None:
    """Same packets; with a tolerance, timestamps may differ by that many seconds."""
    if tolerance == 0:
        assert first == second
        return
    assert [(p[0], p[5], p[6]) for p in first] == [(p[0], p[5], p[6]) for p in second]
    offsets = [abs(float(a[2]) - float(b[2])) for a, b in zip(first, second, strict=True)]
    assert max(offsets) <= tolerance


@pytest.mark.parametrize(
    ("fixture", "tolerance"),
    [
        # MP4 timestamps count samples: restarted runs write the same packets.
        pytest.param("h264_bframes_gop_mp4", 0.0, id="mp4"),
        # Matroska timestamps are whole milliseconds; each run rebuilds the
        # times from the frame durations, starting from its first packet.
        pytest.param("h264_irregular_gop_mkv", 0.0011, id="matroska"),
    ],
)
async def test_restarted_copy_run_matches_the_first_run(
    fixture: str,
    tolerance: float,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    source = test_media[fixture]
    index = await read_keyframes(source, 0, allowed_roots=[media_root], tools=media_tools)
    count = len(index.times)
    assert count == len(IRREGULAR_KEYFRAMES)
    layout = StreamLayout(tmp_path / "stream", PieceKind.GOP)
    layout.directory.mkdir()
    first = layout.create_run(0)
    # A seek to the segment of keyframe 4 (13 s) starts a run at keyframe 3.
    restart = layout.create_run(4)
    assert restart == RunStart(number=1, first=3, valid_from=4)
    await _copy_run(source, media_root, layout, first, media_tools, index.times)
    await _copy_run(source, media_root, layout, restart, media_tools, index.times)
    assert layout.publish_init(restart)
    if tolerance == 0:
        init = layout.run_directory(first) / HLS_INIT_SEGMENT
        assert layout.init_path.read_bytes() == init.read_bytes()

    for piece in range(restart.valid_from, count):
        _assert_same_packets(
            await _packets(media_tools, layout.init_path, layout.piece_path(first, piece)),
            await _packets(media_tools, layout.init_path, layout.piece_path(restart, piece)),
            tolerance,
        )

    # The first run was stopped after keyframe 3 for the seek: the stream is
    # served from both runs and plays like the first run alone.
    complete = [layout.piece_path(first, piece) for piece in range(count)]
    alone = await _packets(media_tools, layout.init_path, *complete)
    for path in complete[restart.valid_from :]:
        path.unlink()
    runs = layout.runs()
    served = [layout.find_piece(runs, piece) for piece in range(count)]
    split = restart.valid_from
    assert served == [first] * split + [restart] * (count - split)
    paths = [layout.piece_path(run, piece) for piece, run in enumerate(served) if run is not None]
    _assert_same_packets(alone, await _packets(media_tools, layout.init_path, *paths), tolerance)
    joined = tmp_path / "served.mp4"
    joined.write_bytes(b"".join(path.read_bytes() for path in (layout.init_path, *paths)))
    decoded = await run_tool(
        [media_tools.ffmpeg, "-v", "error", "-i", str(joined), "-f", "null", "-"],
        time_limit=TIME_LIMIT,
    )
    assert decoded.returncode == 0
    assert decoded.stderr_text() == ""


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
    # The German AAC stream is written too, as an audio rendition.
    assert decision.audio_renditions
    assert codec_strings((output / HLS_INIT_SEGMENT).read_bytes()).codecs == (
        "hvc1.1.6.L60.90",
        "ac-3",
        "mp4a.40.2",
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
