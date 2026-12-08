"""Data that providers return: remote items, collections, formats, subtitles.

These are plain immutable values. Persistence (``source_items``,
``downloads``) and API schemas are separate and come with WP-S5 and WP-S9.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class ItemKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"


class CollectionKind(StrEnum):
    PLAYLIST = "playlist"
    CHANNEL = "channel"


class Availability(StrEnum):
    """Whether the item can be played from the server's location right now."""

    AVAILABLE = "available"
    GEO_BLOCKED = "geo_blocked"
    UNAVAILABLE = "unavailable"  # removed, private, members-only, not yet published


def _require_aware(name: str, value: datetime | None) -> None:
    if value is not None and value.utcoffset() is None:
        msg = f"{name} must be timezone-aware"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class LicenseInfo:
    """Licence of a remote item as published by the operator.

    ``spdx_id`` is set only when the licence is identified exactly, for
    example ``CC-BY-4.0``; download rules match on it, never on ``name``.
    """

    name: str
    spdx_id: str | None = None
    url: str | None = None
    attribution: str | None = None


@dataclass(frozen=True, slots=True)
class Thumbnail:
    url: str
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class RemoteItem:
    """A single playable item at a provider (a video, an episode, a file)."""

    provider_id: str
    external_id: str
    kind: ItemKind
    title: str
    url: str
    description: str | None = None
    duration_seconds: float | None = None
    published_at: datetime | None = None
    available_from: datetime | None = None
    available_until: datetime | None = None
    availability: Availability = Availability.AVAILABLE
    drm_protected: bool = False
    license: LicenseInfo | None = None
    thumbnails: tuple[Thumbnail, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.external_id:
            msg = "external_id must not be empty"
            raise ValueError(msg)
        _require_aware("published_at", self.published_at)
        _require_aware("available_from", self.available_from)
        _require_aware("available_until", self.available_until)
        if self.duration_seconds is not None and self.duration_seconds < 0:
            msg = "duration_seconds must not be negative"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class ItemReference:
    """An entry of a playlist or channel listing; resolve it for details."""

    external_id: str
    url: str
    title: str | None = None
    published_at: datetime | None = None

    def __post_init__(self) -> None:
        _require_aware("published_at", self.published_at)


@dataclass(frozen=True, slots=True)
class CollectionPage:
    """One page of a playlist or channel listing, in the provider's order."""

    provider_id: str
    external_id: str
    kind: CollectionKind
    title: str
    url: str
    entries: tuple[ItemReference, ...]
    next_cursor: str | None = None


@dataclass(frozen=True, slots=True)
class MediaFormat:
    """A downloadable or streamable rendition of an item."""

    format_id: str
    container: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    width: int | None = None
    height: int | None = None
    frame_rate: float | None = None
    bitrate_kbps: float | None = None
    filesize_bytes: int | None = None
    language: str | None = None


@dataclass(frozen=True, slots=True)
class SubtitleTrack:
    language: str
    format: str
    name: str | None = None
    automatic: bool = False
