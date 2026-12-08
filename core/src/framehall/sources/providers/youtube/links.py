"""Recognise YouTube links and rebuild them in canonical form.

yt-dlp only ever receives URLs built here from validated ids, never the
text a user submitted, so query parameters, fragments and lookalike paths
cannot steer the extractor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final
from urllib.parse import parse_qs

from framehall.sources.urls import ValidatedUrl

VIDEO_ID: Final = re.compile(r"[A-Za-z0-9_-]{11}", re.ASCII)
PLAYLIST_ID: Final = re.compile(r"(?:PL|UU|OL|FL|LL|RD|UL|PU|EL|SP)[A-Za-z0-9_-]{8,62}", re.ASCII)
CHANNEL_ID: Final = re.compile(r"UC[A-Za-z0-9_-]{22}", re.ASCII)
HANDLE: Final = re.compile(r"@[A-Za-z0-9._-]{3,30}", re.ASCII)
LEGACY_NAME: Final = re.compile(r"[A-Za-z0-9._-]{1,100}", re.ASCII)

WATCH_HOSTS: Final = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
)
SHORT_HOST: Final = "youtu.be"
EMBED_HOSTS: Final = frozenset({"youtube-nocookie.com", "www.youtube-nocookie.com"})
CHANNEL_TABS: Final = frozenset({"videos", "shorts", "streams"})
_RESERVED_FIRST_SEGMENTS: Final = frozenset(
    {"watch", "playlist", "shorts", "live", "embed", "channel", "c", "user", "feed", "results"}
)


class LinkKind(StrEnum):
    VIDEO = "video"
    PLAYLIST = "playlist"
    CHANNEL = "channel"


@dataclass(frozen=True, slots=True)
class YouTubeLink:
    kind: LinkKind
    key: str
    """Video id, playlist id, channel id (``UC...``), handle (``@name``) or legacy path."""
    tab: str = "videos"

    @property
    def canonical_url(self) -> str:
        if self.kind is LinkKind.VIDEO:
            return f"https://www.youtube.com/watch?v={self.key}"
        if self.kind is LinkKind.PLAYLIST:
            return f"https://www.youtube.com/playlist?list={self.key}"
        if self.key.startswith("UC"):
            base = f"https://www.youtube.com/channel/{self.key}"
        elif self.key.startswith("@"):
            base = f"https://www.youtube.com/{self.key}"
        else:
            base = f"https://www.youtube.com/{self.key}"
        return f"{base}/{self.tab}"


def video_url(video_id: str) -> str:
    return YouTubeLink(LinkKind.VIDEO, video_id).canonical_url


def _single(query: str, name: str) -> str | None:
    values = parse_qs(query, keep_blank_values=False).get(name)
    return values[0] if values and len(values) == 1 else None


def _video(candidate: str | None) -> YouTubeLink | None:
    if candidate is not None and VIDEO_ID.fullmatch(candidate):
        return YouTubeLink(LinkKind.VIDEO, candidate)
    return None


def _channel(segments: list[str]) -> YouTubeLink | None:
    first = segments[0]
    rest = segments[1:]
    if first == "channel" and rest and CHANNEL_ID.fullmatch(rest[0]):
        key, rest = rest[0], rest[1:]
    elif first in {"c", "user"} and rest and LEGACY_NAME.fullmatch(rest[0]):
        key, rest = f"{first}/{rest[0]}", rest[1:]
    elif HANDLE.fullmatch(first):
        key = first
    else:
        return None
    if not rest:
        return YouTubeLink(LinkKind.CHANNEL, key)
    if len(rest) == 1 and rest[0] in CHANNEL_TABS:
        return YouTubeLink(LinkKind.CHANNEL, key, tab=rest[0])
    if len(rest) == 1 and rest[0] in {"featured", "home"}:
        return YouTubeLink(LinkKind.CHANNEL, key)
    return None


def parse_link(url: ValidatedUrl) -> YouTubeLink | None:
    """The video, playlist or channel ``url`` points to, or ``None``."""
    host = url.host
    segments = [segment for segment in url.path.split("/") if segment]
    if host == SHORT_HOST:
        return _video(segments[0]) if len(segments) == 1 else None
    if host in EMBED_HOSTS:
        if len(segments) == 2 and segments[0] == "embed":
            return _video(segments[1])
        return None
    if host not in WATCH_HOSTS or not segments:
        return None
    first = segments[0]
    if first == "watch" and len(segments) == 1:
        # A watch link inside a playlist still means the single video.
        return _video(_single(url.query, "v"))
    if first == "playlist" and len(segments) == 1:
        playlist = _single(url.query, "list")
        if playlist is not None and PLAYLIST_ID.fullmatch(playlist):
            return YouTubeLink(LinkKind.PLAYLIST, playlist)
        return None
    if first in {"shorts", "live", "embed"} and len(segments) == 2:
        return _video(segments[1])
    if first in _RESERVED_FIRST_SEGMENTS - {"channel", "c", "user"}:
        return None
    return _channel(segments)
