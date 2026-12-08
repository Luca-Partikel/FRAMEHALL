"""Which files and content types the Source Manager treats as media."""

from __future__ import annotations

from typing import Final

from framehall.sources.models import ItemKind

VIDEO_EXTENSIONS: Final = frozenset(
    {"mkv", "mp4", "m4v", "mov", "webm", "avi", "ts", "m2ts", "mts", "mpg", "mpeg", "wmv", "ogv"}
)
AUDIO_EXTENSIONS: Final = frozenset(
    {"mp3", "flac", "m4a", "m4b", "aac", "ogg", "oga", "opus", "wav", "wma", "aiff", "aif", "alac"}
)
# Generic types servers send for files; the file extension then decides.
GENERIC_CONTENT_TYPES: Final = frozenset(
    {"application/octet-stream", "binary/octet-stream", "application/x-download"}
)
_CONTENT_TYPES: Final = {
    "application/ogg": ItemKind.AUDIO,
    "application/mp4": ItemKind.VIDEO,
    "application/x-matroska": ItemKind.VIDEO,
    "application/vnd.apple.mpegurl": None,
    "application/x-mpegurl": None,
}


def kind_for_extension(name: str) -> ItemKind | None:
    _, dot, extension = name.rpartition(".")
    if not dot:
        return None
    extension = extension.lower()
    if extension in VIDEO_EXTENSIONS:
        return ItemKind.VIDEO
    if extension in AUDIO_EXTENSIONS:
        return ItemKind.AUDIO
    return None


def kind_for_content_type(content_type: str, filename: str) -> ItemKind | None:
    """Media kind for a response, or ``None`` when it is not a media file.

    Playlists (HLS manifests) are not files and are refused here.
    """
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type.startswith("video/"):
        return ItemKind.VIDEO
    if media_type.startswith("audio/"):
        return None if "mpegurl" in media_type else ItemKind.AUDIO
    if media_type in _CONTENT_TYPES:
        return _CONTENT_TYPES[media_type]
    if media_type in GENERIC_CONTENT_TYPES or not media_type:
        return kind_for_extension(filename)
    return None
