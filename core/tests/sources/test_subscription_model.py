"""Subscription rules without the database: import modes, picks, order,
the schedule and unavailable items (``subscriptions.model``)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from framehall.sources.subscriptions.model import (
    JITTER,
    RETRY_AFTER_FAILURE,
    UNAVAILABLE_FOR,
    Candidate,
    ImportMode,
    ItemOrder,
    ItemState,
    Rules,
    dedupe_listing,
    next_check_at,
    ordered,
    reconsider,
    unavailable_until,
    wanted,
)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
OLD = datetime(2025, 1, 1, tzinfo=UTC)
RECENT = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("rules", "published_at", "first_check", "expected"),
    [
        (Rules(ImportMode.ALL), OLD, 1, True),
        (Rules(ImportMode.ALL), None, 7, True),
        (Rules(ImportMode.SELECTED), RECENT, 2, False),
        (Rules(ImportMode.FUTURE), RECENT, 1, False),  # the backlog of the first check
        (Rules(ImportMode.FUTURE), OLD, 2, True),  # appeared later, whatever its date
        (Rules(ImportMode.NEW, date(2026, 12, 1)), RECENT, 1, True),
        (Rules(ImportMode.NEW, date(2026, 12, 2)), RECENT, 1, False),
        (Rules(ImportMode.NEW, date(2026, 12, 2)), RECENT, 5, False),
        (Rules(ImportMode.NEW, date(2026, 12, 1)), None, 1, False),
        (Rules(ImportMode.NEW, date(2026, 12, 1)), None, 2, True),
    ],
)
def test_import_modes(
    rules: Rules, published_at: datetime | None, first_check: int, expected: bool
) -> None:
    assert rules.wants(published_at=published_at, first_check=first_check) is expected


def test_the_publication_day_is_counted_in_utc() -> None:
    late = datetime(2026, 12, 2, 0, 30, tzinfo=UTC).astimezone()
    assert Rules(ImportMode.NEW, date(2026, 12, 2)).wants(published_at=late, first_check=1)


def test_only_the_mode_new_takes_a_date() -> None:
    with pytest.raises(ValueError, match="date"):
        Rules(ImportMode.NEW)
    with pytest.raises(ValueError, match="date"):
        Rules(ImportMode.ALL, date(2026, 1, 1))


def test_a_pick_wins_over_the_rules() -> None:
    rules = Rules(ImportMode.SELECTED)
    assert wanted(rules, picked=True, published_at=None, first_check=1)
    assert not wanted(Rules(ImportMode.ALL), picked=False, published_at=None, first_check=1)
    assert not wanted(rules, picked=None, published_at=None, first_check=1)


@pytest.mark.parametrize(
    ("state", "wants", "expected"),
    [
        (ItemState.SEEN, True, ItemState.WANTED),
        (ItemState.SEEN, False, ItemState.SEEN),
        (ItemState.WANTED, False, ItemState.SEEN),
        (ItemState.UNAVAILABLE, True, ItemState.UNAVAILABLE),
        (ItemState.UNAVAILABLE, False, ItemState.SEEN),
        (ItemState.QUEUED, False, ItemState.QUEUED),
        (ItemState.SKIPPED, True, ItemState.SKIPPED),
    ],
)
def test_changed_rules_move_only_waiting_items(
    state: ItemState, wants: bool, expected: ItemState
) -> None:
    assert reconsider(state, wants=wants) is expected


def test_items_are_ordered_by_listing_or_by_age() -> None:
    day = timedelta(days=1)
    items = [
        Candidate("c", 3, NOW - 3 * day),
        Candidate("a", 1, NOW - day),
        Candidate("undated", 2, None),
        Candidate("unplaced", None, NOW - 2 * day),
    ]
    assert ordered(items, ItemOrder.LISTING) == ["a", "undated", "c", "unplaced"]
    assert ordered(items, ItemOrder.OLDEST_FIRST) == ["c", "unplaced", "a", "undated"]
    assert ordered(items, ItemOrder.NEWEST_FIRST) == ["a", "unplaced", "c", "undated"]


def test_a_repeated_entry_keeps_its_first_place() -> None:
    entries = ["x", "y", "x", "z"]
    assert dedupe_listing(entries, key=str) == [(1, "x"), (2, "y"), (4, "z")]


def test_checks_are_spread_and_failures_retried_sooner() -> None:
    interval = timedelta(hours=6)
    assert next_check_at(NOW, interval, failures=0, jitter=0.0) == NOW + interval
    assert next_check_at(NOW, interval, failures=0, jitter=1.0) == NOW + interval * (1 + JITTER)
    assert next_check_at(NOW, interval, failures=1, jitter=0.5) == NOW + RETRY_AFTER_FAILURE
    assert next_check_at(NOW, interval, failures=3, jitter=0.5) == NOW + 4 * RETRY_AFTER_FAILURE
    assert next_check_at(NOW, interval, failures=40, jitter=0.5) == NOW + interval
    with pytest.raises(ValueError, match="jitter"):
        next_check_at(NOW, interval, failures=0, jitter=1.5)


def test_unavailable_items_are_asked_for_a_while_then_given_up() -> None:
    assert unavailable_until(NOW, unavailable_since=None, available_from=None) == (
        NOW + UNAVAILABLE_FOR
    )
    since = NOW - UNAVAILABLE_FOR + timedelta(hours=1)
    assert unavailable_until(NOW, unavailable_since=since, available_from=None) == (
        NOW + timedelta(hours=1)
    )
    gone = NOW - UNAVAILABLE_FOR - timedelta(seconds=1)
    assert unavailable_until(NOW, unavailable_since=gone, available_from=None) is None
    premiere = NOW + timedelta(days=90)
    assert unavailable_until(NOW, unavailable_since=gone, available_from=premiere) == premiere
