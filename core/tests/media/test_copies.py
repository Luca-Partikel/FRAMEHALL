"""Download copies: plans per quality and client, keys and sizes (no FFmpeg)."""

from __future__ import annotations

import uuid

import pytest

from framehall.media import (
    AudioCodecSupport,
    ClientCapabilities,
    Disposition,
    FrameRate,
    HdrFormat,
    StreamAction,
    VideoCodecSupport,
)
from framehall.media.copies import (
    CopyNotPossibleError,
    CopyQuality,
    copy_key,
    estimated_copy_bytes,
    plan_copy,
)
from tests.media.test_decision import DV_5, DV_8_1, audio, hevc, media, subtitle, video

Q = CopyQuality
VERSION = uuid.UUID("01234567-89ab-cdef-0123-456789abcdef")


@pytest.mark.parametrize(
    ("quality", "size", "codec", "tag", "bitrate"),
    [
        (Q.HIGH, (1920, 1080), "hevc", "hvc1", 3_600_000),
        (Q.MEDIUM, (1280, 720), "hevc", "hvc1", 1_800_000),
        (Q.LOW, (854, 480), "hevc", "hvc1", 840_000),
        (Q.COMPATIBLE, (1920, 1080), "h264", "avc1", 6_000_000),
    ],
)
def test_qualities_of_a_4k_film(
    quality: CopyQuality, size: tuple[int, int], codec: str, tag: str, bitrate: int
) -> None:
    analysis = media(videos=(video(width=3840, height=2160, level=51),), bitrate=40_000_000)
    plan = plan_copy(analysis, quality)
    assert plan.quality is quality
    assert plan.video.action is StreamAction.TRANSCODE
    assert (plan.video.codec, plan.video.codec_tag) == (codec, tag)
    assert (plan.video.width, plan.video.height) == size
    assert plan.video.bitrate == bitrate
    assert (plan.video.bit_depth, plan.video.dynamic_range) == (8, HdrFormat.SDR)
    assert not plan.video.tone_map


def test_scope_films_keep_their_shape() -> None:
    analysis = media(videos=(video(width=3840, height=1600, level=51),), bitrate=40_000_000)
    plan = plan_copy(analysis, Q.MEDIUM)
    assert (plan.video.width, plan.video.height) == (1280, 534)


def test_compatible_copies_have_at_most_30_frames_a_second() -> None:
    fifty = FrameRate(numerator=50, denominator=1)
    analysis = media(videos=(video(width=3840, height=2160, level=51, frame_rate=fifty),))
    assert plan_copy(analysis, Q.COMPATIBLE).video.frame_rate == FrameRate(
        numerator=30, denominator=1
    )
    assert plan_copy(analysis, Q.HIGH).video.frame_rate == fifty


@pytest.mark.parametrize(
    ("source", "quality", "kept"),
    [
        (hevc(hdr_format=HdrFormat.HDR10), Q.HIGH, HdrFormat.HDR10),
        (hevc(hdr_format=HdrFormat.HLG), Q.LOW, HdrFormat.HLG),
        (hevc(hdr_format=HdrFormat.HDR10_PLUS), Q.MEDIUM, HdrFormat.HDR10),
        (hevc(hdr_format=HdrFormat.DOLBY_VISION, dolby_vision=DV_8_1), Q.HIGH, HdrFormat.HDR10),
        # No HDR10 or HLG base layer: tone mapped.
        (hevc(hdr_format=HdrFormat.DOLBY_VISION, dolby_vision=DV_5), Q.HIGH, None),
        # H.264 copies are SDR.
        (hevc(hdr_format=HdrFormat.HDR10), Q.COMPATIBLE, None),
    ],
)
def test_hdr_is_kept_in_hevc_main_10_or_tone_mapped(
    source: object, quality: CopyQuality, kept: HdrFormat | None
) -> None:
    assert not isinstance(source, str)
    analysis = media(videos=(source,), bitrate=40_000_000)  # type: ignore[arg-type]
    plan = plan_copy(analysis, quality)
    assert plan.video.action is StreamAction.TRANSCODE
    if kept is None:
        assert (plan.video.bit_depth, plan.video.dynamic_range) == (8, HdrFormat.SDR)
        assert plan.video.tone_map
    else:
        assert (plan.video.bit_depth, plan.video.dynamic_range) == (10, kept)
        assert not plan.video.tone_map


def test_hdr_is_tone_mapped_for_a_client_without_it() -> None:
    client = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec="hevc", max_bit_depth=10),),
        audio_codecs=(AudioCodecSupport(codec="aac", max_channels=2),),
    )
    analysis = media(videos=(hevc(hdr_format=HdrFormat.HDR10),), bitrate=40_000_000)
    plan = plan_copy(analysis, Q.HIGH, client)
    assert (plan.video.codec, plan.video.dynamic_range, plan.video.tone_map) == (
        "hevc",
        HdrFormat.SDR,
        True,
    )


def test_video_that_fits_the_quality_is_copied() -> None:
    h264 = video(pixel_format="yuv420p", bitrate=5_000_000)
    plan = plan_copy(media(videos=(h264,)), Q.COMPATIBLE)
    assert plan.video.action is StreamAction.COPY
    assert (plan.video.codec, plan.video.codec_tag) == ("h264", "avc1")
    assert plan.video.bitrate == 5_000_000

    small_hevc = hevc(
        width=1280,
        height=720,
        bit_depth=8,
        profile="Main",
        level=93,
        pixel_format="yuv420p",
        bitrate=1_500_000,
    )
    assert plan_copy(media(videos=(small_hevc,)), Q.MEDIUM).video.action is StreamAction.COPY
    hdr = hevc(
        width=1920,
        height=1080,
        level=120,
        pixel_format="yuv420p10le",
        hdr_format=HdrFormat.HDR10,
        bitrate=4_000_000,
    )
    copied = plan_copy(media(videos=(hdr,)), Q.HIGH).video
    assert (copied.action, copied.dynamic_range) == (StreamAction.COPY, HdrFormat.HDR10)


@pytest.mark.parametrize(
    ("changes", "quality"),
    [
        ({"bitrate": 9_100_000}, Q.COMPATIBLE),  # more than 1.5 times the target
        ({"interlaced": True}, Q.COMPATIBLE),
        ({"pixel_format": "yuv422p"}, Q.COMPATIBLE),
        ({"bit_depth": 10, "profile": "High 10", "pixel_format": "yuv420p10le"}, Q.COMPATIBLE),
        ({"rotation": 90}, Q.COMPATIBLE),
        ({"frame_rate": FrameRate(numerator=60, denominator=1), "level": 42}, Q.COMPATIBLE),
        ({}, Q.MEDIUM),  # 1080p for a 720p copy, and H.264 for HEVC
        ({"width": 1920, "height": 800}, Q.MEDIUM),  # scope 1080p
        ({"pixel_format": None}, Q.COMPATIBLE),
    ],
)
def test_video_that_does_not_fit_is_encoded(changes: dict[str, object], quality: Q) -> None:
    source = video(pixel_format="yuv420p", bitrate=5_000_000).model_copy(update=changes)
    assert plan_copy(media(videos=(source,)), quality).video.action is StreamAction.TRANSCODE


def test_dolby_vision_video_is_not_copied() -> None:
    source = hevc(
        width=1920,
        height=1080,
        level=120,
        pixel_format="yuv420p10le",
        hdr_format=HdrFormat.DOLBY_VISION,
        dolby_vision=DV_8_1,
        bitrate=4_000_000,
    )
    assert plan_copy(media(videos=(source,)), Q.HIGH).video.action is StreamAction.TRANSCODE


def test_every_audio_track_becomes_aac_in_stereo_or_5_1() -> None:
    analysis = media(
        audios=(
            audio(1, codec="ac3", channels=6, language="deu", default=False),
            audio(2, codec="aac", profile="LC", channels=2, language="eng", default=True),
            audio(3, codec="opus", channels=1, sample_rate=48000, language=None, default=False),
            audio(4, codec="truehd", channels=8, sample_rate=96000, default=False),
            audio(5, codec="aac", profile="HE-AAC", channels=2, default=False),
        )
    )
    plan = plan_copy(analysis, Q.HIGH)
    described = [
        (
            entry.plan.stream_index,
            entry.plan.action,
            entry.plan.channels,
            entry.plan.sample_rate,
            entry.plan.bitrate,
            entry.language,
            entry.default,
        )
        for entry in plan.audio
    ]
    assert described == [
        (1, StreamAction.TRANSCODE, 6, 48000, 384_000, "deu", False),
        (2, StreamAction.COPY, 2, 48000, 128_000, "eng", True),
        (3, StreamAction.TRANSCODE, 2, 48000, 128_000, None, False),
        (4, StreamAction.TRANSCODE, 6, 48000, 384_000, "eng", False),
        (5, StreamAction.TRANSCODE, 2, 48000, 128_000, "eng", False),
    ]
    assert {entry.plan.codec for entry in plan.audio} == {"aac"}


def test_a_stereo_client_gets_stereo_audio() -> None:
    client = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec="h264"),),
        audio_codecs=(AudioCodecSupport(codec="aac", max_channels=2),),
    )
    plan = plan_copy(media(audios=(audio(codec="eac3", channels=6),)), Q.HIGH, client)
    assert plan.video.codec == "h264"  # no HEVC on this client
    assert [entry.plan.channels for entry in plan.audio] == [2]


def test_text_subtitles_are_kept_and_picture_subtitles_left_out() -> None:
    analysis = media(
        subtitles=(
            subtitle(3, "subrip", language="eng"),
            subtitle(4, "hdmv_pgs_subtitle", language="deu"),
            subtitle(5, "ass", language="deu", disposition=Disposition(forced=True)),
            subtitle(6, "dvd_subtitle"),
        )
    )
    plan = plan_copy(analysis, Q.LOW)
    assert [(s.stream_index, s.language, s.forced) for s in plan.subtitles] == [
        (3, "eng", False),
        (5, "deu", True),
    ]
    assert plan.omitted_subtitles == (4, 6)


def test_copies_that_cannot_be_made() -> None:
    with pytest.raises(CopyNotPossibleError, match="needs a video stream"):
        plan_copy(media(videos=()), Q.HIGH)
    # Security DC-2: a copy cut short could not be told from a whole one.
    for duration in (None, 0.0):
        unknown = media().model_copy(update={"duration_seconds": duration})
        with pytest.raises(CopyNotPossibleError, match="known duration"):
            plan_copy(unknown, Q.HIGH)
    vp9_only = ClientCapabilities(
        containers=("mp4",), video_codecs=(VideoCodecSupport(codec="vp9"),)
    )
    with pytest.raises(CopyNotPossibleError, match="plays no video codec"):
        plan_copy(media(), Q.HIGH, vp9_only)
    hevc_only = ClientCapabilities(
        containers=("mp4",), video_codecs=(VideoCodecSupport(codec="hevc"),)
    )
    with pytest.raises(CopyNotPossibleError):
        plan_copy(media(), Q.COMPATIBLE, hevc_only)  # compatible is H.264


def test_keys_name_the_plan_and_the_state_of_the_file() -> None:
    analysis = media()
    high = plan_copy(analysis, Q.HIGH)
    key = copy_key(VERSION, "100:200", high)
    assert len(key) == 32
    assert int(key, 16) >= 0
    assert copy_key(VERSION, "100:200", plan_copy(analysis, Q.HIGH)) == key
    assert copy_key(VERSION, "100:201", high) != key
    assert copy_key(uuid.uuid4(), "100:200", high) != key
    assert copy_key(VERSION, "100:200", plan_copy(analysis, Q.MEDIUM)) != key
    stereo = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec="hevc"),),
        audio_codecs=(AudioCodecSupport(codec="aac", max_channels=2),),
    )
    surround = media(audios=(audio(codec="ac3", channels=6),))
    assert copy_key(VERSION, "1:1", plan_copy(surround, Q.HIGH)) != copy_key(
        VERSION, "1:1", plan_copy(surround, Q.HIGH, stereo)
    )


def test_estimated_size() -> None:
    analysis = media()  # 90 minutes
    plan = plan_copy(analysis, Q.HIGH)
    assert estimated_copy_bytes(analysis, plan) == (3_600_000 + 128_000) * 5400 // 8
    unknown = analysis.model_copy(update={"duration_seconds": None})
    assert estimated_copy_bytes(unknown, plan) is None
