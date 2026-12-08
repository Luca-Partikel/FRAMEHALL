"""Queue order, limits, storage gating and overdue attempts (WP-S5)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from framehall.sources.downloads import (
    Download,
    DownloadFailure,
    Priority,
    QueueLimits,
    RetryPolicy,
    plan,
)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
LIMIT = timedelta(hours=1)
TRANSIENT = DownloadFailure("fetch_failed", "timeout", retryable=True)


def item(
    name: str,
    *,
    provider: str = "direct-url",
    minutes: int = 0,
    priority: Priority = Priority.NORMAL,
    destination: str = "movies",
    size: int | None = None,
) -> Download:
    return Download(
        id=name,
        provider_id=provider,
        external_id=name,
        destination_id=destination,
        created_at=NOW + timedelta(minutes=minutes),
        priority=priority,
        expected_bytes=size,
    )


def started(download: Download, *, at: datetime = NOW) -> Download:
    return download.start(now=at, time_limit=LIMIT)


def ids(downloads: tuple[Download, ...]) -> list[str]:
    return [download.id for download in downloads]


def test_priority_first_then_the_oldest() -> None:
    downloads = [
        item("old-low", minutes=0, priority=Priority.LOW),
        item("new-normal", minutes=5),
        item("old-normal", minutes=1),
        item("new-high", minutes=9, priority=Priority.HIGH),
    ]
    result = plan(downloads, QueueLimits(max_running=4, max_running_per_provider=4), now=NOW)
    assert ids(result.start) == ["new-high", "old-normal", "new-normal", "old-low"]


def test_the_global_limit_counts_running_downloads() -> None:
    downloads = [
        started(item("r1", provider="a")),
        started(item("r2", provider="b")),
        item("q1", provider="c", minutes=1),
        item("q2", provider="d", minutes=2),
    ]
    assert ids(plan(downloads, QueueLimits(max_running=3), now=NOW).start) == ["q1"]
    assert plan(downloads, QueueLimits(max_running=2), now=NOW).start == ()


def test_the_provider_limit_lets_other_providers_through() -> None:
    downloads = [
        started(item("yt-running", provider="youtube")),
        item("yt-1", provider="youtube", minutes=1),
        item("yt-2", provider="youtube", minutes=2),
        item("mv-1", provider="mediathekview", minutes=3),
    ]
    limits = QueueLimits(max_running=5, max_running_per_provider=2)
    assert ids(plan(downloads, limits, now=NOW).start) == ["yt-1", "mv-1"]
    single = QueueLimits(max_running=5, provider_overrides={"youtube": 1})
    assert ids(plan(downloads, single, now=NOW).start) == ["mv-1"]


def test_paused_final_and_waiting_downloads_are_not_started() -> None:
    failed = started(item("failed")).fail(
        DownloadFailure("x", None, retryable=False), now=NOW, policy=RetryPolicy()
    )
    retry = started(item("retry")).fail(
        TRANSIENT, now=NOW, policy=RetryPolicy(jitter=0.0, base_delay=timedelta(minutes=1))
    )
    downloads = [item("paused").pause(), failed, retry, item("cancelled").cancel(now=NOW)]
    limits = QueueLimits(max_running=5, max_running_per_provider=5)
    assert plan(downloads, limits, now=NOW).start == ()
    later = plan(downloads, limits, now=NOW + timedelta(minutes=1))
    assert ids(later.start) == ["retry"]


def test_storage_holds_back_downloads_that_do_not_fit() -> None:
    downloads = [
        started(replace(item("running", size=600), bytes_done=100)),
        item("big", size=600, minutes=1),
        item("small", size=300, minutes=2),
        item("other-disk", size=10_000, minutes=3, destination="music"),
        item("unchecked-disk", size=10**12, minutes=4, destination="archive"),
    ]
    limits = QueueLimits(max_running=10, max_running_per_provider=10)
    result = plan(downloads, limits, now=NOW, available_bytes={"movies": 1000, "music": 20_000})
    # 1000 available - 500 still to write for "running" leaves 500 on "movies".
    assert ids(result.start) == ["small", "other-disk", "unchecked-disk"]
    assert ids(result.waiting_for_storage) == ["big"]


def test_a_download_of_unknown_size_needs_some_room() -> None:
    downloads = [item("unknown")]
    limits = QueueLimits()
    assert plan(downloads, limits, now=NOW, available_bytes={"movies": 0}).start == ()
    assert ids(plan(downloads, limits, now=NOW, available_bytes={"movies": 1}).start) == ["unknown"]


def test_a_download_past_its_announced_size_needs_some_room() -> None:
    """MediathekView announces about half the size of some HD films."""
    grown = replace(item("grown", size=500), bytes_done=800)  # a retry, past the estimate
    assert grown.remaining_bytes == 0
    limits = QueueLimits()
    assert plan([grown], limits, now=NOW, available_bytes={"movies": 0}).start == ()
    assert ids(plan([grown], limits, now=NOW, available_bytes={"movies": 1}).start) == ["grown"]
    # The transfer's total (Content-Length) wins over the announced size.
    real = replace(grown, id="real", bytes_total=2000)
    tight = plan([real], limits, now=NOW, available_bytes={"movies": 1000})
    assert ids(tight.waiting_for_storage) == ["real"]
    assert ids(plan([real], limits, now=NOW, available_bytes={"movies": 1200}).start) == ["real"]


def test_started_downloads_use_up_the_storage_budget() -> None:
    downloads = [
        item("a", size=400),
        item("b", size=400, minutes=1),
        item("c", size=200, minutes=2),
    ]
    limits = QueueLimits(max_running=10, max_running_per_provider=10)
    result = plan(downloads, limits, now=NOW, available_bytes={"movies": 1000})
    assert ids(result.start) == ["a", "b", "c"]
    tight = plan(downloads, limits, now=NOW, available_bytes={"movies": 700})
    assert ids(tight.start) == ["a", "c"]
    assert ids(tight.waiting_for_storage) == ["b"]


def test_overdue_downloads_are_listed_and_keep_their_slots() -> None:
    downloads = [started(item("slow"), at=NOW - timedelta(hours=2)), item("next", minutes=1)]
    result = plan(downloads, QueueLimits(max_running=1), now=NOW)
    assert ids(result.overdue) == ["slow"]
    assert result.start == ()


@pytest.mark.parametrize(
    "changes",
    [
        {"max_running": 0},
        {"max_running": 33},
        {"max_running_per_provider": 0},
        {"provider_overrides": {"youtube": 0}},
        {"time_limit": timedelta(seconds=30)},
        {"time_limit": timedelta(days=8)},
    ],
)
def test_invalid_limits_are_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="must be between"):
        QueueLimits(**changes)  # type: ignore[arg-type]


def test_limits_cannot_be_changed_through_the_override_mapping() -> None:
    overrides = {"youtube": 1}
    limits = QueueLimits(provider_overrides=overrides)
    overrides["youtube"] = 30
    assert limits.for_provider("youtube") == 1
    with pytest.raises(TypeError):
        limits.provider_overrides["youtube"] = 5  # type: ignore[index]


def test_one_download_per_item_and_destination() -> None:
    """Two downloads of one item into one destination would share partial files."""
    running = started(item("first"))
    same_target = replace(item("second", minutes=1), external_id="first")
    other_destination = replace(
        item("third", minutes=2), external_id="first", destination_id="music"
    )
    twin_a = item("twin", minutes=3)
    twin_b = replace(item("twin-copy", minutes=4), external_id="twin")
    limits = QueueLimits(max_running=10, max_running_per_provider=10)
    result = plan([running, same_target, other_destination, twin_a, twin_b], limits, now=NOW)
    assert ids(result.start) == ["third", "twin"]


def test_the_idempotency_key_names_the_target() -> None:
    first = item("a")
    assert first.idempotency_key == replace(item("b"), external_id="a").idempotency_key
    assert first.idempotency_key != replace(first, destination_id="music").idempotency_key
    assert first.idempotency_key != replace(first, provider_id="youtube").idempotency_key
    assert re.fullmatch(r"download:[0-9a-f]{64}", first.idempotency_key)
