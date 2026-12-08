"""Typed results of media analysis.

These models are the media engine's public data: the library stores them
(``media_versions`` / ``media_streams``), the playback decision reads them and
the API returns them. They are immutable and serialise to JSON with
``model_dump(mode="json")``. Values FFprobe did not report are ``None``; they
are never guessed.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Bump when the meaning or shape of the analysis changes, so stored results
# can be recognised as outdated and analysed again.
ANALYSIS_VERSION = 1


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class MediaKind(StrEnum):
    """What a file is, judged by the streams it contains."""

    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"


class HdrFormat(StrEnum):
    """Dynamic range of a video stream.

    ``DOLBY_VISION`` wins over the base layer's signalling; the base layer's
    format is then available as :attr:`DolbyVision.compatible_format`.
    ``HDR10_PLUS`` is reported when HDR10+ dynamic metadata was found in the
    first frame.
    """

    SDR = "sdr"
    HDR10 = "hdr10"
    HDR10_PLUS = "hdr10_plus"
    HLG = "hlg"
    DOLBY_VISION = "dolby_vision"


class Disposition(_Model):
    """Track flags set in the container."""

    default: bool = False
    forced: bool = False
    hearing_impaired: bool = False
    visual_impaired: bool = False
    commentary: bool = False
    original: bool = False
    dub: bool = False
    captions: bool = False
    descriptions: bool = False
    attached_picture: bool = False


class FrameRate(_Model):
    """Exact frame rate as a fraction, for example 24000/1001."""

    numerator: int = Field(gt=0)
    denominator: int = Field(gt=0)

    @property
    def value(self) -> float:
        return self.numerator / self.denominator

    def __str__(self) -> str:
        return f"{self.numerator}/{self.denominator}"


class MasteringDisplay(_Model):
    """SMPTE ST 2086 mastering display colour volume (HDR10 static metadata).

    Chromaticity coordinates are CIE 1931 xy values; luminance is in cd/m².
    """

    red_x: float | None = None
    red_y: float | None = None
    green_x: float | None = None
    green_y: float | None = None
    blue_x: float | None = None
    blue_y: float | None = None
    white_point_x: float | None = None
    white_point_y: float | None = None
    min_luminance: float | None = None
    max_luminance: float | None = None


class ContentLightLevel(_Model):
    """CTA-861.3 content light level (MaxCLL and MaxFALL, in cd/m²)."""

    max_content: int | None = None
    max_average: int | None = None


class DolbyVision(_Model):
    """Dolby Vision decoder configuration record of a video stream."""

    profile: int
    level: int | None = None
    rpu_present: bool = False
    enhancement_layer_present: bool = False
    base_layer_present: bool = False
    base_layer_compatibility_id: int | None = None

    @property
    def compatible_format(self) -> HdrFormat | None:
        """What a player without Dolby Vision sees in the base layer, if usable.

        Compatibility ids per the Dolby Vision streams specification:
        1 and 6 are HDR10, 2 is SDR (BT.709), 4 is HLG; 0 (profile 5) has no
        compatible base layer and needs tone mapping.
        """
        return {
            1: HdrFormat.HDR10,
            2: HdrFormat.SDR,
            4: HdrFormat.HLG,
            6: HdrFormat.HDR10,
        }.get(self.base_layer_compatibility_id or 0)


class _Stream(_Model):
    index: int = Field(ge=0, description="Stream index inside the file, as FFmpeg numbers it")
    codec: str = Field(description="FFmpeg codec name, for example h264, hevc, aac, subrip")
    codec_long_name: str | None = None
    codec_tag: str | None = Field(default=None, description="Four-character code, e.g. hvc1")
    profile: str | None = None
    language: str | None = Field(default=None, description="ISO 639-2/T code, e.g. deu")
    title: str | None = None
    bitrate: int | None = Field(default=None, description="Bits per second")
    duration_seconds: float | None = None
    disposition: Disposition = Disposition()


class VideoStream(_Stream):
    kind: Literal["video"] = "video"
    width: int | None = None
    height: int | None = None
    display_aspect_ratio: str | None = None
    sample_aspect_ratio: str | None = None
    level: int | None = None
    pixel_format: str | None = None
    bit_depth: int | None = None
    frame_rate: FrameRate | None = None
    frame_count: int | None = None
    interlaced: bool | None = None
    field_order: str | None = None
    color_range: str | None = None
    color_space: str | None = None
    color_primaries: str | None = None
    color_transfer: str | None = None
    hdr_format: HdrFormat = HdrFormat.SDR
    dolby_vision: DolbyVision | None = None
    mastering_display: MasteringDisplay | None = None
    content_light_level: ContentLightLevel | None = None
    rotation: Literal[0, 90, 180, 270] = Field(
        default=0, description="Clockwise rotation a player applies for display"
    )


class AudioStream(_Stream):
    kind: Literal["audio"] = "audio"
    channels: int | None = None
    channel_layout: str | None = None
    sample_rate: int | None = None
    bit_depth: int | None = Field(default=None, description="Only for PCM and lossless codecs")


class SubtitleStream(_Stream):
    kind: Literal["subtitle"] = "subtitle"
    text_based: bool = Field(
        description="Text subtitles can be converted to WebVTT; image subtitles must be burned in"
    )


class OtherStream(_Stream):
    """Attachments (fonts), data and unknown streams. Not playable."""

    kind: Literal["attachment", "data", "unknown"]
    filename: str | None = None
    mimetype: str | None = None


class Chapter(_Model):
    index: int = Field(ge=0)
    start_seconds: float
    end_seconds: float
    title: str | None = None


class MediaAnalysis(_Model):
    """Technical description of one media file."""

    analysis_version: int = ANALYSIS_VERSION
    media_kind: MediaKind
    container: str = Field(
        description="Normalised container: mp4, m4v, m4a, mov, matroska, webm, mpegts, ..."
    )
    format_names: tuple[str, ...] = Field(description="FFmpeg demuxer names")
    format_long_name: str | None = None
    major_brand: str | None = Field(default=None, description="ISO BMFF brand, e.g. isom")
    duration_seconds: float | None = None
    start_time_seconds: float | None = None
    size_bytes: int = Field(ge=0)
    bitrate: int | None = Field(default=None, description="Overall bits per second")
    title: str | None = None
    tags: dict[str, str] = Field(default_factory=dict)
    video_streams: tuple[VideoStream, ...] = ()
    audio_streams: tuple[AudioStream, ...] = ()
    subtitle_streams: tuple[SubtitleStream, ...] = ()
    attached_pictures: tuple[VideoStream, ...] = Field(
        default=(), description="Cover art stored as a video stream"
    )
    other_streams: tuple[OtherStream, ...] = ()
    chapters: tuple[Chapter, ...] = ()
    probe_score: int | None = None
    warnings: tuple[str, ...] = Field(
        default=(), description="Problems that did not stop the analysis"
    )

    @property
    def primary_video(self) -> VideoStream | None:
        """The default video stream, or the first one."""
        return _primary(self.video_streams)

    @property
    def primary_audio(self) -> AudioStream | None:
        """The default audio stream, or the first one."""
        return _primary(self.audio_streams)

    @property
    def is_hdr(self) -> bool:
        video = self.primary_video
        return video is not None and video.hdr_format is not HdrFormat.SDR


def _primary[S: _Stream](streams: tuple[S, ...]) -> S | None:
    for stream in streams:
        if stream.disposition.default:
            return stream
    return streams[0] if streams else None
