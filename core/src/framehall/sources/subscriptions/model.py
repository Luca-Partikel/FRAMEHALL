"""What a subscription wants, in which order, and when it checks again.

Pure logic: no database and no provider. ``service`` applies it to the
rows of ``source_subscriptions`` and ``source_subscription_items``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Final

from framehall.sources.capabilities import Capability


class SubscriptionKind(StrEnum):
    PLAYLIST = "playlist"
    CHANNEL = "channel"
    SEARCH = "search"


KIND_CAPABILITY: Final = {
    SubscriptionKind.PLAYLIST: Capability.LIST_PLAYLIST,
    SubscriptionKind.CHANNEL: Capability.LIST_CHANNEL,
    SubscriptionKind.SEARCH: Capability.SEARCH,
}
URL_KINDS: Final = frozenset({SubscriptionKind.PLAYLIST, SubscriptionKind.CHANNEL})


class ImportMode(StrEnum):
    ALL = "all"
    NEW = "new"
    FUTURE = "future"
    SELECTED = "selected"


class ItemOrder(StrEnum):
    LISTING = "listing"
    OLDEST_FIRST = "oldest_first"
    NEWEST_FIRST = "newest_first"


class ItemState(StrEnum):
    SEEN = "seen"
    WANTED = "wanted"
    UNAVAILABLE = "unavailable"
    QUEUED = "queued"
    SKIPPED = "skipped"


class SkipReason(StrEnum):
    SKIPPED_BY_ADMIN = "skipped_by_admin"
    NOT_PERMITTED = "not_permitted"
    GONE = "gone"
    DOWNLOAD_EXISTS = "download_exists"
    INVALID_NAME = "invalid_name"


MIN_INTERVAL: Final = timedelta(hours=1)
MAX_INTERVAL: Final = timedelta(days=7)
DEFAULT_INTERVAL: Final = timedelta(hours=6)
RETRY_AFTER_FAILURE: Final = timedelta(minutes=15)
JITTER: Final = 0.1
"""Checks are spread by up to this share of the interval."""
UNAVAILABLE_FOR: Final = timedelta(days=30)
"""How long a wanted item is asked for again before it is skipped as gone."""
UNLISTED_KEPT_FOR: Final = timedelta(days=90)
"""Rows of items never downloaded are removed this long after they left the listing."""


@dataclass(frozen=True, slots=True)
class Rules:
    """The import mode and, for ``new``, the first publication day wanted."""

    mode: ImportMode
    since: date | None = None

    def __post_init__(self) -> None:
        if (self.mode is ImportMode.NEW) != (self.since is not None):
            msg = "the mode 'new' needs a date, and only that mode takes one"
            raise ValueError(msg)

    def wants(self, *, published_at: datetime | None, first_check: int) -> bool:
        """Whether the rules download an item, without the administrator's picks.

        ``first_check`` is the number of the successful check that first
        listed the item (1 for the first check).
        """
        if self.mode is ImportMode.ALL:
            return True
        if self.mode is ImportMode.SELECTED:
            return False
        if self.mode is ImportMode.NEW and published_at is not None and self.since is not None:
            return published_at.astimezone(UTC).date() >= self.since
        # ``future``, and ``new`` for items without a publication time: only
        # what appeared after the first check.
        return first_check > 1


def wanted(
    rules: Rules, *, picked: bool | None, published_at: datetime | None, first_check: int
) -> bool:
    """The administrator's pick wins over the rules."""
    if picked is not None:
        return picked
    return rules.wants(published_at=published_at, first_check=first_check)


def reconsider(state: ItemState, *, wants: bool) -> ItemState:
    """An item's state after the rules or a pick changed.

    Items with a download and skipped items keep their state (a pick moves a
    skipped item back, in ``service``); waiting items follow the rules.
    """
    if state in (ItemState.QUEUED, ItemState.SKIPPED):
        return state
    if wants:
        return ItemState.WANTED if state is ItemState.SEEN else state
    return ItemState.SEEN


@dataclass(frozen=True, slots=True)
class Candidate[T]:
    """An item waiting for its download, with what orders it."""

    value: T
    position: int | None
    published_at: datetime | None


_FAR_FUTURE: Final = datetime.max.replace(tzinfo=UTC)
_FAR_PAST: Final = datetime.min.replace(tzinfo=UTC)
_LAST: Final = 2**62


def _by_listing[T](candidate: Candidate[T]) -> tuple[int, datetime]:
    return (
        _LAST if candidate.position is None else candidate.position,
        candidate.published_at or _FAR_FUTURE,
    )


def _by_age[T](candidate: Candidate[T]) -> tuple[datetime, int]:
    return (
        candidate.published_at or _FAR_FUTURE,
        _LAST if candidate.position is None else candidate.position,
    )


def ordered[T](candidates: Iterable[Candidate[T]], order: ItemOrder) -> list[T]:
    """The values in the order their downloads are created.

    Items without a position or a publication time go last.
    """
    items = list(candidates)
    if order is ItemOrder.LISTING:
        items.sort(key=_by_listing)
    elif order is ItemOrder.OLDEST_FIRST:
        items.sort(key=_by_age)
    else:
        dated = [item for item in items if item.published_at is not None]
        undated = [item for item in items if item.published_at is None]
        dated.sort(key=lambda item: (item.published_at or _FAR_PAST,), reverse=True)
        undated.sort(key=_by_listing)
        items = dated + undated
    return [item.value for item in items]


def next_check_at(now: datetime, interval: timedelta, *, failures: int, jitter: float) -> datetime:
    """When to check next: after the interval, spread by ``jitter`` (0 to 1)
    times :data:`JITTER` of it; after failures sooner, doubling from
    :data:`RETRY_AFTER_FAILURE` up to the interval."""
    if not 0.0 <= jitter <= 1.0:
        msg = "jitter is between 0 and 1"
        raise ValueError(msg)
    if failures <= 0:
        return now + interval + interval * (JITTER * jitter)
    delay = RETRY_AFTER_FAILURE * (1 << min(failures - 1, 16))
    return now + min(delay, interval)


def unavailable_until(
    now: datetime,
    *,
    unavailable_since: datetime | None,
    available_from: datetime | None,
) -> datetime | None:
    """Until when an unavailable item is asked for again; ``None`` when it is gone.

    An announced item (a premiere, a programme not yet broadcast) is asked
    for again once its time has come, however long that is.
    """
    if available_from is not None and available_from > now:
        return available_from
    since = unavailable_since or now
    end = since + UNAVAILABLE_FOR
    return end if end > now else None


def dedupe_listing[T](entries: Sequence[T], key: Callable[[T], str]) -> list[tuple[int, T]]:
    """Entries with their 1-based position; a repeated id keeps its first place."""
    seen: set[str] = set()
    positioned: list[tuple[int, T]] = []
    for index, entry in enumerate(entries, start=1):
        identifier = key(entry)
        if identifier in seen:
            continue
        seen.add(identifier)
        positioned.append((index, entry))
    return positioned
