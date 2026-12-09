"""What a client can play and what the server can encode.

Clients send :class:`ClientCapabilities` when they ask how to play an item
(the web player derives them from ``MediaSource.isTypeSupported``; the Apple
apps from AVFoundation). The server combines them with its own
:class:`TranscodeSettings` and the user's :class:`PlaybackRequest` to decide
how to deliver the file (see :mod:`framehall.media.decision`).

Codec, container and profile names use FFmpeg's spelling, the same values
that appear in :class:`~framehall.media.models.MediaAnalysis`.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from framehall.media.languages import normalize_language
from framehall.media.models import HdrFormat


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# Common spellings of container names, mapped to the names analysis reports.
CONTAINER_ALIASES = {"mkv": "matroska", "ts": "mpegts", "m2ts": "mpegts", "qt": "mov"}


def _lower(values: tuple[str, ...] | None) -> tuple[str, ...] | None:
    if values is None:
        return None
    return tuple(value.strip().lower() for value in values if value.strip())


class VideoCodecSupport(_Model):
    """One video codec the client decodes, with its limits.

    ``None`` means "no limit". ``max_level`` uses FFmpeg's numbering:
    H.264 level 4.1 is 41, HEVC level 5.1 is 153 (level times 30).
    """

    codec: str = Field(min_length=1, max_length=32)
    profiles: tuple[str, ...] | None = Field(
        default=None, description="Accepted profiles (FFmpeg names, e.g. High, Main 10)"
    )
    max_level: int | None = Field(default=None, gt=0)
    max_width: int | None = Field(default=None, gt=0)
    max_height: int | None = Field(default=None, gt=0)
    max_bit_depth: int = Field(default=8, ge=8, le=16)
    max_frame_rate: float | None = Field(default=None, gt=0)
    dynamic_ranges: tuple[HdrFormat, ...] = Field(
        default=(HdrFormat.SDR,), description="Formats shown natively, without tone mapping"
    )
    interlaced: bool = Field(default=True, description="Interlaced video is displayed correctly")
    codec_tags: tuple[str, ...] | None = Field(
        default=None, description="Accepted ISO BMFF sample entries, e.g. hvc1 (not hev1)"
    )

    @field_validator("codec")
    @classmethod
    def _codec(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("profiles")
    @classmethod
    def _profiles(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return _lower(value)


class AudioCodecSupport(_Model):
    """One audio codec the client decodes, with its limits."""

    codec: str = Field(min_length=1, max_length=32)
    max_channels: int = Field(default=2, ge=1, le=32)
    max_sample_rate: int | None = Field(default=None, gt=0)

    @field_validator("codec")
    @classmethod
    def _codec(cls, value: str) -> str:
        return value.strip().lower()


class ClientCapabilities(_Model):
    """Playback abilities a client declares for itself."""

    containers: tuple[str, ...] = Field(
        description="Containers played directly from a file (mp4, m4v, mov, webm, matroska, ...)"
    )
    video_codecs: tuple[VideoCodecSupport, ...] = ()
    audio_codecs: tuple[AudioCodecSupport, ...] = ()
    subtitle_formats: tuple[str, ...] = Field(
        default=("webvtt",), description="Separate subtitle files the client renders (webvtt, ass)"
    )
    embedded_subtitle_codecs: tuple[str, ...] = Field(
        default=(), description="Subtitle codecs rendered from inside a directly played file"
    )
    hls: bool = Field(default=True, description="Plays HLS with fMP4 segments")
    audio_track_selection: bool = Field(
        default=False, description="Can switch between audio tracks inside one file"
    )
    max_bitrate: int | None = Field(default=None, gt=0, description="Bits per second")

    @field_validator("containers")
    @classmethod
    def _containers(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(CONTAINER_ALIASES.get(name, name) for name in _lower(value) or ())

    @field_validator("subtitle_formats", "embedded_subtitle_codecs")
    @classmethod
    def _names(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _lower(value) or ()

    def video_support(self, codec: str) -> VideoCodecSupport | None:
        for support in self.video_codecs:
            if support.codec == codec:
                return support
        return None

    def audio_support(self, codec: str) -> AudioCodecSupport | None:
        for support in self.audio_codecs:
            if support.codec == codec:
                return support
        return None


class TranscodeSettings(_Model):
    """What the server is able and allowed to encode."""

    video_encoders: tuple[str, ...] = Field(
        default=("h264",), description="Video codecs the server can encode, in preference order"
    )
    audio_encoders: tuple[str, ...] = Field(
        default=("aac", "opus", "eac3", "ac3", "mp3", "flac"),
        description="Audio codecs the server can encode, in preference order",
    )
    allow_transcoding: bool = Field(default=True, description="Server policy for this user")

    @field_validator("video_encoders", "audio_encoders")
    @classmethod
    def _names(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _lower(value) or ()


class PlaybackRequest(_Model):
    """The user's choices for one playback."""

    audio_stream_index: int | None = Field(default=None, ge=0)
    subtitle_stream_index: int | None = Field(default=None, ge=0)
    audio_languages: tuple[str, ...] = Field(
        default=(), description="Preferred audio languages, best first (ISO 639 codes)"
    )
    max_bitrate: int | None = Field(default=None, gt=0, description="Quality limit in bits/s")
    max_height: int | None = Field(default=None, gt=0, description="Quality limit, e.g. 720")
    allow_direct_play: bool = True
    subtitle_renditions: bool = Field(
        default=True,
        description="HLS: list the text subtitles as renditions of the master playlist. "
        "Players that draw subtitles from the WebVTT URLs themselves turn this off.",
    )
    audio_renditions: bool = Field(
        default=True,
        description="HLS: offer every audio stream of the file as a rendition of the master "
        "playlist, so the player switches audio without a new session. Players that "
        "switch by starting a new session turn this off.",
    )

    @field_validator("audio_languages")
    @classmethod
    def _languages(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = (normalize_language(item) for item in value)
        return tuple(item for item in normalized if item is not None)


# Conservative profile for clients that send no capabilities: what every
# current browser and Apple device plays (H.264 High up to 1080p, AAC and MP3
# stereo, MP4/M4A/MP3 files, WebVTT subtitles, HLS with fMP4 segments).
BASELINE_CAPABILITIES = ClientCapabilities(
    containers=("mp4", "m4v", "m4a", "mp3"),
    video_codecs=(
        VideoCodecSupport(
            codec="h264",
            profiles=("constrained baseline", "baseline", "main", "high"),
            max_level=42,
            max_width=1920,
            max_height=1080,
            max_bit_depth=8,
        ),
    ),
    audio_codecs=(
        AudioCodecSupport(codec="aac", max_channels=2),
        AudioCodecSupport(codec="mp3", max_channels=2),
    ),
    subtitle_formats=("webvtt",),
)
