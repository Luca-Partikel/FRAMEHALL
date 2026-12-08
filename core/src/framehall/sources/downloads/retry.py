"""Which failed download attempts are tried again, and when.

``classify`` turns an exception from a provider's ``download`` into a
``DownloadFailure`` with stable codes: the error's ``code`` and a detail
``reason``. Only failures that may go away on their own (connection
problems, timeouts, overloaded servers, a provider that is not ready yet)
are retried; refusals (permissions, unsafe URLs, unavailable items, files
that are too large or not media) are final. Unknown exceptions are final
too, so that a bug does not run five times.
"""

from __future__ import annotations

import errno
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from framehall.sources.errors import (
    DownloadAbortedError,
    ItemUnavailableError,
    ProviderNotReadyError,
    SourceError,
    UrlRejectedError,
)
from framehall.sources.http import FetchError, FetchFailure
from framehall.sources.paths import PathRejectedError

RETRYABLE_HTTP_STATUS: Final = frozenset({408, 425, 429, 500, 502, 503, 504})
_TRANSIENT_FETCH: Final = frozenset({FetchFailure.CONNECTION, FetchFailure.TIMEOUT})
_STORAGE_FULL: Final = frozenset({errno.ENOSPC, errno.EDQUOT})
_NOT_WRITABLE: Final = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})


@dataclass(frozen=True, slots=True)
class DownloadFailure:
    """Why an attempt failed, without URLs, paths or messages from remote servers.

    ``code`` is the error's stable code (``fetch_failed``, ``url_rejected``,
    ``storage_full``, ...); ``reason`` the detail (``timeout``, ``http_503``,
    ``geo_blocked``, ...) where there is one.
    """

    code: str
    reason: str | None
    retryable: bool


INTERRUPTED: Final = DownloadFailure(code="download_interrupted", reason=None, retryable=True)
"""The worker stopped during the attempt (restart, crash, lost lease)."""


def classify(error: BaseException) -> DownloadFailure:
    """The failure an exception stands for, and whether it is worth retrying."""
    if isinstance(error, FetchError):
        return _fetch_failure(error)
    if isinstance(error, DownloadAbortedError):
        # A server that is too slow may be faster later; the time limit is final.
        return DownloadFailure(error.code, error.reason, retryable=error.reason != "time_limit")
    if isinstance(error, ProviderNotReadyError):
        return DownloadFailure(error.code, error.reason, retryable=True)
    if isinstance(error, UrlRejectedError):
        return DownloadFailure(error.code, error.reason.value, retryable=False)
    if isinstance(error, ItemUnavailableError):
        return DownloadFailure(error.code, error.reason, retryable=False)
    if isinstance(error, PathRejectedError):
        return DownloadFailure(error.code, error.reason.value, retryable=False)
    if isinstance(error, SourceError):
        reason = getattr(error, "reason", None)
        return DownloadFailure(error.code, reason if isinstance(reason, str) else None, False)
    if isinstance(error, OSError):
        return _storage_failure(error)
    return DownloadFailure(code="internal_error", reason=type(error).__name__, retryable=False)


def _fetch_failure(error: FetchError) -> DownloadFailure:
    if error.failure is FetchFailure.HTTP_STATUS:
        status = error.status
        reason = f"http_{status}" if status is not None else error.failure.value
        return DownloadFailure(error.code, reason, retryable=status in RETRYABLE_HTTP_STATUS)
    return DownloadFailure(error.code, error.failure.value, error.failure in _TRANSIENT_FETCH)


def _storage_failure(error: OSError) -> DownloadFailure:
    if error.errno in _STORAGE_FULL:
        return DownloadFailure(code="storage_full", reason=None, retryable=False)
    if error.errno in _NOT_WRITABLE:
        return DownloadFailure(code="storage_not_writable", reason=None, retryable=False)
    name = errno.errorcode.get(error.errno or 0, "unknown").lower()
    return DownloadFailure(code="io_error", reason=name, retryable=True)


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Exponential backoff with jitter.

    The ``n``-th failed attempt waits ``base_delay * multiplier ** (n - 1)``,
    at most ``max_delay``, varied by up to ``jitter`` (a fraction) so that
    many downloads from one server do not retry at the same moment. After
    ``max_attempts`` failed attempts the download fails for good.
    """

    max_attempts: int = 5
    base_delay: timedelta = timedelta(seconds=30)
    multiplier: float = 2.0
    max_delay: timedelta = timedelta(hours=1)
    jitter: float = 0.1

    def __post_init__(self) -> None:
        if not 1 <= self.max_attempts <= 100:
            msg = "max_attempts must be between 1 and 100"
            raise ValueError(msg)
        if self.base_delay <= timedelta(0) or self.max_delay < self.base_delay:
            msg = "delays must be positive and max_delay at least base_delay"
            raise ValueError(msg)
        if not (math.isfinite(self.multiplier) and 1.0 <= self.multiplier <= 10.0):
            msg = "multiplier must be between 1 and 10"
            raise ValueError(msg)
        if not (math.isfinite(self.jitter) and 0.0 <= self.jitter < 1.0):
            msg = "jitter must be at least 0 and below 1"
            raise ValueError(msg)

    def gives_up(self, failures: int) -> bool:
        """Whether a download with this many failed attempts is not retried."""
        return failures >= self.max_attempts

    def delay(self, failures: int, random: Callable[[], float]) -> timedelta:
        """The wait after the ``failures``-th failed attempt.

        ``random`` returns a float in ``[0, 1)``; tests pass a fixed value.
        """
        if failures < 1:
            msg = "failures must be at least 1"
            raise ValueError(msg)
        base = self.base_delay.total_seconds()
        ceiling = self.max_delay.total_seconds()
        exponent = min(failures - 1, 64)
        seconds = min(base * self.multiplier**exponent, ceiling)
        seconds *= 1.0 + self.jitter * (2.0 * random() - 1.0)
        return timedelta(seconds=min(max(seconds, 1.0), ceiling))
