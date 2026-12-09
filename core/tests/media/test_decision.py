"""Work package M3: playback decisions, table-driven over every mode and reason."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from framehall.media import (
    BASELINE_CAPABILITIES,
    AudioCodecSupport,
    AudioStream,
    ClientCapabilities,
    Delivery,
    Disposition,
    DolbyVision,
    FrameRate,
    HdrFormat,
    MediaAnalysis,
    MediaKind,
    PlaybackDecision,
    PlaybackMode,
    PlaybackNotPossibleError,
    PlaybackRequest,
    PlaybackStreamNotFoundError,
    ReasonCode,
    StreamAction,
    SubtitleDelivery,
    SubtitleStream,
    TranscodeSettings,
    VideoCodecSupport,
    VideoStream,
    decide_playback,
)

R = ReasonCode
M = PlaybackMode

# --------------------------------------------------------------------------
# builders


def video(index: int = 0, **fields: Any) -> VideoStream:
    values: dict[str, Any] = {
        "index": index,
        "codec": "h264",
        "codec_tag": "avc1",
        "profile": "High",
        "level": 40,
        "width": 1920,
        "height": 1080,
        "bit_depth": 8,
        "frame_rate": FrameRate(numerator=24000, denominator=1001),
        "interlaced": False,
        "disposition": Disposition(default=True),
    }
    values.update(fields)
    return VideoStream(**values)


def audio(index: int = 1, *, default: bool = True, **fields: Any) -> AudioStream:
    values: dict[str, Any] = {
        "index": index,
        "codec": "aac",
        "channels": 2,
        "sample_rate": 48000,
        "bitrate": 128_000,
        "language": "eng",
        "disposition": Disposition(default=default),
    }
    values.update(fields)
    return AudioStream(**values)


def subtitle(index: int = 3, codec: str = "subrip", **fields: Any) -> SubtitleStream:
    text_based = codec in {"subrip", "ass", "webvtt", "mov_text"}
    values: dict[str, Any] = {"index": index, "codec": codec, "text_based": text_based}
    values.update(fields)
    return SubtitleStream(**values)


def media(
    container: str = "mp4",
    videos: tuple[VideoStream, ...] | None = None,
    audios: tuple[AudioStream, ...] | None = None,
    subtitles: tuple[SubtitleStream, ...] = (),
    bitrate: int | None = 6_000_000,
) -> MediaAnalysis:
    videos = (video(),) if videos is None else videos
    audios = (audio(),) if audios is None else audios
    if videos:
        kind = MediaKind.VIDEO
    elif audios:
        kind = MediaKind.AUDIO
    else:
        kind = MediaKind.SUBTITLE
    return MediaAnalysis(
        media_kind=kind,
        container=container,
        format_names=(container,),
        duration_seconds=5400.0,
        size_bytes=4_000_000_000,
        bitrate=bitrate,
        video_streams=videos,
        audio_streams=audios,
        subtitle_streams=subtitles,
    )


def audio_only(container: str, stream: AudioStream, bitrate: int = 900_000) -> MediaAnalysis:
    return media(container, videos=(), audios=(stream,), bitrate=bitrate)


def hevc(**fields: Any) -> VideoStream:
    values: dict[str, Any] = {
        "codec": "hevc",
        "codec_tag": "hvc1",
        "profile": "Main 10",
        "level": 153,
        "width": 3840,
        "height": 2160,
        "bit_depth": 10,
    }
    values.update(fields)
    return video(**values)


DV_8_1 = DolbyVision(
    profile=8,
    level=6,
    rpu_present=True,
    base_layer_present=True,
    base_layer_compatibility_id=1,
)
DV_5 = DolbyVision(
    profile=5,
    level=6,
    rpu_present=True,
    base_layer_present=True,
    base_layer_compatibility_id=0,
)

# --------------------------------------------------------------------------
# client profiles used in the tables

BROWSER = ClientCapabilities(
    containers=("mp4", "m4v", "m4a", "webm", "mp3"),
    video_codecs=(
        VideoCodecSupport(codec="h264", max_level=52),
        VideoCodecSupport(
            codec="vp9",
            max_bit_depth=10,
            dynamic_ranges=(HdrFormat.SDR, HdrFormat.HDR10, HdrFormat.HLG),
        ),
        VideoCodecSupport(codec="av1", max_bit_depth=10),
    ),
    audio_codecs=(
        AudioCodecSupport(codec="aac", max_channels=6),
        AudioCodecSupport(codec="opus", max_channels=8),
        AudioCodecSupport(codec="mp3"),
        AudioCodecSupport(codec="flac", max_channels=8, max_sample_rate=48000),
    ),
    subtitle_formats=("webvtt",),
)

APPLE_TV = ClientCapabilities(
    containers=("mp4", "m4v", "mov"),
    video_codecs=(
        VideoCodecSupport(codec="h264", max_level=52, max_width=3840, max_height=2160),
        VideoCodecSupport(
            codec="hevc",
            codec_tags=("hvc1",),
            max_width=3840,
            max_height=2160,
            max_bit_depth=10,
            dynamic_ranges=(HdrFormat.SDR, HdrFormat.HDR10, HdrFormat.HLG),
        ),
    ),
    audio_codecs=(
        AudioCodecSupport(codec="aac", max_channels=8),
        AudioCodecSupport(codec="ac3", max_channels=6),
        AudioCodecSupport(codec="eac3", max_channels=8),
    ),
    subtitle_formats=("webvtt",),
    embedded_subtitle_codecs=("mov_text",),
    audio_track_selection=True,
)

APPLE_TV_DV = APPLE_TV.model_copy(
    update={
        "video_codecs": (
            APPLE_TV.video_codecs[0],
            APPLE_TV.video_codecs[1].model_copy(
                update={
                    "dynamic_ranges": (
                        HdrFormat.SDR,
                        HdrFormat.HDR10,
                        HdrFormat.HLG,
                        HdrFormat.DOLBY_VISION,
                    )
                }
            ),
        )
    }
)

SDR_HEVC_TV = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(
        VideoCodecSupport(codec="h264"),
        VideoCodecSupport(codec="hevc", max_bit_depth=10),
    ),
    audio_codecs=(AudioCodecSupport(codec="aac", max_channels=6),),
)

DESKTOP = ClientCapabilities(
    containers=("matroska", "mp4", "mpegts", "mov"),
    video_codecs=(
        VideoCodecSupport(codec="h264", interlaced=False),
        VideoCodecSupport(codec="hevc", max_bit_depth=10),
        VideoCodecSupport(codec="mpeg2video"),
    ),
    audio_codecs=(
        AudioCodecSupport(codec="aac", max_channels=8),
        AudioCodecSupport(codec="pcm_s16le", max_channels=8),
        AudioCodecSupport(codec="dts", max_channels=8),
    ),
    subtitle_formats=("webvtt", "ass"),
    embedded_subtitle_codecs=("hdmv_pgs_subtitle", "subrip", "ass"),
    audio_track_selection=True,
)

LOW_FPS = ClientCapabilities(
    containers=("mp4",),
    video_codecs=(VideoCodecSupport(codec="h264", max_frame_rate=30),),
    audio_codecs=(AudioCodecSupport(codec="aac"),),
)

NO_SUBTITLES = BASELINE_CAPABILITIES.model_copy(update={"subtitle_formats": ()})
HEVC_ENCODER = TranscodeSettings(video_encoders=("hevc", "h264"))

# --------------------------------------------------------------------------
# the table


@dataclass(frozen=True)
class Case:
    name: str
    analysis: MediaAnalysis
    client: ClientCapabilities
    mode: PlaybackMode
    reasons: tuple[ReasonCode, ...] = ()
    request: PlaybackRequest = field(default_factory=PlaybackRequest)
    settings: TranscodeSettings = field(default_factory=TranscodeSettings)
    copy_video: bool = True


CASES = [
    # direct play
    Case("h264 aac mp4 on the baseline", media(), BASELINE_CAPABILITIES, M.DIRECT_PLAY),
    Case(
        "vp9 opus webm in a browser",
        media(
            "webm",
            (video(codec="vp9", codec_tag=None, profile="Profile 0", level=None),),
            (audio(codec="opus"),),
        ),
        BROWSER,
        M.DIRECT_PLAY,
    ),
    Case(
        "dolby vision 8.1 on an hdr10 tv plays its base layer",
        media(
            "mp4",
            (hevc(hdr_format=HdrFormat.DOLBY_VISION, dolby_vision=DV_8_1),),
            (audio(codec="eac3", channels=6),),
        ),
        APPLE_TV,
        M.DIRECT_PLAY,
    ),
    Case(
        "hdr10 on an hdr10 tv",
        media("mp4", (hevc(hdr_format=HdrFormat.HDR10),)),
        APPLE_TV,
        M.DIRECT_PLAY,
    ),
    Case(
        "hdr10+ on an hdr10 tv",
        media("mp4", (hevc(hdr_format=HdrFormat.HDR10_PLUS),)),
        APPLE_TV,
        M.DIRECT_PLAY,
    ),
    Case(
        "text subtitles are sent separately during direct play",
        media(subtitles=(subtitle(),)),
        BASELINE_CAPABILITIES,
        M.DIRECT_PLAY,
        request=PlaybackRequest(subtitle_stream_index=3),
    ),
    Case(
        "embedded pgs subtitles on a desktop player",
        media("matroska", subtitles=(subtitle(codec="hdmv_pgs_subtitle"),)),
        DESKTOP,
        M.DIRECT_PLAY,
        request=PlaybackRequest(subtitle_stream_index=3),
    ),
    Case(
        "second audio track on a client that switches tracks",
        media(audios=(audio(1), audio(2, default=False, language="deu"))),
        APPLE_TV,
        M.DIRECT_PLAY,
        request=PlaybackRequest(audio_stream_index=2),
    ),
    Case(
        "aac m4a on the baseline",
        audio_only("m4a", audio(0)),
        BASELINE_CAPABILITIES,
        M.DIRECT_PLAY,
    ),
    # remux
    Case(
        "matroska container",
        media("matroska"),
        BASELINE_CAPABILITIES,
        M.REMUX,
        (R.CONTAINER_UNSUPPORTED,),
    ),
    Case(
        "hev1 sample entry on apple",
        media(
            "mp4",
            (
                hevc(
                    codec_tag="hev1",
                    bit_depth=8,
                    profile="Main",
                    width=1920,
                    height=1080,
                    level=123,
                ),
            ),
        ),
        APPLE_TV,
        M.REMUX,
        (R.VIDEO_CODEC_TAG_UNSUPPORTED,),
    ),
    Case(
        "second audio track on a browser",
        media(audios=(audio(1), audio(2, default=False, language="deu"))),
        BASELINE_CAPABILITIES,
        M.REMUX,
        (R.AUDIO_TRACK_SELECTION,),
        request=PlaybackRequest(audio_stream_index=2),
    ),
    Case(
        "direct play turned off",
        media(),
        BASELINE_CAPABILITIES,
        M.REMUX,
        (R.DIRECT_PLAY_DISABLED,),
        request=PlaybackRequest(allow_direct_play=False),
    ),
    Case(
        "keyframes too dense to copy the video into segments",
        media(),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.DIRECT_PLAY_DISABLED, R.VIDEO_KEYFRAMES_TOO_DENSE),
        request=PlaybackRequest(allow_direct_play=False),
        copy_video=False,
    ),
    Case(
        "dense keyframes do not stop direct play",
        media(),
        BASELINE_CAPABILITIES,
        M.DIRECT_PLAY,
        copy_video=False,
    ),
    Case(
        "remux works with transcoding disabled",
        media("matroska"),
        BASELINE_CAPABILITIES,
        M.REMUX,
        (R.CONTAINER_UNSUPPORTED,),
        settings=TranscodeSettings(allow_transcoding=False),
    ),
    Case(
        "mp3 file in a browser without mp3 file support",
        audio_only("mp3", audio(0, codec="mp3")),
        BROWSER.model_copy(update={"containers": ("mp4",)}),
        M.REMUX,
        (R.CONTAINER_UNSUPPORTED,),
    ),
    # direct stream
    Case(
        "ac3 audio on the baseline",
        media(audios=(audio(codec="ac3", channels=6, bitrate=448_000),)),
        BASELINE_CAPABILITIES,
        M.DIRECT_STREAM,
        (R.AUDIO_CODEC_UNSUPPORTED,),
    ),
    Case(
        "5.1 aac on a stereo client",
        media(audios=(audio(channels=6),)),
        BASELINE_CAPABILITIES,
        M.DIRECT_STREAM,
        (R.AUDIO_CHANNELS_UNSUPPORTED,),
    ),
    Case(
        "96 kHz flac in a browser",
        media(audios=(audio(codec="flac", sample_rate=96000, bitrate=None),)),
        BROWSER,
        M.DIRECT_STREAM,
        (R.AUDIO_SAMPLE_RATE_UNSUPPORTED,),
    ),
    Case(
        "pcm cannot be copied into hls",
        media("mov", audios=(audio(codec="pcm_s16le", bitrate=1_536_000),)),
        DESKTOP.model_copy(update={"containers": ("mp4",)}),
        M.DIRECT_STREAM,
        (R.CONTAINER_UNSUPPORTED, R.AUDIO_NOT_STREAMABLE),
    ),
    # transcode
    Case(
        "hevc in matroska on the baseline",
        media("matroska", (hevc(bit_depth=8, profile="Main"),)),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.VIDEO_CODEC_UNSUPPORTED, R.CONTAINER_UNSUPPORTED),
    ),
    Case(
        "unsupported h264 profile",
        media(videos=(video(profile="High 4:4:4 Predictive"),)),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.VIDEO_PROFILE_UNSUPPORTED,),
    ),
    Case(
        "h264 level too high",
        media(videos=(video(level=51),)),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.VIDEO_LEVEL_UNSUPPORTED,),
    ),
    Case(
        "4k h264 on a 1080p client",
        media(videos=(video(width=3840, height=2160),)),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.VIDEO_RESOLUTION_UNSUPPORTED,),
    ),
    Case(
        "10-bit h264 on an 8-bit client",
        media(videos=(video(bit_depth=10, profile=None),)),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.VIDEO_BIT_DEPTH_UNSUPPORTED,),
    ),
    Case(
        "60 fps on a 30 fps client",
        media(videos=(video(frame_rate=FrameRate(numerator=60, denominator=1)),)),
        LOW_FPS,
        M.TRANSCODE,
        (R.VIDEO_FRAME_RATE_UNSUPPORTED,),
    ),
    Case(
        "hdr10 on an sdr tv",
        media("mp4", (hevc(hdr_format=HdrFormat.HDR10, width=1920, height=1080),)),
        SDR_HEVC_TV,
        M.TRANSCODE,
        (R.VIDEO_DYNAMIC_RANGE_UNSUPPORTED,),
    ),
    Case(
        "dolby vision profile 5 without dolby vision",
        media("mp4", (hevc(hdr_format=HdrFormat.DOLBY_VISION, dolby_vision=DV_5),)),
        APPLE_TV,
        M.TRANSCODE,
        (R.VIDEO_DYNAMIC_RANGE_UNSUPPORTED,),
    ),
    Case(
        "interlaced h264 on a client that cannot show it",
        media("mp4", (video(interlaced=True, field_order="tt"),)),
        DESKTOP,
        M.TRANSCODE,
        (R.VIDEO_INTERLACED_UNSUPPORTED,),
    ),
    Case(
        "mpeg-2 cannot be copied into hls",
        media("mpegts", (video(codec="mpeg2video", codec_tag=None, profile="Main", level=8),)),
        DESKTOP.model_copy(update={"containers": ("mp4",)}),
        M.TRANSCODE,
        (R.CONTAINER_UNSUPPORTED, R.VIDEO_NOT_STREAMABLE),
    ),
    Case(
        "image subtitles must be burned in",
        media(subtitles=(subtitle(codec="dvd_subtitle"),)),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.SUBTITLE_BURN_IN_REQUIRED,),
        request=PlaybackRequest(subtitle_stream_index=3),
    ),
    Case(
        "embedded pgs subtitles cannot be streamed",
        media("matroska", subtitles=(subtitle(codec="hdmv_pgs_subtitle"),)),
        DESKTOP,
        M.TRANSCODE,
        (R.DIRECT_PLAY_DISABLED, R.SUBTITLE_BURN_IN_REQUIRED),
        request=PlaybackRequest(subtitle_stream_index=3, allow_direct_play=False),
    ),
    Case(
        "text subtitles without any subtitle format",
        media(subtitles=(subtitle(),)),
        NO_SUBTITLES,
        M.TRANSCODE,
        (R.SUBTITLE_BURN_IN_REQUIRED,),
        request=PlaybackRequest(subtitle_stream_index=3),
    ),
    Case(
        "bitrate above the user's limit",
        media(bitrate=20_000_000),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.BITRATE_LIMIT,),
        request=PlaybackRequest(max_bitrate=4_000_000),
    ),
    Case(
        "bitrate above the client's limit",
        media(bitrate=20_000_000),
        BASELINE_CAPABILITIES.model_copy(update={"max_bitrate": 8_000_000}),
        M.TRANSCODE,
        (R.BITRATE_LIMIT,),
    ),
    Case(
        "user chose 720p",
        media(),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.RESOLUTION_LIMIT,),
        request=PlaybackRequest(max_height=720),
    ),
    Case(
        "flac file on the baseline",
        audio_only("flac", audio(0, codec="flac", bitrate=None)),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.AUDIO_CODEC_UNSUPPORTED, R.CONTAINER_UNSUPPORTED),
    ),
    Case(
        "audio above the bitrate limit",
        audio_only("m4a", audio(0, bitrate=320_000), bitrate=320_000),
        BASELINE_CAPABILITIES,
        M.TRANSCODE,
        (R.BITRATE_LIMIT,),
        request=PlaybackRequest(max_bitrate=192_000),
    ),
]


@dataclass(frozen=True)
class ErrorCase:
    name: str
    analysis: MediaAnalysis
    client: ClientCapabilities
    reasons: tuple[ReasonCode, ...]
    request: PlaybackRequest = field(default_factory=PlaybackRequest)
    settings: TranscodeSettings = field(default_factory=TranscodeSettings)


ERROR_CASES = [
    ErrorCase(
        "a subtitle file on its own",
        media("srt", videos=(), audios=(), subtitles=(subtitle(0),), bitrate=None),
        BASELINE_CAPABILITIES,
        (R.NOT_PLAYABLE,),
    ),
    ErrorCase(
        "no hls and no direct play",
        media("matroska"),
        BASELINE_CAPABILITIES.model_copy(update={"hls": False}),
        (R.CONTAINER_UNSUPPORTED, R.HLS_UNSUPPORTED),
    ),
    ErrorCase(
        "transcoding disabled",
        media("matroska", (hevc(),)),
        BASELINE_CAPABILITIES,
        (R.VIDEO_CODEC_UNSUPPORTED, R.CONTAINER_UNSUPPORTED, R.TRANSCODING_DISABLED),
        settings=TranscodeSettings(allow_transcoding=False),
    ),
    ErrorCase(
        "audio transcoding disabled",
        media(audios=(audio(codec="dts", channels=6),)),
        BASELINE_CAPABILITIES,
        (R.AUDIO_CODEC_UNSUPPORTED, R.TRANSCODING_DISABLED),
        settings=TranscodeSettings(allow_transcoding=False),
    ),
    ErrorCase(
        "no video encoder for the client",
        media("matroska", (hevc(),)),
        BASELINE_CAPABILITIES,
        (R.VIDEO_CODEC_UNSUPPORTED, R.CONTAINER_UNSUPPORTED, R.NO_VIDEO_ENCODER),
        settings=TranscodeSettings(video_encoders=("hevc",)),
    ),
    ErrorCase(
        "no audio encoder for the client",
        media(audios=(audio(codec="ac3", channels=6),)),
        ClientCapabilities(
            containers=("mp4",),
            video_codecs=(VideoCodecSupport(codec="h264"),),
            audio_codecs=(AudioCodecSupport(codec="opus"),),
        ),
        (R.AUDIO_CODEC_UNSUPPORTED, R.NO_AUDIO_ENCODER),
        settings=TranscodeSettings(audio_encoders=("aac",)),
    ),
]


def _decide(case: Case) -> PlaybackDecision:
    return decide_playback(
        case.analysis, case.client, case.request, case.settings, copy_video=case.copy_video
    )


@pytest.mark.parametrize("case", CASES, ids=[case.name for case in CASES])
def test_decision_table(case: Case) -> None:
    decision = _decide(case)
    assert decision.mode is case.mode
    assert decision.reason_codes == case.reasons
    assert all(reason.message for reason in decision.reasons)
    if case.mode is M.DIRECT_PLAY:
        assert decision.delivery is Delivery.FILE
        assert decision.container == case.analysis.container
    else:
        assert decision.delivery is Delivery.HLS
        assert decision.container == "fmp4"
    if decision.video is not None:
        expected = StreamAction.TRANSCODE if case.mode is M.TRANSCODE else StreamAction.COPY
        assert decision.video.action is expected
    if decision.audio is not None and case.mode is M.DIRECT_STREAM:
        assert decision.audio.action is StreamAction.TRANSCODE
    if case.mode in (M.DIRECT_PLAY, M.REMUX) and decision.audio is not None:
        assert decision.audio.action is StreamAction.COPY


@pytest.mark.parametrize("case", ERROR_CASES, ids=[case.name for case in ERROR_CASES])
def test_impossible_playback(case: ErrorCase) -> None:
    with pytest.raises(PlaybackNotPossibleError) as caught:
        decide_playback(case.analysis, case.client, case.request, case.settings)
    error = caught.value
    assert error.code == "playback_not_possible"
    assert tuple(reason.code for reason in error.reasons) == case.reasons


def test_every_mode_and_reason_is_covered() -> None:
    assert {case.mode for case in CASES} == set(PlaybackMode)
    seen = {code for case in CASES for code in case.reasons}
    seen |= {code for case in ERROR_CASES for code in case.reasons}
    assert seen == set(ReasonCode)


# --------------------------------------------------------------------------
# plans


def _case(name: str) -> Case:
    return next(case for case in CASES if case.name == name)


def test_direct_play_keeps_everything() -> None:
    decision = _decide(_case("h264 aac mp4 on the baseline"))
    assert decision.video is not None
    assert decision.video.codec == "h264"
    assert decision.video.codec_tag == "avc1"
    assert (decision.video.width, decision.video.height) == (1920, 1080)
    assert decision.video.dynamic_range is HdrFormat.SDR
    assert decision.audio is not None
    assert decision.audio.stream_index == 1
    assert decision.subtitle is None
    assert decision.estimated_bitrate == 6_000_000


def test_dolby_vision_base_layer_is_reported() -> None:
    decision = _decide(_case("dolby vision 8.1 on an hdr10 tv plays its base layer"))
    assert decision.video is not None
    assert decision.video.dynamic_range is HdrFormat.HDR10
    with_dv = decide_playback(
        _case("dolby vision 8.1 on an hdr10 tv plays its base layer").analysis, APPLE_TV_DV
    )
    assert with_dv.video is not None
    assert with_dv.video.dynamic_range is HdrFormat.DOLBY_VISION


def test_remux_rewrites_the_sample_entry() -> None:
    decision = _decide(_case("hev1 sample entry on apple"))
    assert decision.video is not None
    assert decision.video.action is StreamAction.COPY
    assert decision.video.codec_tag == "hvc1"


def test_audio_transcode_plan() -> None:
    decision = _decide(_case("ac3 audio on the baseline"))
    assert decision.audio is not None
    assert decision.audio.codec == "aac"
    assert decision.audio.channels == 2
    assert decision.audio.sample_rate == 48000
    assert decision.audio.bitrate == 128_000
    assert decision.video is not None
    assert decision.video.codec_tag == "avc1"


def test_video_transcode_plan_fits_the_client() -> None:
    decision = _decide(_case("4k h264 on a 1080p client"))
    assert decision.video is not None
    assert decision.video.codec == "h264"
    assert (decision.video.width, decision.video.height) == (1920, 1080)
    assert decision.video.bitrate == 6_000_000  # never more than the source
    assert decision.video.frame_rate == FrameRate(numerator=24000, denominator=1001)
    assert not decision.video.tone_map
    assert decision.audio is not None
    assert decision.audio.action is StreamAction.COPY
    assert decision.estimated_bitrate == 6_000_000 + 128_000


def test_tone_mapping_to_sdr() -> None:
    decision = _decide(_case("hdr10 on an sdr tv"))
    assert decision.video is not None
    assert decision.video.codec == "h264"
    assert decision.video.tone_map
    assert decision.video.dynamic_range is HdrFormat.SDR
    assert decision.video.bit_depth == 8


def test_hdr_is_kept_when_the_encoder_and_client_allow_it() -> None:
    analysis = media("mp4", (hevc(hdr_format=HdrFormat.HDR10, width=7680, height=4320),))
    decision = decide_playback(analysis, APPLE_TV, settings=HEVC_ENCODER)
    assert decision.mode is M.TRANSCODE
    assert decision.reason_codes == (R.VIDEO_RESOLUTION_UNSUPPORTED,)
    assert decision.video is not None
    assert decision.video.codec == "hevc"
    assert decision.video.codec_tag == "hvc1"
    assert decision.video.dynamic_range is HdrFormat.HDR10
    assert decision.video.bit_depth == 10
    assert not decision.video.tone_map
    assert (decision.video.width, decision.video.height) == (3840, 2160)


def test_dolby_vision_profile_5_is_tone_mapped() -> None:
    decision = _decide(_case("dolby vision profile 5 without dolby vision"))
    assert decision.video is not None
    assert decision.video.tone_map
    assert decision.video.dynamic_range is HdrFormat.SDR


def test_deinterlacing() -> None:
    decision = _decide(_case("interlaced h264 on a client that cannot show it"))
    assert decision.video is not None
    assert decision.video.deinterlace


def test_frame_rate_is_capped() -> None:
    decision = _decide(_case("60 fps on a 30 fps client"))
    assert decision.video is not None
    assert decision.video.frame_rate == FrameRate(numerator=30, denominator=1)


def test_bitrate_limit_lowers_resolution_and_bitrate() -> None:
    decision = _decide(_case("bitrate above the user's limit"))
    assert decision.video is not None
    assert decision.audio is not None
    assert decision.audio.action is StreamAction.COPY
    assert decision.video.height == 720
    assert decision.video.width == 1280
    assert decision.video.bitrate == 3_000_000  # the 720p rung; the budget allows 3.872 Mbit/s
    assert decision.estimated_bitrate is not None
    assert decision.estimated_bitrate <= 4_000_000


@pytest.mark.parametrize(
    ("limit", "height"),
    [(25_000_000, 1080), (8_000_000, 1080), (3_000_000, 720), (1_500_000, 480), (300_000, 240)],
)
def test_bitrate_ladder(limit: int, height: int) -> None:
    decision = decide_playback(
        media(bitrate=30_000_000), BASELINE_CAPABILITIES, PlaybackRequest(max_bitrate=limit)
    )
    assert decision.video is not None
    assert decision.video.height == height
    assert decision.video.bitrate is not None
    assert decision.video.bitrate <= max(limit - 128_000, 200_000)


def test_resolution_limit_keeps_aspect_ratio() -> None:
    decision = _decide(_case("user chose 720p"))
    assert decision.video is not None
    assert (decision.video.width, decision.video.height) == (1280, 720)
    scope = media(videos=(video(width=1920, height=800),))
    wide = decide_playback(scope, BASELINE_CAPABILITIES, PlaybackRequest(max_height=720))
    assert wide.mode is M.TRANSCODE, "a 1920x800 scope film is 1080p quality"
    assert wide.video is not None
    assert (wide.video.width, wide.video.height) == (1280, 534)
    same = decide_playback(scope, BASELINE_CAPABILITIES, PlaybackRequest(max_height=1080))
    assert same.mode is M.DIRECT_PLAY
    narrow = decide_playback(
        media(videos=(video(width=1440, height=1080),)),
        BASELINE_CAPABILITIES,
        PlaybackRequest(max_height=480),
    )
    assert narrow.video is not None
    assert (narrow.video.width, narrow.video.height) == (640, 480)


def test_subtitle_plans() -> None:
    external = _decide(_case("text subtitles are sent separately during direct play"))
    assert external.subtitle is not None
    assert external.subtitle.delivery is SubtitleDelivery.EXTERNAL
    assert external.subtitle.format == "webvtt"

    embedded = _decide(_case("embedded pgs subtitles on a desktop player"))
    assert embedded.subtitle is not None
    assert embedded.subtitle.delivery is SubtitleDelivery.EMBEDDED
    assert embedded.subtitle.format == "hdmv_pgs_subtitle"

    burned = _decide(_case("image subtitles must be burned in"))
    assert burned.subtitle is not None
    assert burned.subtitle.delivery is SubtitleDelivery.BURN_IN

    ass = decide_playback(
        media("matroska", subtitles=(subtitle(codec="ass"),)),
        DESKTOP,
        PlaybackRequest(subtitle_stream_index=3, allow_direct_play=False),
    )
    assert ass.mode is M.REMUX
    assert ass.subtitle is not None
    assert ass.subtitle.delivery is SubtitleDelivery.EXTERNAL
    assert ass.subtitle.format == "ass"


def test_audio_only_transcode_plan() -> None:
    decision = _decide(_case("flac file on the baseline"))
    assert decision.video is None
    assert decision.audio is not None
    assert decision.audio.codec == "aac"
    assert decision.estimated_bitrate == 128_000


@pytest.mark.parametrize(
    ("codec", "channels", "bitrate"),
    [
        ("aac", 2, 128_000),
        ("aac", 6, 384_000),
        ("opus", 8, 512_000),
        ("ac3", 6, 640_000),
        ("eac3", 2, 192_000),
        ("mp3", 2, 192_000),
        ("mp3", 1, 128_000),
        ("flac", 2, None),
    ],
)
def test_audio_bitrates(codec: str, channels: int, bitrate: int | None) -> None:
    from framehall.media.decision import audio_bitrate

    assert audio_bitrate(codec, channels) == bitrate


def test_audio_encoder_limits() -> None:
    client = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec="h264"),),
        audio_codecs=(AudioCodecSupport(codec="opus", max_channels=8),),
    )
    decision = decide_playback(
        media(audios=(audio(codec="truehd", channels=8, sample_rate=96000),)), client
    )
    assert decision.audio is not None
    assert decision.audio.codec == "opus"
    assert decision.audio.channels == 8
    assert decision.audio.sample_rate == 48000


# --------------------------------------------------------------------------
# stream selection


def _languages_media() -> MediaAnalysis:
    return media(
        audios=(
            audio(1, language="eng"),
            audio(2, default=False, language="deu", disposition=Disposition(commentary=True)),
            audio(3, default=False, language="deu"),
        ),
        subtitles=(subtitle(4),),
    )


def test_preferred_language_skips_commentary() -> None:
    request = PlaybackRequest(audio_languages=("ger", "en"))
    assert request.audio_languages == ("deu", "eng")
    decision = decide_playback(_languages_media(), APPLE_TV, request)
    assert decision.audio is not None
    assert decision.audio.stream_index == 3


def test_unknown_language_falls_back_to_default() -> None:
    decision = decide_playback(
        _languages_media(), APPLE_TV, PlaybackRequest(audio_languages=("jpn",))
    )
    assert decision.audio is not None
    assert decision.audio.stream_index == 1


def test_explicit_stream_wins_over_language() -> None:
    request = PlaybackRequest(audio_stream_index=2, audio_languages=("eng",))
    decision = decide_playback(_languages_media(), APPLE_TV, request)
    assert decision.audio is not None
    assert decision.audio.stream_index == 2


@pytest.mark.parametrize(
    "request_",
    [PlaybackRequest(audio_stream_index=9), PlaybackRequest(subtitle_stream_index=1)],
)
def test_missing_streams(request_: PlaybackRequest) -> None:
    with pytest.raises(PlaybackStreamNotFoundError) as caught:
        decide_playback(_languages_media(), APPLE_TV, request_)
    assert caught.value.code == "playback_stream_not_found"


def test_video_without_audio() -> None:
    decision = decide_playback(media(audios=()), BASELINE_CAPABILITIES)
    assert decision.mode is M.DIRECT_PLAY
    assert decision.audio is None


def test_container_aliases() -> None:
    client = ClientCapabilities(containers=("MKV", " ts "), video_codecs=(), audio_codecs=())
    assert client.containers == ("matroska", "mpegts")


def test_decision_serialises() -> None:
    decision = _decide(_case("hdr10 on an sdr tv"))
    restored = PlaybackDecision.model_validate_json(decision.model_dump_json())
    assert restored == decision
    assert (
        decision.model_dump(mode="json")["reasons"][0]["code"] == "video_dynamic_range_unsupported"
    )


def test_baseline_is_conservative() -> None:
    support = BASELINE_CAPABILITIES.video_support("h264")
    assert support is not None
    assert support.max_height == 1080
    assert support.dynamic_ranges == (HdrFormat.SDR,)
    assert BASELINE_CAPABILITIES.hls
    assert not BASELINE_CAPABILITIES.audio_track_selection


def test_eac3_encodes_are_limited_to_5_1() -> None:
    """FFmpeg's E-AC-3 encoder writes at most six channels."""
    client = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec="h264"),),
        audio_codecs=(AudioCodecSupport(codec="eac3", max_channels=8),),
    )
    source = media(audios=(audio(codec="truehd", channels=8, sample_rate=48000),))
    decision = decide_playback(source, client, settings=TranscodeSettings(audio_encoders=("eac3",)))
    assert decision.audio is not None
    assert (decision.audio.codec, decision.audio.channels) == ("eac3", 6)


@pytest.mark.parametrize(("width", "height"), [(1920, 817), (1279, 719), (3, 3)])
def test_transcoded_sizes_are_even(width: int, height: int) -> None:
    source = media(videos=(video(codec="mpeg2video", width=width, height=height),))
    decision = decide_playback(source, BASELINE_CAPABILITIES)
    assert decision.video is not None
    assert decision.video.action is StreamAction.TRANSCODE
    assert decision.video.width is not None
    assert decision.video.height is not None
    assert decision.video.width % 2 == 0
    assert decision.video.height % 2 == 0
    assert width - 1 <= decision.video.width <= width
    assert height - 1 <= decision.video.height <= height


# --------------------------------------------------------------------------
# audio renditions (HLS)


def _multi_audio() -> MediaAnalysis:
    return media(
        "mkv",
        audios=(
            audio(1, codec="eac3", channels=6, bitrate=640_000, language="eng"),
            audio(2, default=False, codec="aac", channels=2, bitrate=128_000, language="ger"),
            audio(3, default=False, codec="dts", channels=6, bitrate=1_536_000, language="fra"),
            audio(4, default=False, codec="truehd", channels=8, bitrate=None, language="eng"),
        ),
    )


def test_every_other_audio_stream_is_a_rendition() -> None:
    decision = decide_playback(_multi_audio(), APPLE_TV)
    assert decision.delivery is Delivery.HLS  # Matroska: remuxed
    assert decision.audio is not None
    assert (decision.audio.stream_index, decision.audio.action) == (1, StreamAction.COPY)
    plans = [(plan.stream_index, plan.action, plan.codec) for plan in decision.audio_renditions]
    # Copied where the client plays the codec and HLS carries it, else encoded.
    assert plans == [
        (2, StreamAction.COPY, "aac"),
        (3, StreamAction.TRANSCODE, "aac"),
        (4, StreamAction.TRANSCODE, "aac"),
    ]
    # The renditions' own reasons stay out of the decision's.
    assert all(reason.stream_index in (None, 0, 1) for reason in decision.reasons)

    chosen = decide_playback(_multi_audio(), APPLE_TV, PlaybackRequest(audio_stream_index=3))
    assert chosen.audio is not None
    assert chosen.audio.stream_index == 3
    assert [plan.stream_index for plan in chosen.audio_renditions] == [1, 2, 4]


def test_audio_renditions_only_for_hls_video() -> None:
    # Direct Play keeps the file's own tracks.
    assert decide_playback(media(audios=(audio(1), audio(2, default=False))), APPLE_TV).mode is (
        M.DIRECT_PLAY
    )
    played = decide_playback(media(audios=(audio(1), audio(2, default=False))), APPLE_TV)
    assert played.audio_renditions == ()
    # Turned off by the player.
    off = decide_playback(_multi_audio(), APPLE_TV, PlaybackRequest(audio_renditions=False))
    assert off.delivery is Delivery.HLS
    assert off.audio_renditions == ()
    # A file with one audio stream, and an audio-only file.
    assert decide_playback(media("mkv"), APPLE_TV).audio_renditions == ()
    music = media("mkv", videos=(), audios=(audio(1, codec="flac"), audio(2, codec="flac")))
    assert decide_playback(music, APPLE_TV).audio_renditions == ()


def test_audio_renditions_are_limited_and_counted_in_the_bandwidth() -> None:
    many = media(
        "mkv",
        audios=tuple(audio(index, default=index == 1, language="eng") for index in range(1, 13)),
    )
    decision = decide_playback(many, APPLE_TV)
    assert len(decision.audio_renditions) == 7  # 8 audio streams in all
    assert [plan.stream_index for plan in decision.audio_renditions] == list(range(2, 9))

    # A transcode counts the video and the largest audio rendition.
    small = PlaybackRequest(max_height=720)
    decision = decide_playback(_multi_audio(), APPLE_TV, small)
    assert decision.mode is M.TRANSCODE
    assert decision.video is not None
    assert decision.video.bitrate is not None
    rates = [plan.bitrate or 0 for plan in (decision.audio, *decision.audio_renditions) if plan]
    assert decision.estimated_bitrate == decision.video.bitrate + max(rates)
    assert max(rates) == 640_000  # the copied E-AC-3


def test_streams_the_server_cannot_deliver_are_left_out() -> None:
    no_encoder = TranscodeSettings(audio_encoders=())
    decision = decide_playback(_multi_audio(), APPLE_TV, settings=no_encoder)
    # E-AC-3 and AAC are copied; DTS and TrueHD would need an encoder.
    assert [plan.stream_index for plan in decision.audio_renditions] == [2]
