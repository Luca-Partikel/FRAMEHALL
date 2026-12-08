"""yt-dlp info dictionaries for the YouTube provider tests.

Shaped like yt-dlp 2026.12.6 output (``extract_info`` without processing for
videos, flat extraction for playlists and channel tabs): the field names and
value types follow yt-dlp's documented info dictionary and its YouTube
extractor tests. They are written by hand because the development
environment cannot reach YouTube; values are illustrative.
"""

from __future__ import annotations

import copy
from typing import Any

VIDEO_ID = "BaW_jenozKc"
CHANNEL_ID = "UCLqxVugv74EIW3VWh2NOa3Q"

VIDEO: dict[str, Any] = {
    "id": VIDEO_ID,
    "title": "Test video ‮evil‬ with\ncontrol characters",
    "description": "First line.\n\nSecond line with a link https://example.org/\x07",
    "channel": "Test Channel",
    "channel_id": CHANNEL_ID,
    "uploader": "Test Channel",
    "upload_date": "20121002",
    "timestamp": 1349172000,
    "duration": 10,
    "availability": "public",
    "live_status": "not_live",
    "license": "Creative Commons Attribution license (reuse allowed)",
    "language": "en",
    "age_limit": 0,
    "webpage_url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
    "thumbnails": [
        {
            "id": "0",
            "url": f"https://i.ytimg.com/vi/{VIDEO_ID}/default.jpg",
            "width": 120,
            "height": 90,
        },
        {
            "id": "1",
            "url": f"https://i.ytimg.com/vi/{VIDEO_ID}/hqdefault.jpg",
            "width": 480,
            "height": 360,
        },
        {"id": "2", "url": "javascript:alert(1)", "width": 9999, "height": 9999},
        {"id": "3", "url": f"https://i.ytimg.com/vi/{VIDEO_ID}/maxresdefault.jpg"},
    ],
    "formats": [
        {
            "format_id": "sb0",
            "ext": "mhtml",
            "protocol": "mhtml",
            "vcodec": "none",
            "acodec": "none",
        },
        {
            "format_id": "18",
            "ext": "mp4",
            "protocol": "https",
            "vcodec": "avc1.42001E",
            "acodec": "mp4a.40.2",
            "width": 640,
            "height": 360,
            "fps": 25,
            "tbr": 500.5,
            "filesize": 712345,
        },
        {
            "format_id": "137",
            "ext": "mp4",
            "protocol": "https",
            "vcodec": "avc1.640028",
            "acodec": "none",
            "width": 1920,
            "height": 1080,
            "fps": 25,
            "tbr": 4500,
            "filesize_approx": 5_600_000,
        },
        {
            "format_id": "140",
            "ext": "m4a",
            "protocol": "https",
            "vcodec": "none",
            "acodec": "mp4a.40.2",
            "tbr": 129.5,
            "language": "en",
        },
        {
            "format_id": "drm-1",
            "ext": "mp4",
            "protocol": "https",
            "vcodec": "avc1",
            "acodec": "none",
            "height": 2160,
            "has_drm": True,
        },
    ],
    "subtitles": {
        "en": [
            {"ext": "json3", "url": "https://www.youtube.com/api/timedtext?fmt=json3"},
            {"ext": "srv3", "url": "https://www.youtube.com/api/timedtext?fmt=srv3"},
            {
                "ext": "vtt",
                "url": "https://www.youtube.com/api/timedtext?fmt=vtt",
                "name": "English",
            },
        ],
        "live_chat": [{"ext": "json", "url": "https://www.youtube.com/live_chat"}],
        "de‮": [{"ext": "vtt", "url": "https://www.youtube.com/api/timedtext"}],
    },
    "automatic_captions": {
        "en-orig": [{"ext": "vtt", "url": "https://www.youtube.com/api/timedtext?asr=1"}],
        "en": [{"ext": "vtt", "url": "https://www.youtube.com/api/timedtext?asr=1&lang=en"}],
        "de": [{"ext": "vtt", "url": "https://www.youtube.com/api/timedtext?tlang=de"}],
    },
}


def video(**changes: Any) -> dict[str, Any]:
    info = copy.deepcopy(VIDEO)
    info.update(changes)
    return info


def entry(video_id: str, title: str, *, timestamp: int | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "_type": "url",
        "ie_key": "Youtube",
        "id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "title": title,
        "duration": 60,
    }
    if timestamp is not None:
        result["timestamp"] = timestamp
    return result


ENTRY_IDS = [f"vid{index:08d}" for index in range(1, 8)]


def listing(playlist_id: str, title: str, start: int, end: int) -> dict[str, Any]:
    """A flat listing of positions ``start`` to ``end`` (1-based) of a seven-video list."""
    selected = ENTRY_IDS[start - 1 : end]
    return {
        "_type": "playlist",
        "id": playlist_id,
        "title": title,
        "playlist_count": len(ENTRY_IDS),
        "entries": [entry(video_id, f"Video {video_id}") for video_id in selected],
    }
