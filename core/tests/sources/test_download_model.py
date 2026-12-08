"""Download states and transitions (WP-S5)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from framehall.sources.downloads import (
    INTERRUPTED,
    TIME_LIMIT_EXCEEDED,
    Download,
    DownloadFailure,
    DownloadState,
    Priority,
    RetryPolicy,
)
from framehall.sources.errors import DownloadStateError

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
LIMIT = timedelta(hours=1)
POLICY = RetryPolicy(max_attempts=3, base_delay=timedelta(seconds=30), jitter=0.0)
TRANSIENT = DownloadFailure("fetch_failed", "timeout", retryable=True)
FINAL = DownloadFailure("download_not_permitted", "no_rights_basis", retryable=False)


def queued(**changes: object) -> Download:
    download = Download(
        id="d1",
        provider_id="direct-url",
        external_id="https://example.com/a.mp4",
        destination_id="movies",
        created_at=NOW,
    )
    return replace(download, **changes)  # type: ignore[arg-type]


def running(**changes: object) -> Download:
    return replace(queued().start(now=NOW, time_limit=LIMIT), **changes)  # type: ignore[arg-type]


def test_a_new_download_is_queued_with_normal_priority() -> None:
    download = queued()
    assert download.state is DownloadState.QUEUED
    assert download.priority is Priority.NORMAL
    assert download.is_due(NOW)
    assert not download.is_final
    assert download.remaining_bytes is None


@pytest.mark.parametrize(
    "changes",
    [
        {"id": ""},
        {"provider_id": ""},
        {"external_id": ""},
        {"destination_id": ""},
        {"created_at": datetime(2026, 12, 8)},
        {"attempts": -1},
        {"failures": 1},
        {"bytes_done": -1},
        {"expected_bytes": -5},
        {"bytes_total": -5},
    ],
)
def test_invalid_records_are_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="must"):
        queued(**changes)


def test_start_counts_the_attempt_and_sets_the_time_limit() -> None:
    download = queued().start(now=NOW, time_limit=LIMIT)
    assert download.state is DownloadState.RUNNING
    assert download.attempts == 1
    assert download.started_at == NOW
    assert download.deadline_at == NOW + LIMIT
    with pytest.raises(ValueError, match="positive"):
        queued().start(now=NOW, time_limit=timedelta(0))


def test_progress_and_success() -> None:
    download = running().record_progress(bytes_done=40, bytes_total=100)
    assert download.remaining_bytes == 60
    done = download.succeed(now=NOW + timedelta(minutes=5), size_bytes=100)
    assert done.state is DownloadState.SUCCEEDED
    assert done.is_final
    assert (done.bytes_done, done.bytes_total, done.remaining_bytes) == (100, 100, 0)
    assert done.finished_at == NOW + timedelta(minutes=5)
    assert done.deadline_at is None
    with pytest.raises(ValueError, match="negative"):
        running().record_progress(bytes_done=-1, bytes_total=None)
    with pytest.raises(ValueError, match="negative"):
        running().succeed(now=NOW, size_bytes=-1)


def test_remaining_bytes_uses_the_announced_size_until_the_total_is_known() -> None:
    assert queued(expected_bytes=500).remaining_bytes == 500
    assert running(expected_bytes=500, bytes_done=200).remaining_bytes == 300
    assert running(expected_bytes=500, bytes_total=800, bytes_done=200).remaining_bytes == 600
    assert running(bytes_total=100, bytes_done=150).remaining_bytes == 0


def test_a_transient_failure_schedules_a_retry_with_backoff() -> None:
    first = running().fail(TRANSIENT, now=NOW, policy=POLICY)
    assert first.state is DownloadState.RETRY_SCHEDULED
    assert first.failures == 1
    assert first.next_attempt_at == NOW + timedelta(seconds=30)
    assert first.last_failure == TRANSIENT
    assert not first.is_due(NOW + timedelta(seconds=29))
    assert first.is_due(NOW + timedelta(seconds=30))
    with pytest.raises(DownloadStateError, match="retry time"):
        first.start(now=NOW, time_limit=LIMIT)
    second = first.start(now=NOW + timedelta(seconds=30), time_limit=LIMIT).fail(
        TRANSIENT, now=NOW + timedelta(seconds=40), policy=POLICY
    )
    assert second.next_attempt_at == NOW + timedelta(seconds=40 + 60)
    third = second.start(now=NOW + timedelta(minutes=5), time_limit=LIMIT).fail(
        TRANSIENT, now=NOW + timedelta(minutes=6), policy=POLICY
    )
    assert third.state is DownloadState.FAILED
    assert (third.attempts, third.failures) == (3, 3)
    assert third.finished_at == NOW + timedelta(minutes=6)


def test_a_final_failure_is_not_retried() -> None:
    failed = running().fail(FINAL, now=NOW, policy=POLICY)
    assert failed.state is DownloadState.FAILED
    assert failed.last_failure == FINAL
    assert failed.next_attempt_at is None


def test_the_retry_delay_uses_the_random_source() -> None:
    policy = RetryPolicy(base_delay=timedelta(seconds=100), jitter=0.5)
    low = running().fail(TRANSIENT, now=NOW, policy=policy, random=lambda: 0.0)
    high = running().fail(TRANSIENT, now=NOW, policy=policy, random=lambda: 0.999)
    assert low.next_attempt_at == NOW + timedelta(seconds=50)
    assert high.next_attempt_at is not None
    assert NOW + timedelta(seconds=149) < high.next_attempt_at <= NOW + timedelta(seconds=150)


def test_an_interrupted_attempt_returns_to_the_queue_and_counts() -> None:
    back = running().interrupt(now=NOW, policy=POLICY)
    assert back.state is DownloadState.QUEUED
    assert back.failures == 1
    assert back.last_failure == INTERRUPTED
    assert back.deadline_at is None
    assert back.created_at == NOW  # keeps its place in the queue
    crashing = running(attempts=3, failures=2).interrupt(now=NOW, policy=POLICY)
    assert crashing.state is DownloadState.FAILED
    assert crashing.last_failure == INTERRUPTED


def test_an_attempt_past_its_time_limit_expires() -> None:
    download = running()
    assert not download.is_overdue(NOW + LIMIT - timedelta(seconds=1))
    with pytest.raises(DownloadStateError, match="time limit"):
        download.expire(now=NOW + timedelta(minutes=1))
    expired = download.expire(now=NOW + LIMIT)
    assert expired.state is DownloadState.FAILED
    assert expired.last_failure == TIME_LIMIT_EXCEEDED
    assert not expired.last_failure.retryable


@pytest.mark.parametrize("make", [queued, running])
def test_pause_and_resume(make: object) -> None:
    download = make()  # type: ignore[operator]
    paused = download.pause()
    assert paused.state is DownloadState.PAUSED
    assert paused.deadline_at is None
    assert not paused.is_due(NOW)
    resumed = paused.resume()
    assert resumed.state is DownloadState.QUEUED
    assert resumed.failures == download.failures  # pausing is not a failure


def test_pausing_a_scheduled_retry_clears_its_time() -> None:
    waiting = running().fail(TRANSIENT, now=NOW, policy=POLICY)
    paused = waiting.pause()
    assert paused.next_attempt_at is None
    assert paused.resume().is_due(NOW)


def test_cancel_from_every_state_that_is_not_final() -> None:
    waiting = running().fail(TRANSIENT, now=NOW, policy=POLICY)
    for download in (queued(), running(), queued().pause(), waiting):
        cancelled = download.cancel(now=NOW)
        assert cancelled.state is DownloadState.CANCELLED
        assert cancelled.finished_at == NOW
        assert cancelled.next_attempt_at is None


def test_retry_now() -> None:
    failed = running(bytes_done=50).fail(FINAL, now=NOW, policy=POLICY)
    again = failed.retry_now()
    assert again.state is DownloadState.QUEUED
    assert (again.failures, again.attempts) == (0, 1)
    assert again.last_failure is None
    assert again.bytes_done == 50  # the partial file can be resumed
    cancelled = running(bytes_done=50, bytes_total=100).cancel(now=NOW).retry_now()
    assert (cancelled.bytes_done, cancelled.bytes_total) == (0, None)
    scheduled = running().fail(TRANSIENT, now=NOW, policy=POLICY).retry_now()
    assert scheduled.state is DownloadState.QUEUED
    assert scheduled.failures == 1


@pytest.mark.parametrize(
    ("download", "action"),
    [
        (queued(), lambda d: d.succeed(now=NOW, size_bytes=1)),
        (queued(), lambda d: d.fail(TRANSIENT, now=NOW, policy=POLICY)),
        (queued(), lambda d: d.interrupt(now=NOW, policy=POLICY)),
        (queued(), lambda d: d.expire(now=NOW)),
        (queued(), lambda d: d.record_progress(bytes_done=1, bytes_total=None)),
        (queued(), lambda d: d.resume()),
        (queued(), lambda d: d.retry_now()),
        (running(), lambda d: d.start(now=NOW, time_limit=LIMIT)),
        (running().succeed(now=NOW, size_bytes=1), lambda d: d.cancel(now=NOW)),
        (running().succeed(now=NOW, size_bytes=1), lambda d: d.pause()),
        (running().succeed(now=NOW, size_bytes=1), lambda d: d.retry_now()),
        (queued().cancel(now=NOW), lambda d: d.cancel(now=NOW)),
        (queued().pause(), lambda d: d.start(now=NOW, time_limit=LIMIT)),
    ],
)
def test_actions_that_do_not_fit_the_state_are_refused(download: Download, action: object) -> None:
    with pytest.raises(DownloadStateError) as caught:
        action(download)  # type: ignore[operator]
    assert caught.value.code == "invalid_download_state"
    assert caught.value.state == download.state.value
