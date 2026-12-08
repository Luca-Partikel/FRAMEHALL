"""FRAMEHALL markers: intro, recap, credits and preview ranges for skip buttons.

Markers come from three places, in this order of preference:

1. Named chapters in the file (:func:`markers_from_chapters`).
2. Audio fingerprints shared by the episodes of a season
   (:func:`fingerprint_episode` in the worker, then :func:`detect_season`).
3. Ranges an administrator set (``MarkerSource.MANUAL``), which Backend stores
   and which always win.

The package is a library: Backend's jobs call it with paths from
``framehall.media.resolve_media_file`` and store the results. FFmpeg runs only
in the worker. Nothing leaves the server.
"""

from framehall.markers.chapters import classify_chapter, markers_from_chapters
from framehall.markers.compare import SharedSegment, find_shared_segment
from framehall.markers.detect import (
    DEFAULT_SETTINGS,
    DetectionSettings,
    EpisodeAudio,
    combine_markers,
    detect_season,
    fingerprint_episode,
)
from framehall.markers.fingerprint import (
    SECONDS_PER_POINT,
    Fingerprint,
    FingerprintError,
    audio_fingerprint,
    credits_window,
    fingerprint_command,
    intro_window,
    parse_raw_fingerprint,
)
from framehall.markers.models import DETECTOR_VERSION, Marker, MarkerKind, MarkerSource

__all__ = [
    "DEFAULT_SETTINGS",
    "DETECTOR_VERSION",
    "SECONDS_PER_POINT",
    "DetectionSettings",
    "EpisodeAudio",
    "Fingerprint",
    "FingerprintError",
    "Marker",
    "MarkerKind",
    "MarkerSource",
    "SharedSegment",
    "audio_fingerprint",
    "classify_chapter",
    "combine_markers",
    "credits_window",
    "detect_season",
    "find_shared_segment",
    "fingerprint_command",
    "fingerprint_episode",
    "intro_window",
    "markers_from_chapters",
    "parse_raw_fingerprint",
]
