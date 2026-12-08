"""FRAMEHALL Media Engine: analysis, playback decisions, streaming and transcoding.

Public interface for other modules (see ``docs/ARCHITECTURE.md`` §4). Import
from here, not from the submodules.
"""

from framehall.media.analysis import (
    DEFAULT_PROBE_TIMEOUT,
    analyze_file,
    container_name,
    parse_probe_output,
)
from framehall.media.errors import (
    MediaError,
    MediaFileNotFoundError,
    MediaPathError,
    MediaProbeError,
    MediaToolError,
    MediaToolNotFoundError,
    MediaToolOutputError,
    MediaToolTimeoutError,
    UnsupportedMediaError,
)
from framehall.media.languages import normalize_language
from framehall.media.models import (
    ANALYSIS_VERSION,
    AudioStream,
    Chapter,
    ContentLightLevel,
    Disposition,
    DolbyVision,
    FrameRate,
    HdrFormat,
    MasteringDisplay,
    MediaAnalysis,
    MediaKind,
    OtherStream,
    SubtitleStream,
    VideoStream,
)
from framehall.media.paths import resolve_media_file
from framehall.media.tools import MediaTools, tool_version

__all__ = [
    "ANALYSIS_VERSION",
    "DEFAULT_PROBE_TIMEOUT",
    "AudioStream",
    "Chapter",
    "ContentLightLevel",
    "Disposition",
    "DolbyVision",
    "FrameRate",
    "HdrFormat",
    "MasteringDisplay",
    "MediaAnalysis",
    "MediaError",
    "MediaFileNotFoundError",
    "MediaKind",
    "MediaPathError",
    "MediaProbeError",
    "MediaToolError",
    "MediaToolNotFoundError",
    "MediaToolOutputError",
    "MediaToolTimeoutError",
    "MediaTools",
    "OtherStream",
    "SubtitleStream",
    "UnsupportedMediaError",
    "VideoStream",
    "analyze_file",
    "container_name",
    "normalize_language",
    "parse_probe_output",
    "resolve_media_file",
    "tool_version",
]
