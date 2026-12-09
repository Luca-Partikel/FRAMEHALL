"""Segment plans and playlists (groundwork for M7 and M8), checked without FFmpeg."""

from __future__ import annotations

import re
import time

import pytest

from framehall.media import (
    FrameRate,
    HdrFormat,
    HlsAudioRendition,
    HlsSubtitleRendition,
    HlsVariant,
    KeyframeIndex,
    SegmentPlan,
    fixed_segment_plan,
    keyframe_segment_plan,
    language_tag,
    master_playlist,
    media_playlist,
    subtitle_playlist,
)
from framehall.media.playlists import MAX_NAME_LENGTH

# --------------------------------------------------------------------------
# plans


@pytest.mark.parametrize(
    ("duration", "starts", "last"),
    [
        (60.0, tuple(range(0, 60, 6)), 6.0),
        (61.5, tuple(range(0, 62, 6)), 1.5),
        (6.0, (0,), 6.0),
        (2.5, (0,), 2.5),
        # FFmpeg prints six decimals; a hair over a boundary is no extra segment.
        (12.0000004, (0, 6), 6.0000004),
    ],
)
def test_fixed_plan(duration: float, starts: tuple[int, ...], last: float) -> None:
    plan = fixed_segment_plan(duration, 6)
    assert plan.starts == tuple(float(start) for start in starts)
    assert plan.durations[-1] == pytest.approx(last)
    assert all(length == 6.0 for length in plan.durations[:-1])
    assert plan.target_duration == (6 if duration >= 6 else 3)
    assert plan.end == duration


def test_fixed_plan_needs_a_duration() -> None:
    for duration in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive"):
            fixed_segment_plan(duration, 6)


def test_keyframe_plan_follows_the_muxer() -> None:
    """FFmpeg counts boundaries per segment written: after a long GOP the next keyframe cuts."""
    index = KeyframeIndex(stream_index=0, times=(0, 3.2, 6.4, 7.0, 13.0, 25.0, 25.5, 27.0, 29.0))
    plan = keyframe_segment_plan(index, end=32.0, segment_seconds=6)
    assert plan.starts == (0, 6.4, 13.0, 25.0, 25.5)
    assert plan.durations == pytest.approx((6.4, 6.6, 12.0, 0.5, 6.5))
    assert plan.target_duration == 12


def test_earlier_audio_moves_the_boundaries() -> None:
    index = KeyframeIndex(
        stream_index=0, times=(0.0, 5.98, 7.0, 12.5), stream_starts={0: 0.0, 1: -0.021}
    )
    video_only = keyframe_segment_plan(index, end=14.0, segment_seconds=6)
    with_audio = keyframe_segment_plan(index, end=14.0, segment_seconds=6, with_streams=(1,))
    assert video_only.starts == (0.0, 7.0, 12.5)
    assert with_audio.starts == (0.0, 5.98, 12.5)
    # Streams without a known start change nothing.
    unknown = keyframe_segment_plan(index, end=14.0, segment_seconds=6, with_streams=(5,))
    assert unknown == video_only


def test_keyframe_plan_from_a_late_start() -> None:
    """MPEG-TS recordings start at an arbitrary time; boundaries count from there."""
    index = KeyframeIndex(stream_index=0, times=(1.4, 3.4, 5.4, 7.4, 9.4, 11.4, 13.4))
    plan = keyframe_segment_plan(index, end=15.0, segment_seconds=6)
    assert plan.starts == (1.4, 7.4, 13.4)
    assert plan.durations == pytest.approx((6.0, 6.0, 1.6))


def test_keyframes_after_the_end_are_ignored() -> None:
    index = KeyframeIndex(stream_index=0, times=(0.0, 6.0, 12.0))
    plan = keyframe_segment_plan(index, end=12.0, segment_seconds=6)
    assert plan.starts == (0.0, 6.0)


def test_segment_lookup() -> None:
    plan = SegmentPlan(segment_seconds=6, starts=(0.0, 6.4, 12.8), end=20.0)
    assert [plan.segment_at(time) for time in (-1, 0, 6.3999, 6.4, 12.79, 12.8, 25)] == [
        0,
        0,
        0,
        1,
        1,
        2,
        2,
    ]
    assert plan.count == 3


def test_plans_and_indexes_must_be_ordered() -> None:
    with pytest.raises(ValueError, match="ascending"):
        KeyframeIndex(stream_index=0, times=(0.0, 4.0, 4.0))
    with pytest.raises(ValueError, match="ascending"):
        SegmentPlan(segment_seconds=6, starts=(0.0, 6.0), end=6.0)
    with pytest.raises(ValueError, match="at least 1"):
        SegmentPlan(segment_seconds=6, starts=(), end=6.0)


# --------------------------------------------------------------------------
# playlists


def test_media_playlist() -> None:
    plan = SegmentPlan(segment_seconds=6, starts=(0.0, 6.4, 12.8), end=14.0)
    assert media_playlist(plan) == (
        "#EXTM3U\n"
        "#EXT-X-VERSION:7\n"
        "#EXT-X-TARGETDURATION:7\n"
        "#EXT-X-MEDIA-SEQUENCE:0\n"
        "#EXT-X-PLAYLIST-TYPE:VOD\n"
        "#EXT-X-INDEPENDENT-SEGMENTS\n"
        '#EXT-X-MAP:URI="init.mp4"\n'
        "#EXTINF:6.400000,\n"
        "segment_00000.m4s\n"
        "#EXTINF:6.400000,\n"
        "segment_00001.m4s\n"
        "#EXTINF:1.200000,\n"
        "segment_00002.m4s\n"
        "#EXT-X-ENDLIST\n"
    )


def test_media_playlist_with_own_uris() -> None:
    plan = fixed_segment_plan(7.0, 6)
    text = media_playlist(
        plan, init_uri="init.mp4?t=abc", segment_uri=lambda number: f"seg/{number}.m4s?t=abc"
    )
    assert '#EXT-X-MAP:URI="init.mp4?t=abc"' in text
    assert "seg/1.m4s?t=abc\n" in text


@pytest.mark.parametrize("uri", ["", "a b.m4s", 'a".m4s', "a\n#EXT-X-ENDLIST", "a\r.m4s"])
def test_playlist_uris_cannot_break_the_playlist(uri: str) -> None:
    plan = fixed_segment_plan(7.0, 6)
    with pytest.raises(ValueError, match="URI"):
        media_playlist(plan, segment_uri=lambda _: uri)
    with pytest.raises(ValueError, match="URI"):
        media_playlist(plan, init_uri=uri)
    with pytest.raises(ValueError, match="URI"):
        master_playlist([HlsVariant(uri=uri, bandwidth=1, codecs=("avc1.640028",))])


def test_master_playlist() -> None:
    variant = HlsVariant(
        uri="index.m3u8",
        bandwidth=8_000_000,
        average_bandwidth=5_000_000,
        codecs=("hvc1.2.4.L150.90", "ec-3"),
        supplemental_codecs=("dvh1.08.06/db1p",),
        resolution=(3840, 2160),
        frame_rate=FrameRate(numerator=24000, denominator=1001),
        video_range=HdrFormat.DOLBY_VISION,
    )
    subtitles = [
        HlsSubtitleRendition(uri="subtitles/2.m3u8", name="English", language="eng", default=True),
        HlsSubtitleRendition(
            uri="subtitles/3.m3u8", name='Deutsch "forced"\n', language="ger", forced=True
        ),
        HlsSubtitleRendition(uri="subtitles/4.m3u8", name="", language="und"),
    ]
    assert master_playlist([variant], subtitles).splitlines() == [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",'
        'DEFAULT=YES,AUTOSELECT=YES,FORCED=NO,URI="subtitles/2.m3u8"',
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="Deutsch \'forced\'",LANGUAGE="de",'
        'DEFAULT=NO,AUTOSELECT=YES,FORCED=YES,URI="subtitles/3.m3u8"',
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="Subtitles",'
        'DEFAULT=NO,AUTOSELECT=NO,FORCED=NO,URI="subtitles/4.m3u8"',
        '#EXT-X-STREAM-INF:BANDWIDTH=8000000,AVERAGE-BANDWIDTH=5000000,CODECS="hvc1.2.4.L150.90,'
        'ec-3",SUPPLEMENTAL-CODECS="dvh1.08.06/db1p",RESOLUTION=3840x2160,FRAME-RATE=23.976,'
        'VIDEO-RANGE=PQ,SUBTITLES="subs"',
        "index.m3u8",
    ]


def test_master_playlist_with_audio_renditions() -> None:
    variant = HlsVariant(uri="video.m3u8", bandwidth=6_000_000, codecs=("avc1.640028", "ec-3"))
    audio = [
        HlsAudioRendition(
            uri="audio/1.m3u8", name="English 5.1", language="eng", default=True, channels=6
        ),
        HlsAudioRendition(uri="audio/2.m3u8", name="Deutsch\u2028#EXT", language="ger", channels=2),
        HlsAudioRendition(uri="audio/3.m3u8", name="Commentary", language="eng", autoselect=False),
        HlsAudioRendition(uri="audio/4.m3u8", name="", language="ger", describes_video=True),
        HlsAudioRendition(uri="audio/5.m3u8", name="", language=None),
    ]
    subtitles = [HlsSubtitleRendition(uri="subtitles/7.m3u8", name="English", language="eng")]
    assert master_playlist([variant], subtitles, audio).splitlines() == [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="English 5.1",LANGUAGE="en",DEFAULT=YES,'
        'AUTOSELECT=YES,CHANNELS="6",URI="audio/1.m3u8"',
        # Names lose separators and "#" (SB-2), like subtitle names.
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="DeutschEXT",LANGUAGE="de",DEFAULT=NO,'
        'AUTOSELECT=YES,CHANNELS="2",URI="audio/2.m3u8"',
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Commentary",LANGUAGE="en",DEFAULT=NO,'
        'AUTOSELECT=NO,URI="audio/3.m3u8"',
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Audio 4",LANGUAGE="de",DEFAULT=NO,'
        'AUTOSELECT=YES,CHARACTERISTICS="public.accessibility.describes-video",'
        'URI="audio/4.m3u8"',
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Audio 5",DEFAULT=NO,AUTOSELECT=YES,'
        'URI="audio/5.m3u8"',
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",'
        'DEFAULT=NO,AUTOSELECT=NO,FORCED=NO,URI="subtitles/7.m3u8"',
        '#EXT-X-STREAM-INF:BANDWIDTH=6000000,CODECS="avc1.640028,ec-3",AUDIO="audio",'
        'SUBTITLES="subs"',
        "video.m3u8",
    ]
    # Audio names are unique within their group, independently of subtitles.
    twins = [
        HlsAudioRendition(uri="audio/1.m3u8", name="English", default=True),
        HlsAudioRendition(uri="audio/2.m3u8", name="English"),
    ]
    text = master_playlist([variant], [], twins)
    assert 'NAME="English",' in text
    assert 'NAME="English (2)",' in text

    with pytest.raises(ValueError, match="exactly one audio rendition is the default"):
        master_playlist([variant], [], [HlsAudioRendition(uri="audio/1.m3u8", name="a")])
    with pytest.raises(ValueError, match="exactly one audio rendition is the default"):
        master_playlist([variant], [], [*twins[:1], *twins[:1]])
    bad = HlsAudioRendition(uri='audio/1.m3u8"', name="a", default=True)
    with pytest.raises(ValueError, match="unusable playlist URI"):
        master_playlist([variant], [], [bad])


def test_rendition_names_are_unique() -> None:
    variant = HlsVariant(uri="video.m3u8", bandwidth=1, codecs=("avc1.640028",))
    subtitles = [
        HlsSubtitleRendition(uri=f"subtitles/{index}.m3u8", name=name, language="eng")
        for index, name in enumerate(["English", "English", "", "Subtitles", 'English"'])
    ]
    names = [
        line.split('NAME="')[1].split('"')[0]
        for line in master_playlist([variant], subtitles).splitlines()
        if line.startswith("#EXT-X-MEDIA:")
    ]
    assert names == ["English", "English (2)", "Subtitles", "Subtitles (2)", "English'"]


def test_rendition_names_cannot_add_playlist_lines_or_attributes() -> None:
    """Security SB-2: players split at more than CR and LF and find tags inside lines."""
    variant = HlsVariant(uri="video.m3u8", bandwidth=1, codecs=("avc1.640028",))
    hostile = [
        "Deutsch #EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID=subs,NAME=x,"
        "URI=https://attacker.example/s.m3u8\u2028(SDH)",
        "#EXT-X-STREAM-INF:BANDWIDTH=1,CODECS=hev1.bogus,RESOLUTION=1x1,X=",
        "a\u2029b\x85c\x0bd\x1ee",
        "\u202eevil\u202c \u200bzero\ufeffwidth\ue000private\U000f0000",
        "  wide\u00a0\u3000 spaces\t ",
        "x" * 1000,
    ]
    subtitles = [
        HlsSubtitleRendition(uri=f"subtitles/{index}.m3u8", name=name, language="eng")
        for index, name in enumerate(hostile)
    ]
    text = master_playlist([variant], subtitles)
    lines = text.splitlines()  # splits at every line boundary Python knows, U+2028 included
    assert len(lines) == 3 + len(hostile) + 2
    assert text.count("#") == len(lines) - 1  # only the tags themselves; the URI line has none
    media = [_attributes(line, "#EXT-X-MEDIA:") for line in lines[3 : 3 + len(hostile)]]
    assert [entry["URI"] for entry in media] == [
        f'"subtitles/{index}.m3u8"' for index in range(len(hostile))
    ]
    assert _attributes(lines[-2], "#EXT-X-STREAM-INF:")["CODECS"] == '"avc1.640028"'
    assert [entry["NAME"].strip('"') for entry in media] == [
        "Deutsch EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID=subs,NAME=x,"
        "URI=https://attacker.example/s.m3u8(SDH)",
        "EXT-X-STREAM-INF:BANDWIDTH=1,CODECS=hev1.bogus,RESOLUTION=1x1,X=",
        "abcde",
        "evil zerowidthprivate",
        "wide spaces",
        "x" * MAX_NAME_LENGTH,
    ]


def _attributes(line: str, tag: str) -> dict[str, str]:
    """An attribute list read the way hls.js reads it (its attr-list regex)."""
    assert line.startswith(tag)
    return {
        key.strip(): value
        for key, value in re.findall(r'(.+?)=(".*?"|.*?)(?:,|$)', line.removeprefix(tag))
    }


def test_many_equal_rendition_names_take_linear_time() -> None:
    """Security SB-4: each name continues from its last number."""
    variant = HlsVariant(uri="video.m3u8", bandwidth=1, codecs=("avc1.640028",))
    names = ["English", "English (2)", "English", *(["Same"] * 20_000)]
    subtitles = [
        HlsSubtitleRendition(uri=f"subtitles/{index}.m3u8", name=name, language="eng")
        for index, name in enumerate(names)
    ]
    started = time.monotonic()
    text = master_playlist([variant], subtitles)
    assert time.monotonic() - started < 2  # quadratic naming takes about half a minute
    found = [
        line.split('NAME="')[1].split('"')[0]
        for line in text.splitlines()
        if line.startswith("#EXT-X-MEDIA:")
    ]
    assert found[:5] == ["English", "English (2)", "English (3)", "Same", "Same (2)"]
    assert found[-1] == "Same (20000)"
    assert len(set(found)) == len(found)


def test_subtitle_playlist() -> None:
    assert subtitle_playlist(32.25, "3.vtt").splitlines() == [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        "#EXT-X-TARGETDURATION:33",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXTINF:32.250000,",
        "3.vtt",
        "#EXT-X-ENDLIST",
    ]
    for duration in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive"):
            subtitle_playlist(duration, "3.vtt")
    with pytest.raises(ValueError, match="URI"):
        subtitle_playlist(1.0, 'x".vtt')


@pytest.mark.parametrize(
    ("dynamic_range", "text"),
    [(HdrFormat.SDR, "SDR"), (HdrFormat.HDR10, "PQ"), (HdrFormat.HLG, "HLG")],
)
def test_video_range(dynamic_range: HdrFormat, text: str) -> None:
    variant = HlsVariant(
        uri="index.m3u8", bandwidth=1, codecs=("avc1.640028",), video_range=dynamic_range
    )
    assert f"VIDEO-RANGE={text}" in master_playlist([variant])


def test_master_playlist_refusals() -> None:
    with pytest.raises(ValueError, match="at least one variant"):
        master_playlist([])
    with pytest.raises(ValueError, match="bandwidth"):
        master_playlist([HlsVariant(uri="index.m3u8", bandwidth=0, codecs=("avc1.640028",))])
    with pytest.raises(ValueError, match="codecs"):
        master_playlist([HlsVariant(uri="index.m3u8", bandwidth=1, codecs=())])
    with pytest.raises(ValueError, match="codec string"):
        master_playlist([HlsVariant(uri="index.m3u8", bandwidth=1, codecs=('avc1"',))])


@pytest.mark.parametrize(
    ("code", "tag"),
    [
        ("deu", "de"),
        ("ger", "de"),
        ("eng", "en"),
        ("en-GB", "en"),
        ("iw", "he"),
        ("gsw", "gsw"),
        ("und", None),
        ("zxx", None),
        (None, None),
        ("1x", None),
    ],
)
def test_language_tags(code: str | None, tag: str | None) -> None:
    assert language_tag(code) == tag
