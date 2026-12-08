"""Work package M3 on real files: analysis of generated media feeds the decision."""

from __future__ import annotations

from pathlib import Path

import pytest

from framehall.media import (
    BASELINE_CAPABILITIES,
    AudioCodecSupport,
    ClientCapabilities,
    HdrFormat,
    MediaTools,
    PlaybackMode,
    PlaybackRequest,
    ReasonCode,
    StreamAction,
    SubtitleDelivery,
    VideoCodecSupport,
    analyze_file,
    decide_playback,
)

BROWSER = ClientCapabilities(
    containers=("mp4", "m4v", "m4a", "webm", "mp3"),
    video_codecs=(
        VideoCodecSupport(codec="h264"),
        VideoCodecSupport(codec="vp9", max_bit_depth=10),
    ),
    audio_codecs=(
        AudioCodecSupport(codec="aac", max_channels=6),
        AudioCodecSupport(codec="opus", max_channels=8),
        AudioCodecSupport(codec="mp3"),
        AudioCodecSupport(codec="flac", max_channels=8),
    ),
)
SDR_HEVC_TV = ClientCapabilities(
    containers=("mp4", "matroska"),
    video_codecs=(
        VideoCodecSupport(codec="hevc", max_bit_depth=10),
        VideoCodecSupport(codec="h264"),
    ),
    audio_codecs=(AudioCodecSupport(codec="eac3", max_channels=6), AudioCodecSupport(codec="aac")),
)


@pytest.mark.parametrize(
    ("fixture", "client", "request_", "mode", "reasons"),
    [
        ("h264_aac_mp4", BASELINE_CAPABILITIES, PlaybackRequest(), PlaybackMode.DIRECT_PLAY, ()),
        (
            "h264_mov_text_m4v",
            BASELINE_CAPABILITIES,
            PlaybackRequest(),
            PlaybackMode.DIRECT_PLAY,
            (),
        ),
        ("vp9_opus_webm", BROWSER, PlaybackRequest(), PlaybackMode.DIRECT_PLAY, ()),
        ("aac_m4a", BASELINE_CAPABILITIES, PlaybackRequest(), PlaybackMode.DIRECT_PLAY, ()),
        ("mp3_cover", BASELINE_CAPABILITIES, PlaybackRequest(), PlaybackMode.DIRECT_PLAY, ()),
        (
            "h264_aac_mp4",
            BASELINE_CAPABILITIES,
            PlaybackRequest(allow_direct_play=False),
            PlaybackMode.REMUX,
            (ReasonCode.DIRECT_PLAY_DISABLED,),
        ),
        (
            "flac",
            BROWSER,
            PlaybackRequest(),
            PlaybackMode.REMUX,
            (ReasonCode.CONTAINER_UNSUPPORTED,),
        ),
        (
            "hevc_multi_mkv",
            BASELINE_CAPABILITIES,
            PlaybackRequest(),
            PlaybackMode.TRANSCODE,
            (
                ReasonCode.VIDEO_CODEC_UNSUPPORTED,
                ReasonCode.AUDIO_CODEC_UNSUPPORTED,
                ReasonCode.CONTAINER_UNSUPPORTED,
            ),
        ),
        (
            "hdr10_hevc_mkv",
            SDR_HEVC_TV,
            PlaybackRequest(),
            PlaybackMode.TRANSCODE,
            (ReasonCode.VIDEO_DYNAMIC_RANGE_UNSUPPORTED,),
        ),
        (
            "mpeg2_interlaced_ts",
            BASELINE_CAPABILITIES,
            PlaybackRequest(),
            PlaybackMode.TRANSCODE,
            (
                ReasonCode.VIDEO_CODEC_UNSUPPORTED,
                ReasonCode.AUDIO_CODEC_UNSUPPORTED,
                ReasonCode.CONTAINER_UNSUPPORTED,
            ),
        ),
        (
            "prores_pcm_mov",
            BASELINE_CAPABILITIES,
            PlaybackRequest(),
            PlaybackMode.TRANSCODE,
            (
                ReasonCode.VIDEO_CODEC_UNSUPPORTED,
                ReasonCode.AUDIO_CODEC_UNSUPPORTED,
                ReasonCode.CONTAINER_UNSUPPORTED,
            ),
        ),
    ],
)
async def test_decisions_for_generated_media(
    fixture: str,
    client: ClientCapabilities,
    request_: PlaybackRequest,
    mode: PlaybackMode,
    reasons: tuple[ReasonCode, ...],
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
) -> None:
    analysis = await analyze_file(
        test_media[fixture], allowed_roots=[media_root], tools=media_tools
    )
    decision = decide_playback(analysis, client, request_)
    assert decision.mode is mode
    assert decision.reason_codes == reasons


async def test_multi_track_file_plans(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    analysis = await analyze_file(
        test_media["hevc_multi_mkv"], allowed_roots=[media_root], tools=media_tools
    )
    request = PlaybackRequest(audio_languages=("de",), subtitle_stream_index=4)
    decision = decide_playback(analysis, BASELINE_CAPABILITIES, request)
    assert decision.video is not None
    assert decision.video.codec == "h264"
    assert (decision.video.width, decision.video.height) == (320, 180)
    assert decision.audio is not None
    assert decision.audio.stream_index == 2
    assert decision.audio.action is StreamAction.COPY
    assert decision.subtitle is not None
    assert decision.subtitle.stream_index == 4
    assert decision.subtitle.delivery is SubtitleDelivery.EXTERNAL
    assert decision.subtitle.format == "webvtt"


async def test_hdr10_fixture_is_tone_mapped(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    analysis = await analyze_file(
        test_media["hdr10_hevc_mkv"], allowed_roots=[media_root], tools=media_tools
    )
    decision = decide_playback(analysis, SDR_HEVC_TV)
    assert decision.video is not None
    assert decision.video.tone_map
    assert decision.video.dynamic_range is HdrFormat.SDR
    assert decision.audio is not None
    assert decision.audio.action is StreamAction.COPY


async def test_interlaced_fixture_is_deinterlaced(
    test_media: dict[str, Path], media_root: Path, media_tools: MediaTools
) -> None:
    analysis = await analyze_file(
        test_media["mpeg2_interlaced_ts"], allowed_roots=[media_root], tools=media_tools
    )
    decision = decide_playback(analysis, BASELINE_CAPABILITIES)
    assert decision.video is not None
    assert decision.video.deinterlace
    assert decision.audio is not None
    assert decision.audio.codec == "aac"
