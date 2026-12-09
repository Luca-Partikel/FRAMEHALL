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
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from framehall.media.commands import HLS_INIT_SEGMENT, hls_segment_name
from framehall.media.languages import language_tag
from framehall.media.models import FrameRate, HdrFormat
from framehall.media.segments import SegmentPlan

__all__ = [
    "HlsAudioRendition",
    "HlsSubtitleRendition",
    "HlsVariant",
    "master_playlist",
    "media_playlist",
    "subtitle_playlist",
]

_UNSAFE_URI = re.compile(r"[\x00-\x20\"\x7f]")
# Rendition names come from file tags. Players split playlists at more than
# CR and LF, and some find tags anywhere in a line (Security SB-2), so a name
# keeps none of: controls, format characters (bidi controls among them), line
# and paragraph separators, private-use and surrogate code points, and "#".
_DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cs"})
MAX_NAME_LENGTH = 128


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
class HlsAudioRendition:
    """One audio playlist offered next to the variants (the variants then carry no audio)."""

    uri: str
    name: str
    language: str | None = None
    default: bool = False
    channels: int | None = None
    autoselect: bool = True
    describes_video: bool = False
    """An audio description: players pick it when the viewer asked for one."""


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
    variants: Sequence[HlsVariant],
    subtitles: Sequence[HlsSubtitleRendition] = (),
    audio: Sequence[HlsAudioRendition] = (),
) -> str:
    """Master playlist for the variants, with audio and subtitles as rendition groups.

    With ``audio``, every variant refers to the audio group and carries no
    audio of its own: exactly one rendition must be the default.
    """
    if not variants:
        msg = "a master playlist needs at least one variant"
        raise ValueError(msg)
    if audio and sum(rendition.default for rendition in audio) != 1:
        msg = "exactly one audio rendition is the default"
        raise ValueError(msg)
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-INDEPENDENT-SEGMENTS"]
    audio_names = _Names()
    for number, track in enumerate(audio, start=1):
        _check_uri(track.uri)
        attributes = [
            "TYPE=AUDIO",
            'GROUP-ID="audio"',
            f'NAME="{audio_names.unique(_text(track.name) or f"Audio {number}")}"',
        ]
        language = language_tag(track.language)
        if language is not None:
            attributes.append(f'LANGUAGE="{language}"')
        attributes += [
            f"DEFAULT={'YES' if track.default else 'NO'}",
            f"AUTOSELECT={'YES' if track.default or track.autoselect else 'NO'}",
        ]
        if track.describes_video:
            attributes.append('CHARACTERISTICS="public.accessibility.describes-video"')
        if track.channels is not None and track.channels > 0:
            attributes.append(f'CHANNELS="{track.channels}"')
        attributes.append(f'URI="{track.uri}"')
        lines.append("#EXT-X-MEDIA:" + ",".join(attributes))
    names = _Names()
    for rendition in subtitles:
        _check_uri(rendition.uri)
        attributes = [
            "TYPE=SUBTITLES",
            'GROUP-ID="subs"',
            f'NAME="{names.unique(_text(rendition.name) or "Subtitles")}"',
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
        if audio:
            attributes.append('AUDIO="audio"')
        if subtitles:
            attributes.append('SUBTITLES="subs"')
        lines += ["#EXT-X-STREAM-INF:" + ",".join(attributes), variant.uri]
    return "\n".join(lines) + "\n"


class _Names:
    """The renditions of a group need different names (RFC 8216 section 4.3.4.1.1).

    Repeated names get " (2)", " (3)", ...; each name continues from its last
    number, so many equal names take linear time (Security SB-4).
    """

    def __init__(self) -> None:
        self._taken: set[str] = set()
        self._next: dict[str, int] = {}

    def unique(self, name: str) -> str:
        candidate = name
        number = self._next.get(name, 2)
        while candidate in self._taken:
            candidate = f"{name} ({number})"
            number += 1
        self._next[name] = number
        self._taken.add(candidate)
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
    """``value`` for a quoted attribute: see :data:`_DROPPED_CATEGORIES`.

    Double quotes become single ones, runs of white space one space, and the
    result has at most :data:`MAX_NAME_LENGTH` characters.
    """
    kept = "".join(
        "'" if char == '"' else char
        for char in value
        if char != "#" and unicodedata.category(char) not in _DROPPED_CATEGORIES
    )
    return " ".join(kept.split())[:MAX_NAME_LENGTH].rstrip()
