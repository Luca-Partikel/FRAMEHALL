"""HLS playlists written by FRAMEHALL (groundwork for the streaming sessions, M8).

FFmpeg's own playlist grows while it runs and starts again after every seek.
Players get playlists generated from a :class:`SegmentPlan` instead: a
full-length VOD media playlist that is valid before the first segment exists,
and a master playlist that tells the player the codecs, resolution, frame rate
and dynamic range before it downloads anything.

Codec strings come from the initialization segment FFmpeg wrote
(:func:`framehall.media.fmp4.codec_strings`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from framehall.media.commands import HLS_INIT_SEGMENT, hls_segment_name
from framehall.media.languages import language_tag
from framehall.media.models import FrameRate, HdrFormat
from framehall.media.segments import SegmentPlan

__all__ = [
    "HlsSubtitleRendition",
    "HlsVariant",
    "master_playlist",
    "media_playlist",
    "subtitle_playlist",
]

_UNSAFE_URI = re.compile(r"[\x00-\x20\"\x7f]")
_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\"\x7f]")


@dataclass(frozen=True, slots=True)
class HlsVariant:
    """One ``EXT-X-STREAM-INF`` entry: a media playlist with muxed video and audio."""

    uri: str
    bandwidth: int
    """Peak bits per second of the segments."""
    codecs: Sequence[str]
    average_bandwidth: int | None = None
    resolution: tuple[int, int] | None = None
    frame_rate: FrameRate | None = None
    video_range: HdrFormat | None = None
    supplemental_codecs: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class HlsSubtitleRendition:
    """One WebVTT subtitle playlist offered next to the variants."""

    uri: str
    name: str
    language: str | None = None
    default: bool = False
    forced: bool = False


def media_playlist(
    plan: SegmentPlan,
    *,
    init_uri: str = HLS_INIT_SEGMENT,
    segment_uri: Callable[[int], str] = hls_segment_name,
) -> str:
    """Full-length VOD playlist of fMP4 segments, numbered from 0."""
    _check_uri(init_uri)
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        f"#EXT-X-TARGETDURATION:{plan.target_duration}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        f'#EXT-X-MAP:URI="{init_uri}"',
    ]
    for number, duration in enumerate(plan.durations):
        uri = segment_uri(number)
        _check_uri(uri)
        lines += [f"#EXTINF:{duration:.6f},", uri]
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def subtitle_playlist(duration: float, uri: str) -> str:
    """VOD playlist of one WebVTT file that covers the whole stream.

    The file's ``X-TIMESTAMP-MAP`` header places its cues on the media
    timeline, so one segment fits every run of the session.
    """
    if not math.isfinite(duration) or duration <= 0:
        msg = "the duration must be positive"
        raise ValueError(msg)
    _check_uri(uri)
    return (
        "\n".join(
            [
                "#EXTM3U",
                "#EXT-X-VERSION:7",
                f"#EXT-X-TARGETDURATION:{math.ceil(duration)}",
                "#EXT-X-MEDIA-SEQUENCE:0",
                "#EXT-X-PLAYLIST-TYPE:VOD",
                f"#EXTINF:{duration:.6f},",
                uri,
                "#EXT-X-ENDLIST",
            ]
        )
        + "\n"
    )


def master_playlist(
    variants: Sequence[HlsVariant], subtitles: Sequence[HlsSubtitleRendition] = ()
) -> str:
    """Master playlist for the variants, with subtitles as one rendition group."""
    if not variants:
        msg = "a master playlist needs at least one variant"
        raise ValueError(msg)
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-INDEPENDENT-SEGMENTS"]
    names: set[str] = set()
    for rendition in subtitles:
        _check_uri(rendition.uri)
        attributes = [
            "TYPE=SUBTITLES",
            'GROUP-ID="subs"',
            f'NAME="{_unique(_text(rendition.name) or "Subtitles", names)}"',
        ]
        language = language_tag(rendition.language)
        if language is not None:
            attributes.append(f'LANGUAGE="{language}"')
        attributes += [
            f"DEFAULT={'YES' if rendition.default else 'NO'}",
            # A forced rendition must be selectable without the user choosing it.
            f"AUTOSELECT={'YES' if rendition.default or rendition.forced else 'NO'}",
            f"FORCED={'YES' if rendition.forced else 'NO'}",
            f'URI="{rendition.uri}"',
        ]
        lines.append("#EXT-X-MEDIA:" + ",".join(attributes))
    for variant in variants:
        _check_uri(variant.uri)
        if variant.bandwidth <= 0 or not variant.codecs:
            msg = "a variant needs a bandwidth and its codecs"
            raise ValueError(msg)
        attributes = [f"BANDWIDTH={variant.bandwidth}"]
        if variant.average_bandwidth:
            attributes.append(f"AVERAGE-BANDWIDTH={variant.average_bandwidth}")
        attributes.append(f'CODECS="{",".join(_codec(codec) for codec in variant.codecs)}"')
        if variant.supplemental_codecs:
            codecs = ",".join(_codec(codec) for codec in variant.supplemental_codecs)
            attributes.append(f'SUPPLEMENTAL-CODECS="{codecs}"')
        if variant.resolution is not None:
            width, height = variant.resolution
            attributes.append(f"RESOLUTION={width}x{height}")
        if variant.frame_rate is not None:
            attributes.append(f"FRAME-RATE={variant.frame_rate.value:.3f}")
        if variant.video_range is not None:
            attributes.append(f"VIDEO-RANGE={_video_range(variant.video_range)}")
        if subtitles:
            attributes.append('SUBTITLES="subs"')
        lines += ["#EXT-X-STREAM-INF:" + ",".join(attributes), variant.uri]
    return "\n".join(lines) + "\n"


def _unique(name: str, taken: set[str]) -> str:
    """The renditions of a group need different names (RFC 8216 section 4.3.4.1.1)."""
    candidate = name
    number = 2
    while candidate in taken:
        candidate = f"{name} ({number})"
        number += 1
    taken.add(candidate)
    return candidate


def _video_range(dynamic_range: HdrFormat) -> str:
    if dynamic_range is HdrFormat.HLG:
        return "HLG"
    if dynamic_range is HdrFormat.SDR:
        return "SDR"
    return "PQ"  # HDR10, HDR10+ and Dolby Vision on a PQ base


def _check_uri(uri: str) -> None:
    if not uri or _UNSAFE_URI.search(uri):
        msg = f"unusable playlist URI: {uri!r}"
        raise ValueError(msg)


def _codec(codec: str) -> str:
    if not codec or _UNSAFE_URI.search(codec) or "," in codec:
        msg = f"unusable codec string: {codec!r}"
        raise ValueError(msg)
    return codec


def _text(value: str) -> str:
    return _UNSAFE_TEXT.sub("", value.replace('"', "'")).strip()
