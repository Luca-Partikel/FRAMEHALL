"""Errors raised by the media engine.

Every error carries a stable machine-readable ``code``. The API layer maps
these codes to problem-details responses; the message is written for
administrators and logs. ``detail`` holds tool output (for example the last
lines FFprobe wrote to stderr) and is meant for logs and diagnostics, not for
untrusted clients.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from framehall.media.decision import Reason


class MediaError(Exception):
    """Base class for all media engine errors."""

    code = "media_error"

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class MediaPathError(MediaError):
    """The path is not an allowed, existing regular file inside a library root."""

    code = "media_path_invalid"


class MediaFileNotFoundError(MediaPathError):
    """The file does not exist (or a path component is missing)."""

    code = "media_file_not_found"


class MediaToolError(MediaError):
    """FFmpeg or FFprobe could not be run or behaved unexpectedly."""

    code = "media_tool_error"


class MediaToolNotFoundError(MediaToolError):
    """The FFmpeg or FFprobe executable is missing or not executable."""

    code = "media_tool_not_found"


class MediaToolTimeoutError(MediaToolError):
    """The tool did not finish within its time limit and was stopped."""

    code = "media_tool_timeout"


class MediaToolOutputError(MediaToolError):
    """The tool produced output that is too large or cannot be parsed."""

    code = "media_tool_invalid_output"


class MediaProbeError(MediaError):
    """FFprobe could not read the file: it is corrupt, truncated or not media."""

    code = "media_unreadable"


class UnsupportedMediaError(MediaError):
    """The file was read but holds nothing FRAMEHALL can play."""

    code = "media_unsupported"


class PlaybackStreamNotFoundError(MediaError):
    """A requested audio or subtitle stream does not exist in the file."""

    code = "playback_stream_not_found"


class PlaybackNotPossibleError(MediaError):
    """No playback mode works for this client under the server's settings.

    ``reasons`` lists every obstacle found, so clients can explain the failure.
    """

    code = "playback_not_possible"

    def __init__(
        self, message: str, *, reasons: tuple[Reason, ...] = (), detail: str | None = None
    ) -> None:
        super().__init__(message, detail=detail)
        self.reasons = reasons


class MediaCommandError(MediaError):
    """An FFmpeg command was requested that does not fit the file or the decision."""

    code = "media_command_invalid"


class TranscodeError(MediaToolError):
    """FFmpeg ran but failed; ``detail`` holds its cleaned error output."""

    code = "media_transcode_failed"


class HardwareUnavailableError(MediaError):
    """Hardware encoding is required but cannot be used, and CPU fallback is off."""

    code = "media_hardware_unavailable"


class RangeNotSatisfiableError(MediaError):
    """The requested byte range lies outside the file (HTTP 416)."""

    code = "media_range_not_satisfiable"

    def __init__(self, message: str, *, size: int) -> None:
        super().__init__(message)
        self.size = size


class SegmentNotReadyError(MediaError):
    """A segment was not written in time, or the run that writes it has ended."""

    code = "media_segment_not_ready"
