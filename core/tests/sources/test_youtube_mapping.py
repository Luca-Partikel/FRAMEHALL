"""YouTube links and the mapping of yt-dlp info dictionaries to models."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from framehall.sources import Availability, CollectionKind, UrlPolicy, validate_url
from framehall.sources.providers.youtube.links import LinkKind, parse_link
from framehall.sources.providers.youtube.mapping import (
    MAX_TITLE_LENGTH,
    drm_protected,
    formats_from_info,
    is_live,
    item_from_info,
    page_from_info,
    subtitles_from_info,
)
from tests.sources.youtube_data import CHANNEL_ID, VIDEO_ID, listing, video

POLICY = UrlPolicy(schemes=frozenset({"https", "http"}), ports=frozenset({80, 443}))


def link(raw: str) -> tuple[LinkKind, str, str] | None:
    parsed = parse_link(validate_url(raw, POLICY))
    return None if parsed is None else (parsed.kind, parsed.key, parsed.canonical_url)


@pytest.mark.parametrize(
    ("raw", "kind", "canonical"),
    [
        (f"https://www.youtube.com/watch?v={VIDEO_ID}", LinkKind.VIDEO, None),
        (f"https://youtube.com/watch?v={VIDEO_ID}&t=42s&list=PLabcdefgh", LinkKind.VIDEO, None),
        (f"http://m.youtube.com/watch?v={VIDEO_ID}", LinkKind.VIDEO, None),
        (f"https://music.youtube.com/watch?v={VIDEO_ID}", LinkKind.VIDEO, None),
        (f"https://youtu.be/{VIDEO_ID}?si=tracking", LinkKind.VIDEO, None),
        (f"https://www.youtube.com/shorts/{VIDEO_ID}", LinkKind.VIDEO, None),
        (f"https://www.youtube.com/live/{VIDEO_ID}", LinkKind.VIDEO, None),
        (f"https://www.youtube-nocookie.com/embed/{VIDEO_ID}", LinkKind.VIDEO, None),
        (
            "https://www.youtube.com/playlist?list=PLabcdefgh12345",
            LinkKind.PLAYLIST,
            "https://www.youtube.com/playlist?list=PLabcdefgh12345",
        ),
        (
            f"https://www.youtube.com/channel/{CHANNEL_ID}",
            LinkKind.CHANNEL,
            f"https://www.youtube.com/channel/{CHANNEL_ID}/videos",
        ),
        (
            f"https://www.youtube.com/channel/{CHANNEL_ID}/streams",
            LinkKind.CHANNEL,
            f"https://www.youtube.com/channel/{CHANNEL_ID}/streams",
        ),
        (
            "https://www.youtube.com/@BlenderStudio/featured",
            LinkKind.CHANNEL,
            "https://www.youtube.com/@BlenderStudio/videos",
        ),
        (
            "https://www.youtube.com/c/BlenderFoundation",
            LinkKind.CHANNEL,
            "https://www.youtube.com/c/BlenderFoundation/videos",
        ),
        (
            "https://www.youtube.com/user/BlenderFoundation/videos",
            LinkKind.CHANNEL,
            "https://www.youtube.com/user/BlenderFoundation/videos",
        ),
    ],
)
def test_links_are_recognised_and_rebuilt(raw: str, kind: LinkKind, canonical: str | None) -> None:
    result = link(raw)
    assert result is not None
    assert result[0] is kind
    expected = canonical or f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert result[2] == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.youtube.com/",
        "https://www.youtube.com/watch?v=short",
        f"https://www.youtube.com/watch?v={VIDEO_ID}x",
        f"https://www.youtube.com/watch?v={VIDEO_ID}&v=other123456",  # two video ids
        "https://www.youtube.com/watch?v=../../etc/x",
        "https://www.youtube.com/playlist?list=notaplaylist",
        "https://www.youtube.com/playlist?list=PL%2F..%2Fx",
        f"https://www.youtube.com/channel/{CHANNEL_ID}/community",
        f"https://www.youtube.com/channel/{CHANNEL_ID}/videos/extra",
        "https://www.youtube.com/@a",
        "https://www.youtube.com/feed/subscriptions",
        "https://www.youtube.com/results?search_query=x",
        "https://www.youtube.com/redirect?q=http://169.254.169.254/",
        f"https://youtu.be/{VIDEO_ID}/extra",
        f"https://www.youtube-nocookie.com/watch?v={VIDEO_ID}",
        f"https://evil-youtube.com/watch?v={VIDEO_ID}",
        f"https://youtube.com.evil.example/watch?v={VIDEO_ID}",
        "https://accounts.youtube.com/watch?v=BaW_jenozKc",
    ],
)
def test_other_links_are_not_recognised(raw: str) -> None:
    assert link(raw) is None


def test_video_items() -> None:
    item = item_from_info("youtube", video())
    assert item.external_id == VIDEO_ID
    assert item.url == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert item.title == "Test video evil with control characters"
    assert item.description == "First line.\nSecond line with a link https://example.org/"
    assert item.channel == "Test Channel"
    assert item.duration_seconds == 10
    assert item.published_at == datetime(2012, 10, 2, 10, 0, tzinfo=UTC)
    assert item.availability is Availability.AVAILABLE
    assert not item.drm_protected
    assert item.license is not None
    assert item.license.spdx_id is None  # words only, never an open licence for downloads
    assert [thumb.url.rsplit("/", 1)[1] for thumb in item.thumbnails] == [
        "hqdefault.jpg",
        "default.jpg",
        "maxresdefault.jpg",
    ]


def test_item_fields_are_checked() -> None:
    info = video(
        title="x" * 10_000,
        duration=-5,
        timestamp="yesterday",
        upload_date="20250230",
        thumbnails="not a list",
        thumbnail="data:image/png;base64,AAAA",
        channel=["not", "text"],
        uploader=None,
        license=None,
    )
    item = item_from_info("youtube", info)
    assert len(item.title) == MAX_TITLE_LENGTH
    assert item.duration_seconds is None
    assert item.published_at is None
    assert item.thumbnails == ()
    assert item.channel is None
    assert item.license is None


@pytest.mark.parametrize("bad_id", [None, "", "short", "../../../etc", "BaW_jenozKc\n", 42])
def test_items_need_a_valid_video_id(bad_id: Any) -> None:
    with pytest.raises(ValueError, match="no valid video id"):
        item_from_info("youtube", video(id=bad_id))


@pytest.mark.parametrize(
    ("changes", "availability"),
    [
        ({"availability": "private"}, Availability.UNAVAILABLE),
        ({"availability": "subscriber_only"}, Availability.UNAVAILABLE),
        ({"availability": "needs_auth"}, Availability.UNAVAILABLE),
        ({"availability": "premium_only"}, Availability.UNAVAILABLE),
        ({"availability": "unlisted"}, Availability.AVAILABLE),
        ({"availability": None}, Availability.AVAILABLE),
    ],
)
def test_availability(changes: dict[str, Any], availability: Availability) -> None:
    assert item_from_info("youtube", video(**changes)).availability is availability


def test_premieres_carry_their_start() -> None:
    info = video(live_status="is_upcoming", release_timestamp=1796674500)
    item = item_from_info("youtube", info)
    assert item.available_from == datetime.fromtimestamp(1796674500, UTC)
    assert is_live(info)
    assert is_live(video(live_status="is_live"))
    assert is_live(video(is_live=True, live_status=None))
    assert not is_live(video(live_status="was_live"))


def test_drm_only_when_every_format_has_it() -> None:
    assert not drm_protected(video())
    protected = video(
        formats=[{"format_id": "1", "has_drm": True}, {"format_id": "sb0", "ext": "mhtml"}]
    )
    assert drm_protected(protected)
    assert item_from_info("youtube", protected).drm_protected
    assert not drm_protected(video(formats=[]))


def test_formats() -> None:
    formats = formats_from_info(video())
    assert [fmt.format_id for fmt in formats] == ["18", "137", "140"]  # no storyboard, no DRM
    combined, video_only, audio_only = formats
    assert (combined.video_codec, combined.audio_codec) == ("avc1.42001E", "mp4a.40.2")
    assert (combined.width, combined.height, combined.frame_rate) == (640, 360, 25.0)
    assert combined.filesize_bytes == 712345
    assert video_only.audio_codec is None
    assert video_only.filesize_bytes == 5_600_000
    assert audio_only.video_codec is None
    assert audio_only.language == "en"
    assert formats_from_info(video(formats="nonsense")) == []
    assert (
        formats_from_info(video(formats=[{"format_id": ""}, "x", {"format_id": "1", "fps": "60"}]))[
            0
        ].frame_rate
        is None
    )


def test_subtitles() -> None:
    tracks = subtitles_from_info(video())
    assert [(track.language, track.format, track.automatic) for track in tracks] == [
        ("en", "vtt", False),
        ("en-orig", "vtt", True),
        ("en", "vtt", True),
    ]
    assert tracks[0].name == "English"
    assert subtitles_from_info(video(subtitles=None, automatic_captions=[])) == []


def test_listing_pages() -> None:
    url = "https://www.youtube.com/playlist?list=PLabcdefgh12345"
    first = page_from_info(
        "youtube",
        listing("PLabcdefgh12345", "My list", 1, 4),
        kind=CollectionKind.PLAYLIST,
        url=url,
        start=1,
        page_size=3,
    )
    assert [entry.external_id for entry in first.entries] == [
        "vid00000001",
        "vid00000002",
        "vid00000003",
    ]
    assert first.entries[0].url == "https://www.youtube.com/watch?v=vid00000001"
    assert first.next_cursor == "4"
    assert first.title == "My list"
    last = page_from_info(
        "youtube",
        listing("PLabcdefgh12345", "My list", 7, 10),
        kind=CollectionKind.PLAYLIST,
        url=url,
        start=7,
        page_size=3,
    )
    assert [entry.external_id for entry in last.entries] == ["vid00000007"]
    assert last.next_cursor is None


def test_listing_entries_are_checked() -> None:
    info = {
        "id": "PLabcdefgh12345",
        "title": "x",
        "entries": [
            {"id": "../../etc/pw", "title": "bad"},
            {"id": "vid00000001", "title": "ok", "url": "javascript:alert(1)"},
            "not a dict",
        ],
    }
    page = page_from_info(
        "youtube",
        info,
        kind=CollectionKind.PLAYLIST,
        url="https://www.youtube.com/playlist?list=PLabcdefgh12345",
        start=1,
        page_size=50,
    )
    assert [(entry.external_id, entry.url) for entry in page.entries] == [
        ("vid00000001", "https://www.youtube.com/watch?v=vid00000001")
    ]
