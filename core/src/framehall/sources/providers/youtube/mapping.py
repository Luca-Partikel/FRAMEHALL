"""Turn yt-dlp info dictionaries into Source Manager models.

The info dictionary is remote data: every field is type-checked, text is
cleaned and limited, links pass ``check_remote_url`` and anything unexpected
is dropped instead of failing the whole item.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

from framehall.sources.models import (
    Availability,
    CollectionKind,
    CollectionPage,
    ItemKind,
    ItemReference,
    LicenseInfo,
    MediaFormat,
    RemoteItem,
    SubtitleTrack,
    Thumbnail,
    check_remote_url,
)
from framehall.sources.providers.youtube.links import VIDEO_ID, video_url

MAX_TITLE_LENGTH: Final = 500
MAX_DESCRIPTION_LENGTH: Final = 5000
MAX_NAME_LENGTH: Final = 200
MAX_THUMBNAILS: Final = 5
MAX_FORMATS: Final = 200
MAX_SUBTITLE_TRACKS: Final = 100
_UNAVAILABLE: Final = frozenset({"private", "premium_only", "subscriber_only", "needs_auth"})
_SUBTITLE_PREFERENCE: Final = ("vtt", "ttml", "srv3", "srt", "json3")
_LANGUAGE: Final = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")

type Info = Mapping[str, Any]


def clean_text(value: object, max_length: int, *, keep_newlines: bool = False) -> str:
    """Printable text only, whitespace collapsed, cut at ``max_length``."""
    if not isinstance(value, str):
        return ""
    if keep_newlines:
        lines = (
            " ".join("".join(c for c in line if c.isprintable()).split())
            for line in value.splitlines()
        )
        text = "\n".join(line for line in lines if line)
    else:
        text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return text[:max_length]


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value >= 0 and value == value and value != float("inf") else None


def _int(value: object) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number < 2**62 else None


def _timestamp(value: object) -> datetime | None:
    seconds = _int(value)
    if seconds is None:
        return None
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _date(value: object) -> datetime | None:
    """yt-dlp's ``YYYYMMDD`` dates, as midnight UTC."""
    if not isinstance(value, str) or len(value) != 8 or not value.isascii() or not value.isdigit():
        return None
    try:
        return datetime.strptime(value, "%Y%m%d").replace(tzinfo=UTC)
    except ValueError:
        return None


def _link(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        check_remote_url(value)
    except ValueError:
        return None
    return value


def video_id(info: Info) -> str | None:
    value = info.get("id")
    return value if isinstance(value, str) and VIDEO_ID.fullmatch(value) else None


def _thumbnails(info: Info) -> tuple[Thumbnail, ...]:
    raw = info.get("thumbnails")
    candidates: list[Thumbnail] = []
    if isinstance(raw, list):
        for entry in raw[:100]:
            if not isinstance(entry, Mapping) or (url := _link(entry.get("url"))) is None:
                continue
            candidates.append(
                Thumbnail(url=url, width=_int(entry.get("width")), height=_int(entry.get("height")))
            )
    elif (url := _link(info.get("thumbnail"))) is not None:
        candidates.append(Thumbnail(url=url))
    candidates.sort(key=lambda thumb: (thumb.width or 0) * (thumb.height or 0), reverse=True)
    return tuple(candidates[:MAX_THUMBNAILS])


def _license(info: Info) -> LicenseInfo | None:
    name = clean_text(info.get("license"), MAX_NAME_LENGTH)
    # YouTube names the licence in words; it is not mapped to an SPDX id, so
    # it never counts as an open licence in the download decision.
    return LicenseInfo(name=name) if name else None


def _published(info: Info) -> datetime | None:
    return _timestamp(info.get("timestamp")) or _date(info.get("upload_date"))


def _availability(info: Info) -> tuple[Availability, datetime | None]:
    availability = info.get("availability")
    live_status = info.get("live_status")
    if availability in _UNAVAILABLE:
        return Availability.UNAVAILABLE, None
    if live_status == "is_upcoming":
        return Availability.AVAILABLE, _timestamp(info.get("release_timestamp"))
    return Availability.AVAILABLE, None


def is_live(info: Info) -> bool:
    return info.get("live_status") in {"is_live", "is_upcoming", "post_live"} or (
        info.get("is_live") is True
    )


def _formats(info: Info) -> list[Mapping[str, Any]]:
    raw = info.get("formats")
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw[: MAX_FORMATS * 2] if isinstance(entry, Mapping)]


def _is_storyboard(entry: Mapping[str, Any]) -> bool:
    return entry.get("ext") == "mhtml" or str(entry.get("format_id", "")).startswith("sb")


def drm_protected(info: Info) -> bool:
    """Every real format is DRM-protected (yt-dlp marks them with ``has_drm``)."""
    formats = [entry for entry in _formats(info) if not _is_storyboard(entry)]
    return bool(formats) and all(entry.get("has_drm") is True for entry in formats)


def item_from_info(provider_id: str, info: Info) -> RemoteItem:
    """A video item. Raises ``ValueError`` when the info has no usable video id."""
    identifier = video_id(info)
    if identifier is None:
        msg = "the extractor returned no valid video id"
        raise ValueError(msg)
    availability, available_from = _availability(info)
    duration = _number(info.get("duration"))
    return RemoteItem(
        provider_id=provider_id,
        external_id=identifier,
        kind=ItemKind.VIDEO,
        title=clean_text(info.get("title"), MAX_TITLE_LENGTH) or identifier,
        url=video_url(identifier),
        description=clean_text(info.get("description"), MAX_DESCRIPTION_LENGTH, keep_newlines=True)
        or None,
        duration_seconds=duration,
        size_bytes=_int(info.get("filesize")) or _int(info.get("filesize_approx")),
        published_at=_published(info),
        available_from=available_from,
        availability=availability,
        drm_protected=drm_protected(info),
        license=_license(info),
        thumbnails=_thumbnails(info),
        channel=clean_text(info.get("channel") or info.get("uploader"), MAX_NAME_LENGTH) or None,
    )


def _reference(entry: Mapping[str, Any]) -> ItemReference | None:
    identifier = video_id(entry)
    if identifier is None:
        return None
    return ItemReference(
        external_id=identifier,
        url=video_url(identifier),
        title=clean_text(entry.get("title"), MAX_TITLE_LENGTH) or None,
        published_at=_published(entry),
    )


def page_from_info(
    provider_id: str,
    info: Info,
    *,
    kind: CollectionKind,
    url: str,
    start: int,
    page_size: int,
) -> CollectionPage:
    """One page of a flat playlist or channel listing.

    ``start`` is the 1-based position of the first requested entry; the
    listing was extracted for ``start`` to ``start + page_size``, one more
    than a page, to learn whether another page follows.
    """
    raw_entries = info.get("entries")
    entries: list[Mapping[str, Any]] = []
    if isinstance(raw_entries, list | tuple):
        entries = [entry for entry in raw_entries if isinstance(entry, Mapping)]
    references = [
        reference
        for reference in (_reference(entry) for entry in entries[:page_size])
        if reference is not None
    ]
    more = len(entries) > page_size
    external_id = info.get("id")
    return CollectionPage(
        provider_id=provider_id,
        external_id=external_id if isinstance(external_id, str) else "",
        kind=kind,
        title=clean_text(info.get("title"), MAX_TITLE_LENGTH),
        url=url,
        entries=tuple(references),
        next_cursor=str(start + page_size) if more else None,
    )


def formats_from_info(info: Info) -> list[MediaFormat]:
    formats: list[MediaFormat] = []
    for entry in _formats(info):
        if _is_storyboard(entry) or entry.get("has_drm") is True:
            continue
        format_id = clean_text(entry.get("format_id"), 40)
        if not format_id:
            continue
        vcodec = clean_text(entry.get("vcodec"), 40)
        acodec = clean_text(entry.get("acodec"), 40)
        language = clean_text(entry.get("language"), 20)
        formats.append(
            MediaFormat(
                format_id=format_id,
                container=clean_text(entry.get("ext"), 10) or None,
                video_codec=vcodec if vcodec and vcodec != "none" else None,
                audio_codec=acodec if acodec and acodec != "none" else None,
                width=_int(entry.get("width")),
                height=_int(entry.get("height")),
                frame_rate=_number(entry.get("fps")),
                bitrate_kbps=_number(entry.get("tbr")),
                filesize_bytes=_int(entry.get("filesize")) or _int(entry.get("filesize_approx")),
                language=language if language and set(language) <= _LANGUAGE else None,
            )
        )
        if len(formats) >= MAX_FORMATS:
            break
    return formats


def _best_subtitle(tracks: object) -> tuple[str, str | None] | None:
    if not isinstance(tracks, Sequence) or isinstance(tracks, str):
        return None
    by_ext: dict[str, str | None] = {}
    for track in tracks:
        if isinstance(track, Mapping) and isinstance(track.get("ext"), str):
            by_ext.setdefault(track["ext"], clean_text(track.get("name"), MAX_NAME_LENGTH) or None)
    for ext in _SUBTITLE_PREFERENCE:
        if ext in by_ext:
            return ext, by_ext[ext]
    return None


def subtitles_from_info(info: Info) -> list[SubtitleTrack]:
    """Uploaded subtitles, plus automatic captions in the video's own language.

    YouTube offers automatic translations into about a hundred languages;
    those are left out.
    """
    tracks: list[SubtitleTrack] = []
    original = info.get("language") if isinstance(info.get("language"), str) else None
    for key, automatic in (("subtitles", False), ("automatic_captions", True)):
        raw = info.get(key)
        if not isinstance(raw, Mapping):
            continue
        for language, entries in raw.items():
            if not isinstance(language, str) or not language or not set(language) <= _LANGUAGE:
                continue
            if language == "live_chat" or len(language) > 20:
                continue
            if automatic and not (language == original or language.endswith("-orig")):
                continue
            best = _best_subtitle(entries)
            if best is None:
                continue
            tracks.append(
                SubtitleTrack(language=language, format=best[0], name=best[1], automatic=automatic)
            )
            if len(tracks) >= MAX_SUBTITLE_TRACKS:
                return tracks
    return tracks
