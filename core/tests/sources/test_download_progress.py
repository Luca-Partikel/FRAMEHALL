"""Progress, speed, ETA and the attempt limits of review note N7 (WP-S5)."""

from __future__ import annotations

import pytest

from framehall.sources.downloads import AttemptGuard, ProgressMeter, ProgressReport
from framehall.sources.errors import DownloadAbortedError


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_speed_fraction_and_eta() -> None:
    clock = FakeClock()
    meter = ProgressMeter(clock=clock, window=10.0, interval=0.0)
    first = meter.update(0, 1000)
    assert first == ProgressReport(0, 1000, 0.0, None, None)
    clock.advance(2.0)
    report = meter.update(200, 1000)
    assert report is not None
    assert report.fraction == pytest.approx(0.2)
    assert report.bytes_per_second == pytest.approx(100.0)
    assert report.eta_seconds == pytest.approx(8.0)


def test_unknown_total_gives_speed_without_eta() -> None:
    clock = FakeClock()
    meter = ProgressMeter(clock=clock, interval=0.0)
    meter.update(0, None)
    clock.advance(1.0)
    report = meter.update(500, None)
    assert report is not None
    assert (report.fraction, report.eta_seconds) == (None, None)
    assert report.bytes_per_second == pytest.approx(500.0)


def test_speed_follows_the_window() -> None:
    clock = FakeClock()
    meter = ProgressMeter(clock=clock, window=4.0, interval=0.0)
    meter.update(0, None)
    for second in range(1, 11):
        clock.advance(1.0)
        # Fast at first, then 10 bytes per second.
        meter.update(10_000 + 10 * second if second > 5 else 2_000 * second, None)
    report = meter.snapshot()
    assert report.bytes_per_second == pytest.approx(10.0)


def test_reports_are_throttled_except_the_first_and_completion() -> None:
    clock = FakeClock()
    meter = ProgressMeter(clock=clock, interval=1.0)
    assert meter.update(0, 100) is not None
    clock.advance(0.2)
    assert meter.update(10, 100) is None
    clock.advance(0.2)
    assert meter.update(100, 100) is not None  # complete
    clock.advance(1.0)
    assert meter.update(100, 100) is not None


def test_a_restarted_file_resets_the_speed() -> None:
    clock = FakeClock()
    meter = ProgressMeter(clock=clock, interval=0.0)
    meter.update(0, 1000)
    clock.advance(1.0)
    meter.update(900, 1000)
    clock.advance(1.0)
    report = meter.update(100, 1000)
    assert report is not None
    assert report.bytes_done == 100
    assert report.bytes_per_second is None


def test_completion_and_empty_files() -> None:
    clock = FakeClock()
    meter = ProgressMeter(clock=clock, interval=0.0)
    assert meter.snapshot() == ProgressReport(0, None, None, None, None)
    report = meter.update(0, 0)
    assert report is not None
    assert (report.fraction, report.eta_seconds) == (1.0, 0.0)


@pytest.mark.parametrize(("window", "interval"), [(0.5, 1.0), (10.0, -1.0), (float("nan"), 1.0)])
def test_invalid_meter_settings(window: float, interval: float) -> None:
    with pytest.raises(ValueError, match=r"window|interval"):
        ProgressMeter(window=window, interval=interval)


def test_negative_progress_is_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        ProgressMeter().update(-1, None)


def test_the_time_limit_stops_an_attempt() -> None:
    clock = FakeClock()
    guard = AttemptGuard(time_limit=60.0, min_bytes_per_second=0, clock=clock)
    clock.advance(59.0)
    guard.check(10)
    assert guard.remaining() == pytest.approx(1.0)
    clock.advance(1.0)
    assert guard.remaining() == 0.0
    with pytest.raises(DownloadAbortedError) as caught:
        guard.check(20)
    assert caught.value.reason == "time_limit"


def test_a_trickling_server_is_stopped_after_the_grace_period() -> None:
    """Review note N7: one byte just under every 30 s keeps a plain timeout happy."""
    clock = FakeClock()
    guard = AttemptGuard(time_limit=3600.0, min_bytes_per_second=1024, grace=120.0, clock=clock)
    received = 0
    for _ in range(4):
        clock.advance(29.0)
        received += 1
        guard.check(received)  # still inside the grace period
    clock.advance(29.0)
    with pytest.raises(DownloadAbortedError) as caught:
        guard.check(received + 1)
    assert caught.value.reason == "too_slow"


def test_a_fast_download_passes_and_resumed_bytes_do_not_count() -> None:
    clock = FakeClock()
    guard = AttemptGuard(time_limit=3600.0, min_bytes_per_second=1000, grace=10.0, clock=clock)
    guard.check(5_000_000)  # resumed from the partial file
    clock.advance(20.0)
    guard.check(5_000_000 + 25_000)
    clock.advance(20.0)
    with pytest.raises(DownloadAbortedError):
        guard.check(5_000_000 + 30_000)  # 30 kB in 40 s is below 1000 B/s


def test_invalid_guard_settings() -> None:
    with pytest.raises(ValueError, match="positive"):
        AttemptGuard(time_limit=0)
    with pytest.raises(ValueError, match="negative"):
        AttemptGuard(time_limit=10, min_bytes_per_second=-1)
    with pytest.raises(ValueError, match="negative"):
        AttemptGuard(time_limit=10, grace=-1)
