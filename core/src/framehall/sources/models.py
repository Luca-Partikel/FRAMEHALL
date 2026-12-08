"""Data that providers return: remote items, collections, formats, subtitles.

These are plain immutable values. Persistence (``source_items``,
``downloads``) and API schemas are separate and come with WP-S5 and WP-S9.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final
from urllib.parse import urlsplit

MAX_REMOTE_URL_LENGTH: Final = 2048
_LOCAL_LOCATOR: Final = re.compile(r"^local:[a-z0-9][a-z0-9_-]{0,39}(/[^\x00-\x1f\x7f]*)?$")


class RemoteItemKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"


ItemKind = RemoteItemKind


class CollectionKind(StrEnum):
    PLAYLIST = "playlist"
    CHANNEL = "channel"
    DIRECTORY = "directory"


class RemoteAvailability(StrEnum):
    """Whether the item can be played from the server's location right now."""

    AVAILABLE = "available"
    GEO_BLOCKED = "geo_blocked"
    UNAVAILABLE = "unavailable"  # removed, private, members-only, not yet published


Availability = RemoteAvailability


def check_remote_url(value: str, *, allow_local: bool = False) -> None:
    """Refuse URLs from providers that are not plain ``http``/``https`` links.

    Remote data ends up as links and images in clients, so ``javascript:``,
    ``data:`` and similar schemes, credentials, control and format characters
    are refused here (syntax only, no DNS). ``local:`` locators of the local
    directory provider are accepted where ``allow_local`` is set.
    """
    if allow_local and value.startswith("local:"):
        if not _LOCAL_LOCATOR.fullmatch(value) or not value.isprintable():
            msg = "invalid local locator"
            raise ValueError(msg)
        return
    # ``isprintable`` is false for control and format characters such as
    # U+202E (right-to-left override), which can disguise a link's text.
    if len(value) > MAX_REMOTE_URL_LENGTH or any(
        char.isspace() or not char.isprintable() for char in value
    ):
        msg = "invalid remote URL"
        raise ValueError(msg)
    try:
        parts = urlsplit(value)
    except ValueError:
        msg = "invalid remote URL"
        raise ValueError(msg) from None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        msg = "remote URLs must be http or https without credentials"
        raise ValueError(msg)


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

    def __post_init__(self) -> None:
        if self.url is not None:
            check_remote_url(self.url)


@dataclass(frozen=True, slots=True)
class Thumbnail:
    url: str
    width: int | None = None
    height: int | None = None

    def __post_init__(self) -> None:
        check_remote_url(self.url)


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
    size_bytes: int | None = None
    published_at: datetime | None = None
    available_from: datetime | None = None
    available_until: datetime | None = None
    availability: Availability = Availability.AVAILABLE
    drm_protected: bool = False
    license: LicenseInfo | None = None
    thumbnails: tuple[Thumbnail, ...] = field(default_factory=tuple)
    channel: str | None = None
    """The broadcaster, channel or uploader, as the provider names it."""
    series: str | None = None
    """The programme or series the item belongs to (MediathekView: topic)."""
    private_copy_eligible: bool = False
    """The provider allows this item as a private copy after the administrator's
    confirmation (``DownloadRules.private_copy``)."""

    def __post_init__(self) -> None:
        if not self.external_id:
            msg = "external_id must not be empty"
            raise ValueError(msg)
        check_remote_url(self.url, allow_local=True)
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
        check_remote_url(self.url, allow_local=True)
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
    truncated: bool = False
    """The provider stopped listing at a limit; entries beyond it are missing."""

    def __post_init__(self) -> None:
        check_remote_url(self.url, allow_local=True)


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


MAX_SEARCH_TEXT_LENGTH: Final = 200


class RemoteSearchOrder(StrEnum):
    NEWEST = "newest"
    OLDEST = "oldest"


SearchOrder = RemoteSearchOrder


def _check_search_text(name: str, value: str | None) -> None:
    if value is None:
        return
    if len(value) > MAX_SEARCH_TEXT_LENGTH or not value.isprintable():
        msg = f"{name} must be printable text of at most {MAX_SEARCH_TEXT_LENGTH} characters"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class SearchQuery:
    """A search at a provider; also the definition of a search subscription.

    All given conditions must match; text comparisons ignore case.

    - ``text``: words that must all occur in the title, series or description.
    - ``channel``, ``series``: exact names, for subscriptions to a programme.
    - ``include_future``: also items announced for later.
    """

    text: str = ""
    channel: str | None = None
    series: str | None = None
    min_duration_seconds: int | None = None
    max_duration_seconds: int | None = None
    include_future: bool = False
    order: SearchOrder = SearchOrder.NEWEST

    def __post_init__(self) -> None:
        _check_search_text("text", self.text)
        _check_search_text("channel", self.channel)
        _check_search_text("series", self.series)
        for value in (self.min_duration_seconds, self.max_duration_seconds):
            if value is not None and value < 0:
                msg = "durations must not be negative"
                raise ValueError(msg)
        if (
            self.min_duration_seconds is not None
            and self.max_duration_seconds is not None
            and self.min_duration_seconds > self.max_duration_seconds
        ):
            msg = "min_duration_seconds must not exceed max_duration_seconds"
            raise ValueError(msg)

    @property
    def is_empty(self) -> bool:
        return not (self.text.strip() or self.channel or self.series)


@dataclass(frozen=True, slots=True)
class SearchPage:
    """One page of search results, in the requested order."""

    provider_id: str
    items: tuple[RemoteItem, ...]
    next_cursor: str | None = None
    total: int | None = None
    """Number of matches, where the provider knows it."""
