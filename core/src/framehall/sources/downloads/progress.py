"""Progress, speed and remaining time of a running download, and the limits
that stop an attempt (review note N7).

Providers report ``(bytes on disk, expected total or None)``
(``transfer.ProgressCallback``). ``ProgressMeter`` turns that into
reports with speed and ETA, at most one per ``interval`` so that progress
events do not flood the event stream. ``AttemptGuard`` stops an attempt
that runs past its time limit or whose average rate stays below a minimum,
so that a server sending a byte every few seconds cannot hold a download
slot forever.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from framehall.sources.errors import DownloadAbortedError

type Clock = Callable[[], float]
"""Monotonic seconds; ``time.monotonic`` outside tests."""

MIN_SPAN: Final = 0.5
"""Shortest sample span for a speed figure, in seconds."""


@dataclass(frozen=True, slots=True)
class ProgressReport:
    bytes_done: int
    bytes_total: int | None
    fraction: float | None
    """0 to 1, if the total is known."""
    bytes_per_second: float | None
    """Average over the meter's window, if there is enough data."""
    eta_seconds: float | None
    """Remaining time at the current speed, if total and speed are known."""


class ProgressMeter:
    """Speed over a sliding window and throttled reports."""

    def __init__(
        self, *, clock: Clock = time.monotonic, window: float = 10.0, interval: float = 1.0
    ) -> None:
        if not (math.isfinite(window) and window >= 1.0):
            msg = "window must be at least one second"
            raise ValueError(msg)
        if not (math.isfinite(interval) and interval >= 0.0):
            msg = "interval must not be negative"
            raise ValueError(msg)
        self._clock = clock
        self._window = window
        self._interval = interval
        self._samples: deque[tuple[float, int]] = deque()
        self._total: int | None = None
        self._last_report: float | None = None

    def update(self, bytes_done: int, bytes_total: int | None) -> ProgressReport | None:
        """Record a sample; returns a report unless one was sent less than
        ``interval`` ago. The first report and completion are never held back."""
        if bytes_done < 0 or (bytes_total is not None and bytes_total < 0):
            msg = "progress must not be negative"
            raise ValueError(msg)
        now = self._clock()
        if self._samples and bytes_done < self._samples[-1][1]:
            # The provider started the file again (no resume): speed starts over.
            self._samples.clear()
        self._samples.append((now, bytes_done))
        while len(self._samples) > 2 and now - self._samples[1][0] >= self._window:
            self._samples.popleft()
        self._total = bytes_total
        complete = bytes_total is not None and bytes_done >= bytes_total
        if (
            self._last_report is not None
            and not complete
            and now - self._last_report < self._interval
        ):
            return None
        self._last_report = now
        return self.snapshot()

    def snapshot(self) -> ProgressReport:
        if not self._samples:
            return ProgressReport(0, self._total, None, None, None)
        first_time, first_bytes = self._samples[0]
        last_time, last_bytes = self._samples[-1]
        total = self._total
        fraction: float | None = None
        if total is not None:
            fraction = min(last_bytes / total, 1.0) if total else 1.0
        span = last_time - first_time
        speed = (last_bytes - first_bytes) / span if span >= MIN_SPAN else None
        eta: float | None = None
        if total is not None and speed is not None and speed > 0:
            eta = max(total - last_bytes, 0) / speed
        elif total is not None and last_bytes >= total:
            eta = 0.0
        return ProgressReport(last_bytes, total, fraction, speed, eta)


class AttemptGuard:
    """Stops an attempt that is too slow or runs too long.

    ``check`` is called from the progress callback and raises
    ``DownloadAbortedError``; ``remaining`` gives the seconds left for an
    overall timeout around the attempt (``asyncio.timeout``), which also
    covers a server that sends nothing at all. Bytes resumed from a partial
    file do not count towards the rate.
    """

    def __init__(
        self,
        *,
        time_limit: float,
        min_bytes_per_second: int = 4096,
        grace: float = 120.0,
        clock: Clock = time.monotonic,
    ) -> None:
        if not (math.isfinite(time_limit) and time_limit > 0):
            msg = "time_limit must be positive"
            raise ValueError(msg)
        if min_bytes_per_second < 0 or not (math.isfinite(grace) and grace >= 0):
            msg = "min_bytes_per_second and grace must not be negative"
            raise ValueError(msg)
        self._clock = clock
        self._started = clock()
        self._time_limit = time_limit
        self._min_rate = min_bytes_per_second
        self._grace = grace
        self._first_bytes: int | None = None

    def remaining(self) -> float:
        return max(self._time_limit - (self._clock() - self._started), 0.0)

    def check(self, bytes_done: int) -> None:
        elapsed = self._clock() - self._started
        if elapsed >= self._time_limit:
            raise DownloadAbortedError("time_limit")
        if self._first_bytes is None or bytes_done < self._first_bytes:
            self._first_bytes = bytes_done
        if elapsed <= 0 or elapsed < self._grace or self._min_rate == 0:
            return
        if (bytes_done - self._first_bytes) / elapsed < self._min_rate:
            raise DownloadAbortedError("too_slow")
