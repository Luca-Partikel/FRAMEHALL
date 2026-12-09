"""Work packages M4 and M5: FFmpeg command lines, checked without running FFmpeg."""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from typing import Any

import pytest

from framehall.media import (
    HLS_TIMELINE_OFFSET,
    AudioPlan,
    AudioStream,
    ContentLightLevel,
    Delivery,
    Disposition,
    DolbyVision,
    EncoderPreset,
    EncodingOptions,
    FfmpegCommand,
    FrameRate,
    GopStart,
    HardwareAccel,
    HdrFormat,
    HlsOptions,
    MasteringDisplay,
    MediaAnalysis,
    MediaCommandError,
    MediaKind,
    MediaPathError,
    MediaTools,
    PlaybackDecision,
    PlaybackMode,
    ProgressParser,
    StreamAction,
    SubtitleDelivery,
    SubtitlePlan,
    SubtitleStream,
    TranscodeError,
    VideoEncoder,
    VideoPlan,
    VideoStream,
    build_copy_command,
    build_hls_command,
    build_subtitle_command,
    build_subtitles_command,
    hls_gop_name,
    hls_segment_name,
    output_directory,
    run_ffmpeg,
)
from framehall.media.copies import CopyAudio, CopyPlan, CopyQuality, CopySubtitle

TOOLS = MediaTools(ffprobe="/opt/ffmpeg/ffprobe", ffmpeg="/opt/ffmpeg/ffmpeg")


# --------------------------------------------------------------------------
# builders


def video(**fields: Any) -> VideoStream:
    values: dict[str, Any] = {
        "index": 0,
        "codec": "hevc",
        "width": 1920,
        "height": 1080,
        "bit_depth": 8,
        "frame_rate": FrameRate(numerator=24000, denominator=1001),
        "interlaced": False,
        "disposition": Disposition(default=True),
    }
    values.update(fields)
    return VideoStream(**values)


def audio(index: int = 1, **fields: Any) -> AudioStream:
    values: dict[str, Any] = {"index": index, "codec": "ac3", "channels": 6, "sample_rate": 48000}
    values.update(fields)
    return AudioStream(**values)


def media(
    videos: tuple[VideoStream, ...] = (),
    audios: tuple[AudioStream, ...] = (),
    subtitles: tuple[SubtitleStream, ...] = (),
    duration: float | None = 60.0,
) -> MediaAnalysis:
    kind = MediaKind.VIDEO if videos else MediaKind.AUDIO
    return MediaAnalysis(
        media_kind=kind,
        container="matroska",
        format_names=("matroska", "webm"),
        duration_seconds=duration,
        size_bytes=1000,
        video_streams=videos,
        audio_streams=audios,
        subtitle_streams=subtitles,
    )


def copy_video(**fields: Any) -> VideoPlan:
    values: dict[str, Any] = {
        "stream_index": 0,
        "action": StreamAction.COPY,
        "codec": "hevc",
        "codec_tag": "hvc1",
        "width": 1920,
        "height": 1080,
        "dynamic_range": HdrFormat.SDR,
    }
    values.update(fields)
    return VideoPlan(**values)


def encode_video(**fields: Any) -> VideoPlan:
    values: dict[str, Any] = {
        "stream_index": 0,
        "action": StreamAction.TRANSCODE,
        "codec": "h264",
        "codec_tag": "avc1",
        "width": 1280,
        "height": 720,
        "bitrate": 3_000_000,
        "frame_rate": FrameRate(numerator=24000, denominator=1001),
        "bit_depth": 8,
        "dynamic_range": HdrFormat.SDR,
    }
    values.update(fields)
    return VideoPlan(**values)


def copy_audio(**fields: Any) -> AudioPlan:
    values: dict[str, Any] = {"stream_index": 1, "action": StreamAction.COPY, "codec": "ac3"}
    values.update(fields)
    return AudioPlan(**values)


def encode_audio(codec: str = "aac", channels: int = 2, **fields: Any) -> AudioPlan:
    values: dict[str, Any] = {
        "stream_index": 1,
        "action": StreamAction.TRANSCODE,
        "codec": codec,
        "channels": channels,
        "sample_rate": 48000,
        "bitrate": 128_000,
    }
    values.update(fields)
    return AudioPlan(**values)


def decision(
    video_plan: VideoPlan | None = None,
    audio_plan: AudioPlan | None = None,
    subtitle: SubtitlePlan | None = None,
    mode: PlaybackMode = PlaybackMode.TRANSCODE,
) -> PlaybackDecision:
    return PlaybackDecision(
        mode=mode,
        delivery=Delivery.FILE if mode is PlaybackMode.DIRECT_PLAY else Delivery.HLS,
        container="fmp4",
        video=video_plan,
        audio=audio_plan,
        subtitle=subtitle,
    )


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    root.mkdir()
    return root


@pytest.fixture
def source(library: Path) -> Path:
    path = library / "Film (2026).mkv"
    path.write_bytes(b"not read by these tests")
    return path


@pytest.fixture
def output(tmp_path: Path) -> Path:
    path = tmp_path / "transcode" / "session-1"
    path.mkdir(parents=True)
    return path


def build(
    source: Path,
    library: Path,
    output: Path,
    analysis: MediaAnalysis,
    plan: PlaybackDecision,
    **options: Any,
) -> FfmpegCommand:
    return build_hls_command(
        source, analysis, plan, output, allowed_roots=[library], tools=TOOLS, **options
    )


def value_after(argv: tuple[str, ...], option: str) -> str:
    return argv[argv.index(option) + 1]


# --------------------------------------------------------------------------
# command structure


def test_audio_renditions_are_mapped_after_the_chosen_stream(
    source: Path, library: Path, output: Path
) -> None:
    analysis = media(
        videos=(video(),),
        audios=(audio(), audio(index=2, codec="dts", channels=6), audio(index=3)),
    )
    plan = decision(copy_video(), copy_audio(), mode=PlaybackMode.REMUX).model_copy(
        update={
            "audio_renditions": (
                AudioPlan(
                    stream_index=2,
                    action=StreamAction.TRANSCODE,
                    codec="aac",
                    channels=6,
                    sample_rate=48000,
                    bitrate=384_000,
                ),
                copy_audio(stream_index=3, codec="aac"),
            )
        }
    )
    argv = list(build(source, library, output, analysis, plan).argv)
    start = argv.index("-c:v")
    maps = [argv[index + 1] for index, value in enumerate(argv) if value == "-map"]
    # Output audio stream n is track n + 2: the chosen stream, then the renditions.
    assert maps == ["0:0", "0:1", "0:2", "0:3"]
    audio_args = argv[argv.index("-map", start) :]
    audio_args = audio_args[: audio_args.index("-map_metadata")]
    assert audio_args == [
        "-map", "0:1", "-c:a:0", "copy",
        "-map", "0:2", "-c:a:1", "aac", "-ch_layout:a:1", "5.1", "-ar:a:1", "48000",
        "-b:a:1", "384000",
        "-map", "0:3", "-c:a:2", "copy", "-bsf:a:2", "aac_adtstoasc",
    ]  # fmt: skip
    bad = plan.model_copy(update={"audio_renditions": (copy_audio(stream_index=7),)})
    with pytest.raises(MediaCommandError, match="stream 7 is not an audio stream"):
        build(source, library, output, analysis, bad)


def test_remux_copies_both_streams(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    command = build(
        source,
        library,
        output,
        analysis,
        decision(copy_video(), copy_audio(), mode=PlaybackMode.REMUX),
    )
    argv = command.argv
    assert argv[0] == "/opt/ffmpeg/ffmpeg"
    assert argv[1:8] == (
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-y",
        "-protocol_whitelist",
    )
    assert value_after(argv, "-protocol_whitelist") == "file"
    assert "matroska" in value_after(argv, "-format_whitelist").split(",")
    assert value_after(argv, "-i") == f"file:{source}"
    assert argv.index("-format_whitelist") < argv.index("-i")
    assert "-ss" not in argv
    assert "-filter_complex" not in argv
    assert list(argv).count("-map") == 2
    assert value_after(argv, "-c:v") == "copy"
    assert value_after(argv, "-tag:v") == "hvc1"
    assert value_after(argv, "-c:a:0") == "copy"
    assert "-strict" not in argv
    assert value_after(argv, "-f") == "hls"
    assert value_after(argv, "-hls_segment_type") == "fmp4"
    assert value_after(argv, "-hls_time") == "6"
    assert value_after(argv, "-hls_playlist_type") == "event"
    assert value_after(argv, "-hls_flags") == "independent_segments+temp_file"
    assert value_after(argv, "-hls_fmp4_init_filename") == "init.mp4"
    assert value_after(argv, "-hls_segment_filename") == f"{output}/segment_%05d.m4s"
    assert value_after(argv, "-start_number") == "0"
    assert value_after(argv, "-output_ts_offset") == str(HLS_TIMELINE_OFFSET)
    assert value_after(argv, "-hls_segment_options") == "movflags=+frag_discont"
    assert "-copyts" not in argv
    assert value_after(argv, "-map_metadata") == "-1"
    assert argv[-1] == str(output / "index.m3u8")
    assert command.output == output / "index.m3u8"
    assert command.source == source
    assert command.video_size == (1920, 1080)
    assert command.env == {}


def test_progress_and_threads(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    command = build(
        source,
        library,
        output,
        analysis,
        decision(encode_video(), copy_audio()),
        hls=HlsOptions(progress=True),
        encoding=EncodingOptions(threads=4),
    )
    assert value_after(command.argv, "-progress") == "pipe:1"
    assert value_after(command.argv, "-stats_period") == "1"
    assert value_after(command.argv, "-threads") == "4"


def test_seeking_offsets_input_and_output(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    command = build(
        source,
        library,
        output,
        analysis,
        decision(copy_video(), copy_audio(), mode=PlaybackMode.REMUX),
        hls=HlsOptions(segment_seconds=4, start_segment=3),
    )
    argv = command.argv
    assert value_after(argv, "-ss") == "12"
    assert argv.index("-ss") < argv.index("-i")
    assert value_after(argv, "-start_number") == "3"
    assert value_after(argv, "-output_ts_offset") == str(12 + HLS_TIMELINE_OFFSET)
    assert value_after(argv, "-hls_time") == "4"
    assert hls_segment_name(3) == "segment_00003.m4s"


def test_keyframe_fragments_keep_source_timestamps(
    source: Path, library: Path, output: Path
) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    command = build(
        source,
        library,
        output,
        analysis,
        decision(copy_video(), copy_audio(), mode=PlaybackMode.REMUX),
        hls=HlsOptions(segment_seconds=4, gop_start=GopStart(ordinal=7, seconds=12.512)),
    )
    argv = command.argv
    before_input = argv[: argv.index("-i")]
    assert "-copyts" in before_input
    assert "-start_at_zero" in before_input
    assert value_after(argv, "-seek_timestamp") == "1"
    # Just before the keyframe: a seek point after it would drop it.
    assert value_after(argv, "-ss") == "12.511500"
    assert argv.index("-ss") < argv.index("-i")
    assert value_after(argv, "-copypriorss") == "0"
    assert value_after(argv, "-hls_time") == "0.001"
    assert value_after(argv, "-hls_segment_filename") == f"{output}/gop_%06d.m4s"
    assert value_after(argv, "-start_number") == "7"
    assert value_after(argv, "-output_ts_offset") == str(HLS_TIMELINE_OFFSET)
    assert value_after(argv, "-hls_segment_options") == "movflags=+frag_discont"
    assert hls_gop_name(7) == "gop_000007.m4s"


def test_keyframe_fragments_from_the_start_do_not_seek(
    source: Path, library: Path, output: Path
) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    command = build(
        source,
        library,
        output,
        analysis,
        decision(copy_video(), encode_audio(), mode=PlaybackMode.DIRECT_STREAM),
        hls=HlsOptions(gop_start=GopStart(ordinal=0, seconds=0.0)),
    )
    assert "-ss" not in command.argv
    assert "-copyts" in command.argv
    assert value_after(command.argv, "-start_number") == "0"


def test_keyframe_fragments_need_copied_video(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),), duration=60.0)
    with pytest.raises(MediaCommandError, match="copied video"):
        build(
            source,
            library,
            output,
            analysis,
            decision(encode_video(), copy_audio()),
            hls=HlsOptions(gop_start=GopStart(ordinal=1, seconds=2.0)),
        )
    with pytest.raises(MediaCommandError, match="after the end"):
        build(
            source,
            library,
            output,
            analysis,
            decision(copy_video(), copy_audio(), mode=PlaybackMode.REMUX),
            hls=HlsOptions(gop_start=GopStart(ordinal=30, seconds=60.0)),
        )
    with pytest.raises(ValueError, match="exclude each other"):
        HlsOptions(start_segment=2, gop_start=GopStart(ordinal=1, seconds=2.0))


@pytest.mark.parametrize("seconds", [float("nan"), float("inf"), -0.5])
def test_keyframe_times_must_be_real_positions(seconds: float) -> None:
    with pytest.raises(ValueError, match="seconds"):
        GopStart(ordinal=1, seconds=seconds)


def test_seeking_past_the_end_is_refused(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), duration=11.9)
    plan = decision(copy_video(), mode=PlaybackMode.REMUX)
    build(
        source, library, output, analysis, plan, hls=HlsOptions(segment_seconds=6, start_segment=1)
    )
    with pytest.raises(MediaCommandError, match="starts after the end"):
        build(
            source,
            library,
            output,
            analysis,
            plan,
            hls=HlsOptions(segment_seconds=6, start_segment=2),
        )


@pytest.mark.parametrize(
    ("encoder", "preset_option", "values"),
    [
        ("h264", "-preset", ("superfast", "veryfast", "medium")),
        ("hevc", "-preset", ("ultrafast", "superfast", "fast")),
        ("av1", "-preset", ("12", "10", "8")),
        ("vp9", "-cpu-used", ("8", "7", "5")),
    ],
)
def test_encoder_presets(
    encoder: str,
    preset_option: str,
    values: tuple[str, str, str],
    source: Path,
    library: Path,
    output: Path,
) -> None:
    analysis = media(videos=(video(),))
    plan = decision(encode_video(codec=encoder, codec_tag=None))
    for preset, expected in zip(EncoderPreset, values, strict=True):
        command = build(
            source, library, output, analysis, plan, encoding=EncodingOptions(preset=preset)
        )
        assert value_after(command.argv, preset_option) == expected


def test_h264_transcode_arguments(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    command = build(
        source,
        library,
        output,
        analysis,
        decision(encode_video(), encode_audio()),
        hls=HlsOptions(segment_seconds=4),
    )
    argv = command.argv
    assert value_after(argv, "-filter_complex") == "[0:0]scale=w=1280:h=720,format=yuv420p[vout]"
    assert value_after(argv, "-map") == "[vout]"
    assert value_after(argv, "-c:v") == "libx264"
    assert value_after(argv, "-profile:v") == "high"
    assert value_after(argv, "-b:v") == "3000000"
    assert value_after(argv, "-maxrate") == "3000000"
    assert value_after(argv, "-bufsize") == "6000000"
    # 23.976 fps x 4 s, rounded up
    assert value_after(argv, "-g") == "96"
    assert value_after(argv, "-force_key_frames") == "expr:gte(t,n_forced*4)"
    assert value_after(argv, "-tag:v") == "avc1"
    assert "-color_trc" not in argv
    assert command.video_size == (1280, 720)


def test_av1_and_vp9_arguments(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),))
    av1 = build(
        source, library, output, analysis, decision(encode_video(codec="av1", codec_tag=None))
    )
    assert value_after(av1.argv, "-c:v") == "libsvtav1"
    assert "-maxrate" not in av1.argv
    assert av1.env == {"SVT_LOG": "1"}
    vp9 = build(
        source, library, output, analysis, decision(encode_video(codec="vp9", codec_tag=None))
    )
    assert value_after(vp9.argv, "-c:v") == "libvpx-vp9"
    assert value_after(vp9.argv, "-deadline") == "realtime"
    assert value_after(vp9.argv, "-row-mt") == "1"
    assert "-tag:v" not in vp9.argv


def test_unknown_encoder_is_refused(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    with pytest.raises(MediaCommandError, match="cannot encode mpeg2video video"):
        build(source, library, output, analysis, decision(encode_video(codec="mpeg2video")))
    with pytest.raises(MediaCommandError, match="cannot encode dts audio"):
        build(source, library, output, analysis, decision(audio_plan=encode_audio("dts")))
    with pytest.raises(MediaCommandError, match="output size"):
        build(source, library, output, analysis, decision(encode_video(width=None)))
    with pytest.raises(MediaCommandError, match="target bitrate"):
        build(source, library, output, analysis, decision(encode_video(bitrate=None)))


# --------------------------------------------------------------------------
# hardware encoders (M5)

NODE = "/dev/dri/renderD128"


def test_vaapi_transcode_arguments(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    encoder = VideoEncoder(codec="h264", acceleration=HardwareAccel.VAAPI, device=NODE)
    command = build(
        source,
        library,
        output,
        analysis,
        decision(encode_video(), encode_audio()),
        hls=HlsOptions(segment_seconds=4),
        video_encoder=encoder,
    )
    argv = command.argv
    device_args = ["-init_hw_device", f"vaapi=va:{NODE}", "-filter_hw_device", "va"]
    start = argv.index("-init_hw_device")
    assert list(argv[start : start + 4]) == device_args
    assert start < argv.index("-i")
    assert value_after(argv, "-filter_complex") == (
        "[0:0]scale=w=1280:h=720,format=nv12,hwupload[vout]"
    )
    assert value_after(argv, "-c:v") == "h264_vaapi"
    assert value_after(argv, "-profile:v") == "high"
    assert value_after(argv, "-b:v") == "3000000"
    assert value_after(argv, "-maxrate") == "3000000"
    assert value_after(argv, "-g") == "96"
    assert value_after(argv, "-force_key_frames") == "expr:gte(t,n_forced*4)"
    assert value_after(argv, "-tag:v") == "avc1"
    # VAAPI has no presets; software options must not leak into the command.
    assert "-preset" not in argv
    assert "-x264-params" not in argv
    assert command.env == {}


def test_qsv_ten_bit_hevc_arguments(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(bit_depth=10),))
    encoder = VideoEncoder(codec="hevc", acceleration=HardwareAccel.QSV, device=NODE)
    plan = encode_video(codec="hevc", codec_tag="hvc1", bit_depth=10)
    argv = build(source, library, output, analysis, decision(plan), video_encoder=encoder).argv
    start = argv.index("-init_hw_device")
    assert list(argv[start : start + 6]) == [
        "-init_hw_device",
        f"vaapi=va:{NODE}",
        "-init_hw_device",
        "qsv=qs@va",
        "-filter_hw_device",
        "qs",
    ]
    assert start < argv.index("-i")
    assert value_after(argv, "-filter_complex").endswith(
        "format=p010le,hwupload=extra_hw_frames=64[vout]"
    )
    assert value_after(argv, "-c:v") == "hevc_qsv"
    assert value_after(argv, "-profile:v") == "main10"
    assert value_after(argv, "-preset") == "faster"
    assert value_after(argv, "-forced_idr") == "1"
    assert "-x265-params" not in argv


def test_nvenc_arguments(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),))
    encoder = VideoEncoder(codec="av1", acceleration=HardwareAccel.NVENC, device="1")
    plan = decision(encode_video(codec="av1", codec_tag=None))
    command = build(source, library, output, analysis, plan, video_encoder=encoder)
    argv = command.argv
    assert "-init_hw_device" not in argv
    assert value_after(argv, "-filter_complex").endswith(",format=yuv420p[vout]")
    assert value_after(argv, "-c:v") == "av1_nvenc"
    assert value_after(argv, "-rc") == "vbr"
    assert value_after(argv, "-forced-idr") == "1"
    assert value_after(argv, "-gpu") == "1"
    # The SVT-AV1 exceptions belong to the CPU encoder only.
    assert value_after(argv, "-maxrate") == "3000000"
    assert command.env == {}
    assert "-profile:v" not in argv

    ten_bit = build(
        source,
        library,
        output,
        media(videos=(video(bit_depth=10),)),
        decision(encode_video(codec="hevc", codec_tag="hvc1", bit_depth=10)),
        video_encoder=VideoEncoder(codec="hevc", acceleration=HardwareAccel.NVENC),
    ).argv
    assert value_after(ten_bit, "-filter_complex").endswith(",format=p010le[vout]")
    assert value_after(ten_bit, "-profile:v") == "main10"
    assert "-gpu" not in ten_bit


@pytest.mark.parametrize(
    ("acceleration", "values"),
    [
        (HardwareAccel.QSV, ("veryfast", "faster", "medium")),
        (HardwareAccel.NVENC, ("p2", "p4", "p6")),
    ],
)
def test_hardware_presets(
    acceleration: HardwareAccel,
    values: tuple[str, str, str],
    source: Path,
    library: Path,
    output: Path,
) -> None:
    analysis = media(videos=(video(),))
    device = "0" if acceleration is HardwareAccel.NVENC else NODE
    encoder = VideoEncoder(codec="h264", acceleration=acceleration, device=device)
    for preset, expected in zip(EncoderPreset, values, strict=True):
        argv = build(
            source,
            library,
            output,
            analysis,
            decision(encode_video()),
            encoding=EncodingOptions(preset=preset),
            video_encoder=encoder,
        ).argv
        assert value_after(argv, "-preset") == expected


def test_hardware_upload_comes_after_burned_in_subtitles(
    source: Path, library: Path, output: Path
) -> None:
    subtitles = (SubtitleStream(index=2, codec="hdmv_pgs_subtitle", text_based=False),)
    analysis = media(videos=(video(),), subtitles=subtitles)
    burn = SubtitlePlan(
        stream_index=2, delivery=SubtitleDelivery.BURN_IN, format="hdmv_pgs_subtitle"
    )
    encoder = VideoEncoder(codec="h264", acceleration=HardwareAccel.VAAPI, device=NODE)
    argv = build(
        source,
        library,
        output,
        analysis,
        decision(encode_video(), subtitle=burn),
        video_encoder=encoder,
    ).argv
    assert value_after(argv, "-filter_complex") == (
        "[0:0]null[base];"
        "[base][0:2]overlay=x=(W-w)/2:y=H-h:eof_action=pass[sub];"
        "[sub]scale=w=1280:h=720,format=nv12,hwupload[vout]"
    )


def test_hardware_encoder_is_ignored_when_video_is_copied(
    source: Path, library: Path, output: Path
) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    encoder = VideoEncoder(codec="hevc", acceleration=HardwareAccel.VAAPI, device=NODE)
    argv = build(
        source,
        library,
        output,
        analysis,
        decision(copy_video(), encode_audio(), mode=PlaybackMode.DIRECT_STREAM),
        video_encoder=encoder,
    ).argv
    assert "-init_hw_device" not in argv
    assert value_after(argv, "-c:v") == "copy"


def test_hardware_encoder_must_fit_the_plan(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),))
    hevc = VideoEncoder(codec="hevc", acceleration=HardwareAccel.VAAPI, device=NODE)
    with pytest.raises(MediaCommandError, match="cannot produce the planned h264 video"):
        build(source, library, output, analysis, decision(encode_video()), video_encoder=hevc)
    vp9 = VideoEncoder(codec="vp9", acceleration=HardwareAccel.NVENC)
    with pytest.raises(MediaCommandError, match="cannot encode vp9 video with nvenc"):
        build(
            source,
            library,
            output,
            analysis,
            decision(encode_video(codec="vp9", codec_tag=None)),
            video_encoder=vp9,
        )


# --------------------------------------------------------------------------
# video filters


def test_filters_run_in_order(source: Path, library: Path, output: Path) -> None:
    source_video = video(
        hdr_format=HdrFormat.HDR10,
        color_transfer="smpte2084",
        bit_depth=10,
        interlaced=True,
        frame_rate=FrameRate(numerator=60, denominator=1),
    )
    analysis = media(videos=(source_video,))
    plan = encode_video(
        tone_map=True, deinterlace=True, frame_rate=FrameRate(numerator=30, denominator=1)
    )
    graph = value_after(
        build(source, library, output, analysis, decision(plan)).argv, "-filter_complex"
    )
    # The size changes in the first tone-mapping step, on the cheaper side.
    assert graph == (
        "[0:0]bwdif=mode=send_frame,"
        "zscale=w=1280:h=720:f=spline36:"
        "tin=smpte2084:pin=bt2020:min=bt2020nc:rin=tv:t=linear:npl=100,format=gbrpf32le,"
        "zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,"
        "fps=30/1,format=yuv420p[vout]"
    )


def test_tone_mapping_at_the_source_size(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(hdr_format=HdrFormat.HDR10, bit_depth=10),))
    plan = decision(encode_video(tone_map=True, width=1920, height=1080))
    graph = value_after(build(source, library, output, analysis, plan).argv, "-filter_complex")
    assert graph.startswith("[0:0]zscale=tin=smpte2084:")
    assert "scale=w=" not in graph
    assert "zscale=w=" not in graph


def test_tone_mapped_picture_subtitles_are_scaled_after_the_overlay(
    source: Path, library: Path, output: Path
) -> None:
    subtitles = (SubtitleStream(index=2, codec="hdmv_pgs_subtitle", text_based=False),)
    analysis = media(videos=(video(hdr_format=HdrFormat.HDR10, bit_depth=10),), subtitles=subtitles)
    burn = SubtitlePlan(
        stream_index=2, delivery=SubtitleDelivery.BURN_IN, format="hdmv_pgs_subtitle"
    )
    graph = value_after(
        build(
            source, library, output, analysis, decision(encode_video(tone_map=True), subtitle=burn)
        ).argv,
        "-filter_complex",
    )
    # The subtitle pictures are made for the source size: the frame keeps it
    # until they are drawn.
    assert graph.startswith("[0:0]zscale=tin=smpte2084:")
    assert "zscale=w=" not in graph
    assert graph.endswith("[sub]scale=w=1280:h=720,format=yuv420p[vout]")


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"hdr_format": HdrFormat.HLG, "color_transfer": "arib-std-b67"}, "tin=arib-std-b67"),
        ({"hdr_format": HdrFormat.HLG, "color_transfer": None}, "tin=arib-std-b67"),
        ({"hdr_format": HdrFormat.DOLBY_VISION, "color_transfer": None}, "tin=smpte2084"),
        ({"hdr_format": HdrFormat.HDR10, "color_range": "pc"}, "rin=full"),
    ],
)
def test_tone_mapping_input(
    fields: dict[str, Any], expected: str, source: Path, library: Path, output: Path
) -> None:
    analysis = media(videos=(video(bit_depth=10, **fields),))
    plan = decision(encode_video(tone_map=True))
    graph = value_after(build(source, library, output, analysis, plan).argv, "-filter_complex")
    assert expected in graph


def test_same_size_needs_no_scaling(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),))
    plan = decision(encode_video(width=1920, height=1080))
    graph = value_after(build(source, library, output, analysis, plan).argv, "-filter_complex")
    assert graph == "[0:0]format=yuv420p[vout]"


def test_rotated_video_is_scaled_upright(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(rotation=90),))
    command = build(source, library, output, analysis, decision(encode_video()))
    assert "scale=w=720:h=1280" in value_after(command.argv, "-filter_complex")
    assert command.video_size == (720, 1280)
    copied = build(
        source, library, output, analysis, decision(copy_video(), mode=PlaybackMode.REMUX)
    )
    assert copied.video_size == (1080, 1920)


def test_hdr10_is_kept_with_x265(source: Path, library: Path, output: Path) -> None:
    mastering = MasteringDisplay(
        red_x=0.68,
        red_y=0.32,
        green_x=0.265,
        green_y=0.69,
        blue_x=0.15,
        blue_y=0.06,
        white_point_x=0.3127,
        white_point_y=0.329,
        min_luminance=0.0001,
        max_luminance=1000.0,
    )
    analysis = media(
        videos=(
            video(
                hdr_format=HdrFormat.HDR10,
                bit_depth=10,
                mastering_display=mastering,
                content_light_level=ContentLightLevel(max_content=1000, max_average=400),
            ),
        )
    )
    plan = encode_video(codec="hevc", codec_tag="hvc1", bit_depth=10, dynamic_range=HdrFormat.HDR10)
    argv = build(source, library, output, analysis, decision(plan)).argv
    assert value_after(argv, "-c:v") == "libx265"
    assert value_after(argv, "-profile:v") == "main10"
    params = value_after(argv, "-x265-params").split(":")
    assert params[:2] == ["log-level=error", "open-gop=0"]
    assert "hdr10=1" in params
    assert "transfer=smpte2084" in params
    assert (
        "master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"
        in params
    )
    assert "max-cll=1000,400" in params
    assert value_after(argv, "-color_trc") == "smpte2084"
    assert value_after(argv, "-color_primaries") == "bt2020"
    assert value_after(argv, "-colorspace") == "bt2020nc"
    assert value_after(argv, "-filter_complex").endswith("format=yuv420p10le[vout]")


def test_hdr10_without_static_metadata(source: Path, library: Path, output: Path) -> None:
    analysis = media(
        videos=(
            video(
                hdr_format=HdrFormat.HDR10,
                bit_depth=10,
                mastering_display=MasteringDisplay(red_x=0.68),
                content_light_level=ContentLightLevel(max_content=1000),
            ),
        )
    )
    plan = encode_video(codec="hevc", bit_depth=10, dynamic_range=HdrFormat.HDR10)
    params = value_after(
        build(source, library, output, analysis, decision(plan)).argv, "-x265-params"
    )
    assert "hdr10=1" in params
    assert "master-display" not in params
    assert "max-cll" not in params


def test_hlg_is_kept_with_x265(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(hdr_format=HdrFormat.HLG, bit_depth=10),))
    plan = encode_video(codec="hevc", bit_depth=10, dynamic_range=HdrFormat.HLG)
    argv = build(source, library, output, analysis, decision(plan)).argv
    params = value_after(argv, "-x265-params").split(":")
    assert "transfer=arib-std-b67" in params
    assert "hdr10=1" not in params
    assert value_after(argv, "-color_trc") == "arib-std-b67"


@pytest.mark.parametrize(("profile", "tag"), [(8, "hvc1"), (5, "dvh1")])
def test_dolby_vision_copy(
    profile: int, tag: str, source: Path, library: Path, output: Path
) -> None:
    dolby_vision = DolbyVision(
        profile=profile, level=6, base_layer_compatibility_id=1 if profile == 8 else 0
    )
    analysis = media(videos=(video(hdr_format=HdrFormat.DOLBY_VISION, dolby_vision=dolby_vision),))
    plan = copy_video(dynamic_range=HdrFormat.DOLBY_VISION)
    argv = build(source, library, output, analysis, decision(plan, mode=PlaybackMode.REMUX)).argv
    assert value_after(argv, "-strict") == "unofficial"
    assert value_after(argv, "-tag:v") == tag


def test_dolby_vision_shown_as_hdr10_is_copied_plainly(
    source: Path, library: Path, output: Path
) -> None:
    dolby_vision = DolbyVision(profile=8, level=6, base_layer_compatibility_id=1)
    analysis = media(videos=(video(hdr_format=HdrFormat.DOLBY_VISION, dolby_vision=dolby_vision),))
    plan = copy_video(dynamic_range=HdrFormat.HDR10)
    argv = build(source, library, output, analysis, decision(plan, mode=PlaybackMode.REMUX)).argv
    assert "-strict" not in argv


# --------------------------------------------------------------------------
# subtitles


def test_text_subtitles_are_rendered_after_scaling(
    source: Path, library: Path, output: Path
) -> None:
    subtitles = (
        SubtitleStream(index=2, codec="subrip", text_based=True),
        SubtitleStream(index=3, codec="ass", text_based=True),
    )
    analysis = media(videos=(video(),), audios=(audio(),), subtitles=subtitles)
    burn = SubtitlePlan(stream_index=3, delivery=SubtitleDelivery.BURN_IN, format="ass")
    graph = value_after(
        build(source, library, output, analysis, decision(encode_video(), subtitle=burn)).argv,
        "-filter_complex",
    )
    # Quoted at the option level, quotes escaped at the filtergraph level;
    # the test path holds no other special characters.
    assert graph == (
        f"[0:0]scale=w=1280:h=720,subtitles=filename=\\'{source}\\':si=1,format=yuv420p[vout]"
    )


def test_text_subtitles_keep_file_time_after_seeking(
    source: Path, library: Path, output: Path
) -> None:
    subtitles = (SubtitleStream(index=2, codec="subrip", text_based=True),)
    analysis = media(videos=(video(),), subtitles=subtitles)
    burn = SubtitlePlan(stream_index=2, delivery=SubtitleDelivery.BURN_IN, format="subrip")
    graph = value_after(
        build(
            source,
            library,
            output,
            analysis,
            decision(encode_video(), subtitle=burn),
            hls=HlsOptions(segment_seconds=6, start_segment=9),
        ).argv,
        "-filter_complex",
    )
    assert graph.startswith("[0:0]scale=w=1280:h=720,setpts=PTS+54/TB,subtitles=")
    assert graph.endswith(":si=0,setpts=PTS-54/TB,format=yuv420p[vout]")


def test_picture_subtitles_are_overlaid_before_scaling(
    source: Path, library: Path, output: Path
) -> None:
    subtitles = (SubtitleStream(index=2, codec="hdmv_pgs_subtitle", text_based=False),)
    analysis = media(videos=(video(interlaced=True),), subtitles=subtitles)
    burn = SubtitlePlan(
        stream_index=2, delivery=SubtitleDelivery.BURN_IN, format="hdmv_pgs_subtitle"
    )
    graph = value_after(
        build(
            source,
            library,
            output,
            analysis,
            decision(encode_video(deinterlace=True), subtitle=burn),
        ).argv,
        "-filter_complex",
    )
    assert graph == (
        "[0:0]bwdif=mode=send_frame[base];"
        "[base][0:2]overlay=x=(W-w)/2:y=H-h:eof_action=pass[sub];"
        "[sub]scale=w=1280:h=720,format=yuv420p[vout]"
    )


def test_picture_subtitles_without_other_filters(source: Path, library: Path, output: Path) -> None:
    subtitles = (SubtitleStream(index=2, codec="dvd_subtitle", text_based=False),)
    analysis = media(videos=(video(),), subtitles=subtitles)
    burn = SubtitlePlan(stream_index=2, delivery=SubtitleDelivery.BURN_IN, format="dvd_subtitle")
    graph = value_after(
        build(
            source,
            library,
            output,
            analysis,
            decision(encode_video(width=1920, height=1080), subtitle=burn),
        ).argv,
        "-filter_complex",
    )
    assert graph.startswith("[0:0]null[base];")


def test_burn_in_needs_a_transcode(source: Path, library: Path, output: Path) -> None:
    subtitles = (SubtitleStream(index=2, codec="subrip", text_based=True),)
    analysis = media(videos=(video(),), subtitles=subtitles)
    burn = SubtitlePlan(stream_index=2, delivery=SubtitleDelivery.BURN_IN, format="subrip")
    with pytest.raises(MediaCommandError, match="only be burned in while the video is transcoded"):
        build(source, library, output, analysis, decision(copy_video(), subtitle=burn))


def test_external_subtitles_are_not_part_of_the_stream(
    source: Path, library: Path, output: Path
) -> None:
    subtitles = (SubtitleStream(index=2, codec="subrip", text_based=True),)
    analysis = media(videos=(video(),), subtitles=subtitles)
    external = SubtitlePlan(stream_index=2, delivery=SubtitleDelivery.EXTERNAL, format="webvtt")
    argv = build(
        source, library, output, analysis, decision(encode_video(), subtitle=external)
    ).argv
    assert "subtitles=" not in value_after(argv, "-filter_complex")
    assert "0:2" not in argv


@pytest.mark.parametrize(
    "path_text",
    [
        "Film: \"Teil\" 2 [it's], 100%; ok/Film, it's [2] a=b;c\\d%.mkv",
        "plain/movie.mkv",
        "quote's/'leading and trailing'.mkv",
    ],
)
def test_filtergraph_escaping_round_trips(path_text: str, tmp_path: Path) -> None:
    """Undo FFmpeg's two escaping levels the way its parser does."""
    library = tmp_path / "library"
    path = library / path_text
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    output = tmp_path / "out"
    output.mkdir()
    subtitles = (SubtitleStream(index=2, codec="subrip", text_based=True),)
    analysis = media(videos=(video(),), subtitles=subtitles)
    burn = SubtitlePlan(stream_index=2, delivery=SubtitleDelivery.BURN_IN, format="subrip")
    graph = value_after(
        build(
            path,
            library,
            output,
            analysis,
            decision(encode_video(width=1920, height=1080), subtitle=burn),
        ).argv,
        "-filter_complex",
    )
    description = graph.removeprefix("[0:0]").removesuffix(",format=yuv420p[vout]")
    options = _unescape(description).removeprefix("subtitles=")
    assert options.endswith(":si=0")
    key, _, value = options.removesuffix(":si=0").partition("=")
    assert key == "filename"
    assert _unescape(value) == str(path.resolve())


def _unescape(text: str) -> str:
    """One level of av_get_token: backslash escapes one character, quotes are literal."""
    result: list[str] = []
    quoted = False
    characters = iter(text)
    for character in characters:
        if quoted:
            if character == "'":
                quoted = False
            else:
                result.append(character)
        elif character == "\\":
            result.append(next(characters))
        elif character == "'":
            quoted = True
        else:
            result.append(character)
    return "".join(result)


# --------------------------------------------------------------------------
# audio


@pytest.mark.parametrize(
    ("codec", "channels", "encoder", "layout", "opus_family"),
    [
        ("aac", 2, "aac", "stereo", False),
        ("aac", 6, "aac", "5.1", False),
        ("opus", 2, "libopus", "stereo", False),
        ("opus", 6, "libopus", "5.1", True),
        ("opus", 8, "libopus", "7.1", True),
        ("opus", 4, "libopus", "quad", True),
        ("mp3", 1, "libmp3lame", "mono", False),
        ("ac3", 6, "ac3", "5.1", False),
        ("eac3", 6, "eac3", "5.1", False),
        ("flac", 8, "flac", "7.1", False),
    ],
)
def test_audio_encoding(
    codec: str,
    channels: int,
    encoder: str,
    layout: str,
    opus_family: bool,
    source: Path,
    library: Path,
    output: Path,
) -> None:
    analysis = media(audios=(audio(),))
    argv = build(
        source, library, output, analysis, decision(audio_plan=encode_audio(codec, channels))
    ).argv
    assert value_after(argv, "-map") == "0:1"
    assert value_after(argv, "-c:a:0") == encoder
    assert value_after(argv, "-ch_layout:a:0") == layout
    assert value_after(argv, "-ar:a:0") == "48000"
    assert value_after(argv, "-b:a:0") == "128000"
    assert ("-mapping_family:a:0" in argv) is opus_family


def test_audio_without_known_values(source: Path, library: Path, output: Path) -> None:
    analysis = media(audios=(audio(),))
    plan = encode_audio("flac", channels=2, bitrate=None, sample_rate=None)
    argv = build(source, library, output, analysis, decision(audio_plan=plan)).argv
    assert "-b:a:0" not in argv
    assert "-ar:a:0" not in argv
    with pytest.raises(MediaCommandError, match="no channel layout for 12 channels"):
        build(source, library, output, analysis, decision(audio_plan=encode_audio(channels=12)))


def test_aac_copy_strips_adts_headers(source: Path, library: Path, output: Path) -> None:
    analysis = media(audios=(audio(codec="aac"),))
    argv = build(
        source,
        library,
        output,
        analysis,
        decision(audio_plan=copy_audio(codec="aac"), mode=PlaybackMode.REMUX),
    ).argv
    assert value_after(argv, "-bsf:a:0") == "aac_adtstoasc"


# --------------------------------------------------------------------------
# refused requests


def test_direct_play_has_no_command(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),))
    plan = decision(copy_video(), mode=PlaybackMode.DIRECT_PLAY)
    with pytest.raises(MediaCommandError, match="direct play"):
        build(source, library, output, analysis, plan)


def test_streams_must_exist(source: Path, library: Path, output: Path) -> None:
    analysis = media(videos=(video(),), audios=(audio(),))
    with pytest.raises(MediaCommandError, match="selects no stream"):
        build(source, library, output, analysis, decision())
    with pytest.raises(MediaCommandError, match="stream 1 is not a video stream"):
        build(source, library, output, analysis, decision(copy_video(stream_index=1)))
    with pytest.raises(MediaCommandError, match="stream 0 is not an audio stream"):
        build(source, library, output, analysis, decision(audio_plan=copy_audio(stream_index=0)))
    burn = SubtitlePlan(stream_index=5, delivery=SubtitleDelivery.BURN_IN, format="subrip")
    with pytest.raises(MediaCommandError, match="stream 5 is not a subtitle stream"):
        build(source, library, output, analysis, decision(encode_video(), subtitle=burn))


def test_source_must_be_inside_the_library(tmp_path: Path, library: Path, output: Path) -> None:
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"")
    analysis = media(videos=(video(),))
    with pytest.raises(MediaPathError, match="outside the library roots"):
        build(outside, library, output, analysis, decision(copy_video(), mode=PlaybackMode.REMUX))


def test_output_must_be_outside_the_library(source: Path, library: Path, tmp_path: Path) -> None:
    analysis = media(videos=(video(),))
    plan = decision(copy_video(), mode=PlaybackMode.REMUX)
    inside = library / "cache"
    inside.mkdir()
    for directory in (library, inside):
        with pytest.raises(MediaPathError, match="must not be written into a media library"):
            build(source, library, directory, analysis, plan)
    link = tmp_path / "link-to-library"
    link.symlink_to(library, target_is_directory=True)
    with pytest.raises(MediaPathError, match="must not be written into a media library"):
        build(source, library, link, analysis, plan)


def test_output_directory_checks(tmp_path: Path, library: Path) -> None:
    with pytest.raises(MediaPathError, match="absolute"):
        output_directory("relative/dir", [library])
    with pytest.raises(MediaPathError, match="does not exist"):
        output_directory(tmp_path / "missing", [library])
    file = tmp_path / "file"
    file.write_bytes(b"")
    with pytest.raises(MediaPathError, match="not a directory"):
        output_directory(file, [library])
    assert output_directory(tmp_path, [library / "missing-root"]) == tmp_path.resolve()


def test_percent_in_the_output_directory_is_refused(
    source: Path, library: Path, tmp_path: Path
) -> None:
    directory = tmp_path / "100%d done"
    directory.mkdir()
    analysis = media(videos=(video(),))
    plan = decision(copy_video(), mode=PlaybackMode.REMUX)
    with pytest.raises(MediaPathError, match="must not contain '%'"):
        build(source, library, directory, analysis, plan)


# --------------------------------------------------------------------------
# subtitle conversion


def test_subtitle_conversion_command(source: Path, library: Path, output: Path) -> None:
    subtitles = (SubtitleStream(index=2, codec="subrip", text_based=True),)
    analysis = media(videos=(video(),), subtitles=subtitles)
    command = build_subtitle_command(
        source, analysis, 2, output / "eng.vtt", allowed_roots=[library], tools=TOOLS
    )
    argv = command.argv
    assert value_after(argv, "-i") == f"file:{source}"
    assert value_after(argv, "-map") == "0:2"
    assert value_after(argv, "-c:s") == "webvtt"
    assert value_after(argv, "-f") == "webvtt"
    assert argv[-1] == f"file:{output / 'eng.vtt'}"
    assert command.output == output / "eng.vtt"
    ass = build_subtitle_command(
        source,
        analysis,
        2,
        output / "eng.ass",
        allowed_roots=[library],
        tools=TOOLS,
        output_format="ass",
    )
    assert value_after(ass.argv, "-c:s") == "ass"


def test_subtitle_conversion_refusals(
    source: Path, library: Path, output: Path, tmp_path: Path
) -> None:
    subtitles = (
        SubtitleStream(index=2, codec="subrip", text_based=True),
        SubtitleStream(index=3, codec="hdmv_pgs_subtitle", text_based=False),
    )
    analysis = media(videos=(video(),), subtitles=subtitles)

    def convert(index: int, target: Path | str, output_format: str = "webvtt") -> FfmpegCommand:
        return build_subtitle_command(
            source,
            analysis,
            index,
            target,
            allowed_roots=[library],
            tools=TOOLS,
            output_format=output_format,
        )

    with pytest.raises(MediaCommandError, match="are pictures"):
        convert(3, output / "x.vtt")
    with pytest.raises(MediaCommandError, match="not a subtitle stream"):
        convert(0, output / "x.vtt")
    with pytest.raises(MediaCommandError, match="unknown subtitle format 'pgs'"):
        convert(2, output / "x.sup", "pgs")
    with pytest.raises(MediaPathError, match="absolute file path"):
        convert(2, "x.vtt")
    with pytest.raises(MediaPathError, match="must not be written into a media library"):
        convert(2, library / "Film (2026).eng.vtt")
    with pytest.raises(MediaPathError, match="does not exist"):
        convert(2, tmp_path / "missing" / "x.vtt")
    link = output / "link.vtt"
    link.symlink_to(source)
    with pytest.raises(MediaPathError, match="regular file name"):
        convert(2, link)


def test_subtitles_of_a_file_are_converted_in_one_pass(
    source: Path, library: Path, output: Path
) -> None:
    subtitles = (
        SubtitleStream(index=2, codec="subrip", text_based=True),
        SubtitleStream(index=3, codec="hdmv_pgs_subtitle", text_based=False),
        SubtitleStream(index=4, codec="ass", text_based=True),
    )
    analysis = media(videos=(video(),), subtitles=subtitles)
    command = build_subtitles_command(
        source, analysis, [2, 4], output, allowed_roots=[library], max_file_bytes=1000, tools=TOOLS
    )
    argv = list(command.argv)
    assert argv.count("-i") == 1
    assert value_after(command.argv, "-i") == f"file:{source}"
    first = argv.index("-map")
    second = argv.index("-map", first + 1)
    assert argv[first : second] == [
        "-map", "0:2", "-c:s", "webvtt", "-map_metadata", "-1", "-map_chapters", "-1",
        "-fs", "1000", "-f", "webvtt", f"file:{output / '2.vtt'}",
    ]  # fmt: skip
    assert argv.count("-fs") == 2  # an output option: one limit per file
    assert argv[second + 1] == "0:4"
    assert argv[-1] == f"file:{output / '4.vtt'}"
    assert command.output == output / "2.vtt"

    def convert(indexes: list[int], directory: Path, limit: int = 1000) -> FfmpegCommand:
        return build_subtitles_command(
            source,
            analysis,
            indexes,
            directory,
            allowed_roots=[library],
            max_file_bytes=limit,
            tools=TOOLS,
        )

    with pytest.raises(MediaCommandError, match="are pictures"):
        convert([2, 3], output)
    with pytest.raises(MediaCommandError, match="not a subtitle stream"):
        convert([0], output)
    with pytest.raises(MediaCommandError, match="each subtitle stream once"):
        convert([2, 2], output)
    with pytest.raises(MediaCommandError, match="each subtitle stream once"):
        convert([], output)
    with pytest.raises(MediaPathError, match="must not be written into a media library"):
        convert([2], library)
    with pytest.raises(MediaCommandError, match="size limit"):
        convert([2], output, limit=0)


# --------------------------------------------------------------------------
# download copies


def copy_plan(
    video_plan: VideoPlan | None = None,
    audio: tuple[CopyAudio, ...] = (),
    subtitles: tuple[CopySubtitle, ...] = (),
) -> CopyPlan:
    return CopyPlan(
        quality=CopyQuality.MEDIUM,
        video=video_plan or encode_video(codec="hevc", codec_tag="hvc1"),
        audio=audio,
        subtitles=subtitles,
    )


COPY_STREAMS = media(
    videos=(video(),),
    audios=(audio(1), audio(2, codec="aac", channels=2)),
    subtitles=(
        SubtitleStream(index=3, codec="subrip", text_based=True),
        SubtitleStream(index=4, codec="ass", text_based=True),
        SubtitleStream(index=5, codec="hdmv_pgs_subtitle", text_based=False),
    ),
)


def build_copy(
    source: Path, library: Path, output: Path, plan: CopyPlan, **options: Any
) -> FfmpegCommand:
    values: dict[str, Any] = {"max_file_bytes": 5_000_000_000, "tools": TOOLS}
    values.update(options)
    return build_copy_command(
        source, COPY_STREAMS, plan, output / "copy.mp4", allowed_roots=[library], **values
    )


def test_copy_command_layout(source: Path, library: Path, output: Path) -> None:
    plan = copy_plan(
        audio=(
            CopyAudio(plan=encode_audio(channels=6, bitrate=384_000), language="ger", default=True),
            CopyAudio(plan=copy_audio(stream_index=2, codec="aac"), language="eng"),
        ),
        subtitles=(
            CopySubtitle(stream_index=3, language="eng"),
            CopySubtitle(stream_index=4, language="ger", forced=True),
        ),
    )
    command = build_copy(source, library, output, plan)
    argv = list(command.argv)
    # Lower CPU priority than playback, progress blocks on stdout.
    assert argv[:4] == ["nice", "-n", "10", "/opt/ffmpeg/ffmpeg"]
    assert value_after(command.argv, "-progress") == "pipe:1"
    assert value_after(command.argv, "-i") == f"file:{source}"
    assert value_after(command.argv, "-c:v") == "libx265"
    assert value_after(command.argv, "-tag:v") == "hvc1"
    assert value_after(command.argv, "-disposition:v:0") == "default"
    # Keyframes every 4 s, so players can seek in the copy.
    assert value_after(command.argv, "-force_key_frames") == "expr:gte(t,n_forced*4)"
    maps = [value_after(tuple(argv[i:]), "-map") for i, a in enumerate(argv) if a == "-map"]
    assert maps == ["[vout]", "0:1", "0:2", "0:3", "0:4"]
    first_audio = argv.index("0:1") + 1
    assert argv[first_audio : argv.index("0:2") - 1] == [
        "-c:a:0", "aac", "-profile:a:0", "aac_low", "-ch_layout:a:0", "5.1",
        "-ar:a:0", "48000", "-b:a:0", "384000",
        "-metadata:s:a:0", "language=ger", "-disposition:a:0", "default",
    ]  # fmt: skip
    assert argv[argv.index("0:2") + 1 : argv.index("0:3") - 1] == [
        "-c:a:1", "copy", "-bsf:a:1", "aac_adtstoasc",
        "-metadata:s:a:1", "language=eng", "-disposition:a:1", "0",
    ]  # fmt: skip
    assert argv[argv.index("0:3") + 1 : argv.index("0:4") - 1] == [
        "-c:s:0", "mov_text", "-metadata:s:s:0", "language=eng", "-disposition:s:0", "0",
    ]  # fmt: skip
    assert argv[argv.index("0:4") + 1 :] == [
        "-c:s:1", "mov_text", "-metadata:s:s:1", "language=ger", "-disposition:s:1", "forced",
        "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
        "-fs", "5000000000", "-f", "mp4", f"file:{output / 'copy.mp4'}",
    ]  # fmt: skip
    assert command.output == output / "copy.mp4"
    assert command.source == source
    assert command.video_size == (1280, 720)


def test_copy_command_with_copied_video(source: Path, library: Path, output: Path) -> None:
    plan = copy_plan(copy_video(), audio=(CopyAudio(plan=copy_audio(codec="aac")),))
    argv = build_copy(source, library, output, plan).argv
    assert value_after(argv, "-c:v") == "copy"
    assert value_after(argv, "-tag:v") == "hvc1"
    assert "-filter_complex" not in argv
    assert "-force_key_frames" not in argv
    assert value_after(argv, "-metadata:s:a:0") == "language=und"
    assert value_after(argv, "-disposition:a:0") == "0"
    assert "-c:s:0" not in argv


def test_copy_command_with_compatible_h264(source: Path, library: Path, output: Path) -> None:
    plan = copy_plan(encode_video(), audio=(CopyAudio(plan=encode_audio(), default=True),))
    argv = build_copy(source, library, output, plan, encoding=EncodingOptions(threads=4)).argv
    assert value_after(argv, "-c:v") == "libx264"
    assert value_after(argv, "-tag:v") == "avc1"
    assert value_after(argv, "-ch_layout:a:0") == "stereo"
    assert value_after(argv, "-threads") == "4"


@pytest.mark.parametrize(
    ("language", "written"),
    [("ger", "ger"), ("eng", "eng"), (None, "und"), ("en", "und"), ("ENG", "und"), ("x;y", "und")],
)
def test_copy_track_languages(
    source: Path, library: Path, output: Path, language: str | None, written: str
) -> None:
    plan = copy_plan(subtitles=(CopySubtitle(stream_index=3, language=language),))
    argv = build_copy(source, library, output, plan).argv
    assert value_after(argv, "-metadata:s:s:0") == f"language={written}"


def test_copy_command_refusals(source: Path, library: Path, output: Path, tmp_path: Path) -> None:
    with pytest.raises(MediaCommandError, match="size limit of a copy must be positive"):
        build_copy(source, library, output, copy_plan(), max_file_bytes=0)
    with pytest.raises(MediaCommandError, match="subtitles are pictures"):
        build_copy(source, library, output, copy_plan(subtitles=(CopySubtitle(stream_index=5),)))
    with pytest.raises(MediaCommandError, match="not a subtitle stream"):
        build_copy(source, library, output, copy_plan(subtitles=(CopySubtitle(stream_index=1),)))
    not_audio = copy_plan(audio=(CopyAudio(plan=copy_audio(stream_index=3)),))
    with pytest.raises(MediaCommandError, match="not an audio stream"):
        build_copy(source, library, output, not_audio)
    for wrong in (encode_audio(codec="ac3", channels=6), encode_audio(channels=8)):
        plan = copy_plan(audio=(CopyAudio(plan=wrong),))
        with pytest.raises(MediaCommandError, match=r"AAC audio in stereo or 5\.1"):
            build_copy(source, library, output, plan)

    def to(target: Path) -> FfmpegCommand:
        return build_copy_command(
            source,
            COPY_STREAMS,
            copy_plan(),
            target,
            allowed_roots=[library],
            max_file_bytes=1000,
            tools=TOOLS,
        )

    with pytest.raises(MediaCommandError, match=r"is an \.mp4 file"):
        to(output / "copy.mkv")
    with pytest.raises(MediaPathError, match="must not be written into a media library"):
        to(library / "copy.mp4")
    with pytest.raises(MediaPathError, match="does not exist"):
        to(tmp_path / "missing" / "copy.mp4")
    with pytest.raises(MediaPathError):
        build_copy_command(
            tmp_path / "elsewhere.mkv",
            COPY_STREAMS,
            copy_plan(),
            output / "copy.mp4",
            allowed_roots=[library],
            max_file_bytes=1000,
            tools=TOOLS,
        )


# --------------------------------------------------------------------------
# running and progress


def _fake_ffmpeg(directory: Path, body: str) -> MediaTools:
    script = directory / "fake-ffmpeg"
    script.write_text(f"#!{sys.executable}\nimport sys\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return MediaTools(ffprobe="ffprobe", ffmpeg=str(script))


async def test_failed_run_reports_cleaned_errors(
    source: Path, library: Path, output: Path, tmp_path: Path
) -> None:
    tools = _fake_ffmpeg(
        tmp_path,
        f"sys.stderr.write('[matroska @ 0x55d1] {source}: Invalid data\\n')\n"
        f"sys.stderr.write('Could not write {output}/segment_00000.m4s\\n')\n"
        "sys.exit(187)",
    )
    analysis = media(videos=(video(),))
    command = build_hls_command(
        source,
        analysis,
        decision(copy_video(), mode=PlaybackMode.REMUX),
        output,
        allowed_roots=[library],
        tools=tools,
    )
    with pytest.raises(TranscodeError, match="exit status 187") as caught:
        await run_ffmpeg(command, time_limit=10)
    assert caught.value.code == "media_transcode_failed"
    assert caught.value.detail == (
        "[matroska] Film (2026).mkv: Invalid data\nCould not write session-1/segment_00000.m4s"
    )


async def test_successful_run_passes_the_environment(
    source: Path, library: Path, output: Path, tmp_path: Path
) -> None:
    tools = _fake_ffmpeg(tmp_path, "import os\nprint(os.environ.get('SVT_LOG'))")
    analysis = media(videos=(video(),))
    command = build_hls_command(
        source,
        analysis,
        decision(encode_video(codec="av1", codec_tag=None)),
        output,
        allowed_roots=[library],
        tools=tools,
    )
    result = await run_ffmpeg(command, time_limit=10)
    assert result.stdout.decode().strip() == "1"


def test_progress_parser() -> None:
    parser = ProgressParser()
    block = [
        "frame=48",
        "fps=0.00",
        "stream_0_0_q=28.0",
        "bitrate=N/A",
        "total_size=1024",
        "out_time_us=1920000",
        "out_time_ms=1920000",
        "out_time=00:00:01.920000",
        "dup_frames=0",
        "drop_frames=0",
        "speed=3.84x",
    ]
    assert all(parser.feed(line) is None for line in block)
    snapshot = parser.feed("progress=continue")
    assert snapshot is not None
    assert snapshot.frame == 48
    assert snapshot.out_time_seconds == pytest.approx(1.92)
    assert snapshot.speed == pytest.approx(3.84)
    assert snapshot.total_size == 1024
    assert not snapshot.finished

    assert parser.feed("garbage without separator") is None
    assert parser.feed("out_time_us=N/A") is None
    assert parser.feed("speed=N/A") is None
    end = parser.feed("progress=end\n")
    assert end is not None
    assert end.finished
    assert end.out_time_seconds is None
    assert end.speed is None
    assert end.frame is None
    negative = ProgressParser()
    negative.feed("out_time_us=-23220")
    first = negative.feed("progress=continue")
    assert first is not None
    assert first.out_time_seconds == 0
