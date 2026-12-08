"""Parser tests on FFprobe output the generator cannot produce.

Dolby Vision, HDR10+, rotated phone videos, Matroska statistics tags and
damaged metadata are written here as FFprobe JSON in the shape FFprobe 6.x and
7.x print it.
"""

from __future__ import annotations

from typing import Any

import pytest

from framehall.media import (
    DolbyVision,
    HdrFormat,
    MediaAnalysis,
    MediaKind,
    UnsupportedMediaError,
    container_name,
    parse_probe_output,
)
from framehall.media.analysis import MAX_TAGS, MAX_WARNINGS, pixel_format_bit_depth


def _probe(*streams: dict[str, Any], **format_fields: Any) -> dict[str, Any]:
    fmt: dict[str, Any] = {"format_name": "matroska,webm", "duration": "60.0"}
    fmt.update(format_fields)
    return {"streams": [{"index": i, **s} for i, s in enumerate(streams)], "format": fmt}


def _video(**fields: Any) -> dict[str, Any]:
    return {"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160, **fields}


def _parse(data: dict[str, Any], **kwargs: Any) -> MediaAnalysis:
    return parse_probe_output(data, size_bytes=1_000_000, file_name="movie.mkv", **kwargs)


DOVI_8_1 = {
    "side_data_type": "DOVI configuration record",
    "dv_version_major": 1,
    "dv_version_minor": 0,
    "dv_profile": 8,
    "dv_level": 6,
    "rpu_present_flag": 1,
    "el_present_flag": 0,
    "bl_present_flag": 1,
    "dv_bl_signal_compatibility_id": 1,
}


def test_dolby_vision_profile_8_1() -> None:
    analysis = _parse(_probe(_video(color_transfer="smpte2084", side_data_list=[DOVI_8_1])))
    video = analysis.primary_video
    assert video is not None
    assert video.hdr_format is HdrFormat.DOLBY_VISION
    assert video.dolby_vision == DolbyVision(
        profile=8,
        level=6,
        rpu_present=True,
        enhancement_layer_present=False,
        base_layer_present=True,
        base_layer_compatibility_id=1,
    )
    assert video.dolby_vision.compatible_format is HdrFormat.HDR10


@pytest.mark.parametrize(
    ("profile", "compatibility", "expected"),
    [
        (5, 0, None),
        (7, 6, HdrFormat.HDR10),
        (8, 2, HdrFormat.SDR),
        (8, 4, HdrFormat.HLG),
    ],
)
def test_dolby_vision_compatible_base_layer(
    profile: int, compatibility: int, expected: HdrFormat | None
) -> None:
    record = {**DOVI_8_1, "dv_profile": profile, "dv_bl_signal_compatibility_id": compatibility}
    video = _parse(_probe(_video(side_data_list=[record]))).primary_video
    assert video is not None
    assert video.dolby_vision is not None
    assert video.dolby_vision.compatible_format is expected
    assert video.hdr_format is HdrFormat.DOLBY_VISION


def test_hdr10_plus_needs_pq_transfer() -> None:
    hdr10_plus = [{"side_data_type": "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"}]
    pq = _parse(_probe(_video(color_transfer="smpte2084")), frame_side_data={0: hdr10_plus})
    sdr = _parse(_probe(_video(color_transfer="bt709")), frame_side_data={0: hdr10_plus})
    assert pq.primary_video is not None
    assert pq.primary_video.hdr_format is HdrFormat.HDR10_PLUS
    assert sdr.primary_video is not None
    assert sdr.primary_video.hdr_format is HdrFormat.SDR


def test_stream_level_mastering_metadata() -> None:
    side_data = [
        {
            "side_data_type": "Mastering display metadata",
            "red_x": "35400/50000",
            "red_y": "14600/50000",
            "max_luminance": "40000000/10000",
            "min_luminance": "50/10000",
        },
        {"side_data_type": "Content light level metadata", "max_content": 4000, "max_average": 0},
    ]
    video = _parse(
        _probe(_video(color_transfer="smpte2084", side_data_list=side_data))
    ).primary_video
    assert video is not None
    assert video.mastering_display is not None
    assert video.mastering_display.red_x == pytest.approx(0.708)
    assert video.mastering_display.max_luminance == pytest.approx(4000)
    assert video.mastering_display.green_x is None
    assert video.content_light_level is not None
    assert video.content_light_level.max_content == 4000


@pytest.mark.parametrize(
    ("stream", "rotation"),
    [
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]}, 90),
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": 90}]}, 270),
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": 180}]}, 180),
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": -0.0}]}, 0),
        ({"tags": {"rotate": "270"}}, 270),
        ({"tags": {"rotate": "nonsense"}}, 0),
        ({}, 0),
    ],
)
def test_rotation_is_clockwise(stream: dict[str, Any], rotation: int) -> None:
    video = _parse(_probe(_video(**stream))).primary_video
    assert video is not None
    assert video.rotation == rotation


def test_matroska_statistics_tags() -> None:
    analysis = _parse(
        _probe(
            _video(tags={"BPS-eng": "8000000", "DURATION-eng": "01:30:00.500000000"}),
            {
                "codec_type": "audio",
                "codec_name": "truehd",
                "channels": 8,
                "tags": {"BPS": "3500000", "DURATION": "00:00:59.000000000", "LANGUAGE": "ger"},
            },
        )
    )
    video = analysis.video_streams[0]
    audio = analysis.audio_streams[0]
    assert video.bitrate == 8_000_000
    assert video.duration_seconds == pytest.approx(5400.5)
    assert audio.bitrate == 3_500_000
    assert audio.duration_seconds == pytest.approx(59.0)
    assert audio.language == "deu"


def test_frame_rate_fallback_and_reduction() -> None:
    analysis = _parse(
        _probe(
            _video(avg_frame_rate="0/0", r_frame_rate="48000/2002"),
            _video(avg_frame_rate="N/A", r_frame_rate="0/0"),
        )
    )
    first, second = analysis.video_streams
    assert first.frame_rate is not None
    assert str(first.frame_rate) == "24000/1001"
    assert first.frame_rate.value == pytest.approx(23.976, abs=0.001)
    assert second.frame_rate is None


@pytest.mark.parametrize(
    ("field_order", "interlaced"),
    [("tt", True), ("bb", True), ("tb", True), ("bt", True), ("progressive", False), (None, None)],
)
def test_interlacing(field_order: str | None, interlaced: bool | None) -> None:
    stream = _video() if field_order is None else _video(field_order=field_order)
    video = _parse(_probe(stream)).primary_video
    assert video is not None
    assert video.interlaced is interlaced


def test_unknown_values_become_none() -> None:
    analysis = parse_probe_output(
        {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "width": "N/A",
                    "height": 0,
                    "bit_rate": "N/A",
                    "level": -99,
                    "pix_fmt": "unknown",
                    "color_transfer": "unspecified",
                    "codec_tag_string": "[0][0][0][0]",
                    "sample_aspect_ratio": "0:1",
                    "duration": "-1",
                    "nb_frames": "many",
                    "disposition": {"default": "yes"},
                    "tags": {"language": "und", "title": "   "},
                }
            ],
            "format": {"format_name": "avi", "duration": "N/A", "bit_rate": "x"},
        },
        size_bytes=0,
        file_name="damaged.avi",
    )
    video = analysis.video_streams[0]
    assert video.codec == "unknown"
    assert (video.width, video.height, video.bitrate, video.level) == (None, None, None, None)
    assert video.pixel_format is None
    assert video.bit_depth is None
    assert video.color_transfer is None
    assert video.codec_tag is None
    assert video.sample_aspect_ratio is None
    assert video.duration_seconds is None
    assert video.frame_count is None
    assert video.language is None
    assert video.title is None
    assert not video.disposition.default
    assert analysis.duration_seconds is None
    assert analysis.bitrate is None
    assert analysis.warnings == (
        "stream 0: the codec could not be identified",
        "the duration is unknown",
    )


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"streams": "not a list", "format": []},
        {"streams": [None, 3, "x", []], "format": {"format_name": 7}},
        {"streams": [{"codec_type": "attachment", "codec_name": "ttf"}], "format": {}},
        {"streams": [{"codec_type": "data", "codec_name": "bin_data"}], "format": {}},
    ],
)
def test_nothing_playable_is_unsupported(data: dict[str, Any]) -> None:
    with pytest.raises(UnsupportedMediaError, match="no audio, video or subtitle stream"):
        parse_probe_output(data, size_bytes=10)


def test_attachments_and_data_streams_are_kept_separately() -> None:
    analysis = _parse(
        _probe(
            _video(),
            {
                "codec_type": "attachment",
                "codec_name": "ttf",
                "tags": {"filename": "font.ttf", "mimetype": "font/ttf"},
            },
            {"codec_type": "data", "codec_name": "bin_data"},
            {"codec_type": "something-new"},
        )
    )
    kinds = [(s.kind, s.codec, s.filename) for s in analysis.other_streams]
    assert kinds == [
        ("attachment", "ttf", "font.ttf"),
        ("data", "bin_data", None),
        ("unknown", "unknown", None),
    ]
    assert analysis.other_streams[0].mimetype == "font/ttf"


def test_missing_stream_index_uses_position() -> None:
    data = {
        "streams": [{"codec_type": "audio", "codec_name": "aac"}, {"codec_type": "video"}],
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "1"},
    }
    analysis = parse_probe_output(data, size_bytes=1)
    assert analysis.audio_streams[0].index == 0
    assert analysis.video_streams[0].index == 1


def test_bitrate_is_derived_from_size_when_missing() -> None:
    analysis = parse_probe_output(
        _probe(_video(), duration="8.0"), size_bytes=1_000_000, file_name="a.mkv"
    )
    assert analysis.bitrate == 1_000_000


def test_subtitle_kinds() -> None:
    codecs = ["subrip", "ass", "webvtt", "mov_text", "hdmv_pgs_subtitle", "dvd_subtitle", "x"]
    streams = [{"codec_type": "subtitle", "codec_name": codec} for codec in codecs]
    analysis = _parse(_probe(_video(), *streams))
    text_based = {s.codec: s.text_based for s in analysis.subtitle_streams}
    assert text_based == {
        "subrip": True,
        "ass": True,
        "webvtt": True,
        "mov_text": True,
        "hdmv_pgs_subtitle": False,
        "dvd_subtitle": False,
        "x": False,
    }


def test_dispositions() -> None:
    disposition = {
        "default": 1,
        "forced": 1,
        "hearing_impaired": 1,
        "visual_impaired": 0,
        "comment": 1,
        "original": 1,
        "dub": 0,
        "captions": 1,
        "descriptions": 1,
        "attached_pic": 0,
    }
    analysis = _parse(
        _probe(
            _video(), {"codec_type": "subtitle", "codec_name": "subrip", "disposition": disposition}
        )
    )
    flags = analysis.subtitle_streams[0].disposition
    assert flags.default
    assert flags.forced
    assert flags.hearing_impaired
    assert not flags.visual_impaired
    assert flags.commentary
    assert flags.original
    assert not flags.dub
    assert flags.captions
    assert flags.descriptions
    assert not flags.attached_picture


def test_primary_streams_prefer_the_default_flag() -> None:
    analysis = _parse(
        _probe(
            _video(),
            _video(disposition={"default": 1}),
            {"codec_type": "audio", "codec_name": "aac"},
            {"codec_type": "audio", "codec_name": "ac3", "disposition": {"default": 1}},
        )
    )
    assert analysis.primary_video is not None
    assert analysis.primary_video.index == 1
    assert analysis.primary_audio is not None
    assert analysis.primary_audio.codec == "ac3"


def test_chapters_skip_invalid_entries() -> None:
    data = _probe(_video())
    data["chapters"] = [
        {"start_time": "0.000000", "end_time": "10.000000", "tags": {"title": "One"}},
        {"start_time": "20.0", "end_time": "10.0"},
        {"start_time": "N/A", "end_time": "30.0"},
        {"start_time": "30.0", "end_time": "40.0"},
    ]
    chapters = _parse(data).chapters
    assert [(c.index, c.title, c.start_seconds) for c in chapters] == [
        (0, "One", 0.0),
        (3, None, 30.0),
    ]


def test_tags_and_warnings_are_bounded() -> None:
    tags = {f"Key{i}": "v" * 5000 for i in range(MAX_TAGS + 50)}
    streams = [{"codec_type": "audio"} for _ in range(MAX_WARNINGS + 10)]
    analysis = parse_probe_output(
        {"streams": streams, "format": {"format_name": "ogg", "tags": tags}}, size_bytes=1
    )
    assert len(analysis.tags) == MAX_TAGS
    assert all(key == key.lower() for key in analysis.tags)
    assert all(len(value) == 1000 for value in analysis.tags.values())
    assert len(analysis.warnings) == MAX_WARNINGS
    assert analysis.media_kind is MediaKind.AUDIO


@pytest.mark.parametrize(
    ("format_names", "brand", "suffix", "container"),
    [
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), "isom", ".mp4", "mp4"),
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), "mp42", ".mkv", "mp4"),
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), "qt  ", ".mp4", "mov"),
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), "M4V ", ".mp4", "m4v"),
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), "M4A ", ".m4a", "m4a"),
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), "3gp5", ".3gp", "3gp"),
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), None, ".MOV", "mov"),
        (("mov", "mp4", "m4a", "3gp", "3g2", "mj2"), None, ".mp4", "mp4"),
        (("matroska", "webm"), None, ".webm", "webm"),
        (("matroska", "webm"), None, ".mkv", "matroska"),
        (("matroska", "webm"), None, ".WEBM", "webm"),
        (("mpegts",), None, ".ts", "mpegts"),
        (("ogg",), None, ".opus", "ogg"),
        ((), None, ".bin", "unknown"),
    ],
)
def test_container_names(
    format_names: tuple[str, ...], brand: str | None, suffix: str, container: str
) -> None:
    assert container_name(format_names, brand, suffix) == container


@pytest.mark.parametrize(
    ("pixel_format", "depth"),
    [
        ("yuv420p", 8),
        ("yuvj420p", 8),
        ("nv12", 8),
        ("yuv420p10le", 10),
        ("yuv422p10le", 10),
        ("yuv444p12le", 12),
        ("p010le", 10),
        ("p016le", 16),
        ("gray10le", 10),
        ("rgb48le", None),
        ("pal8", None),
        (None, None),
    ],
)
def test_pixel_format_bit_depth(pixel_format: str | None, depth: int | None) -> None:
    assert pixel_format_bit_depth(pixel_format) == depth
