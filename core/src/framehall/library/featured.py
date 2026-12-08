"""The featured row at the top of Home: a few movies and shows for the profile.

Picked from what the profile has not started: something new, something from
its watchlist, the show it is in the middle of, then picks from the whole
catalogue. The choice is stable for a profile for a UTC day (ordered by a
hash of profile, day and item), so the row does not change on every visit.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Final

from sqlalchemy import ColumnElement, Select, String, cast, exists, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from framehall.library.models import ItemKind, MediaItem, WatchlistEntry, WatchProgress
from framehall.profiles.restrictions import ContentRestriction

FEATURED_LIMIT: Final = 6
NEW_FOR: Final = timedelta(days=30)
FEATURED_KINDS: Final = (ItemKind.MOVIE, ItemKind.SHOW)


class FeaturedReason(enum.StrEnum):
    NEW = "new"
    WATCHLIST = "watchlist"
    RESUME = "resume"
    NEXT_UP = "next_up"
    PICK = "pick"


# How many each source may fill before the picks; what is left over fills the
# rest of the row afterwards, in the same order.
_QUOTAS: Final = {
    FeaturedReason.NEW: 2,
    FeaturedReason.WATCHLIST: 2,
    FeaturedReason.NEXT_UP: 1,
    FeaturedReason.RESUME: 1,
    FeaturedReason.PICK: FEATURED_LIMIT,
}


def _started(profile_id: uuid.UUID | None) -> ColumnElement[bool]:
    """SQL: the profile has progress on the movie, or on any episode of the show."""
    if profile_id is None:
        return false()
    episode = aliased(MediaItem)
    return or_(
        exists().where(
            WatchProgress.profile_id == profile_id, WatchProgress.item_id == MediaItem.id
        ),
        exists().where(
            WatchProgress.profile_id == profile_id,
            WatchProgress.item_id == episode.id,
            episode.show_id == MediaItem.id,
        ),
    )


def _candidates(
    restriction: ContentRestriction, profile_id: uuid.UUID | None, seed: str
) -> Select[MediaItem]:
    """Movies and shows the profile may see and has not started, in the day's order.

    A show needs at least one episode the profile may see.
    """
    episode = aliased(MediaItem)
    return (
        select(MediaItem)
        .where(
            MediaItem.kind.in_(FEATURED_KINDS),
            restriction.where(MediaItem.age_rating),
            or_(
                MediaItem.kind == ItemKind.MOVIE,
                exists().where(
                    episode.show_id == MediaItem.id,
                    episode.kind == ItemKind.EPISODE,
                    restriction.where(episode.age_rating),
                ),
            ),
            ~_started(profile_id),
        )
        .order_by(func.md5(func.concat(seed, cast(MediaItem.id, String))), MediaItem.id)
    )


def _is_new(since: datetime) -> ColumnElement[bool]:
    """SQL: a movie added since ``since``, or a show with an episode added since then."""
    episode = aliased(MediaItem)
    return or_(
        MediaItem.created_at >= since,
        exists().where(episode.show_id == MediaItem.id, episode.created_at >= since),
    )


async def _shows_of(
    db: AsyncSession, restriction: ContentRestriction, items: Sequence[MediaItem]
) -> list[MediaItem]:
    """Movies as they are, episodes as their show, in order, without repeats."""
    show_ids = [item.show_id for item in items if item.show_id is not None]
    shows = {
        show.id: show
        for show in await db.scalars(
            select(MediaItem).where(
                MediaItem.id.in_(show_ids), restriction.where(MediaItem.age_rating)
            )
        )
    }
    found: list[MediaItem] = []
    for item in items:
        target = item if item.kind == ItemKind.MOVIE else shows.get(item.show_id or item.id)
        if target is not None and target not in found:
            found.append(target)
    return found


async def featured(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    *,
    continue_watching: Sequence[MediaItem],
    next_up: Sequence[MediaItem],
    today: date | None = None,
) -> list[tuple[MediaItem, FeaturedReason]]:
    """Up to six movies and shows with the reason each was picked."""
    today = today or datetime.now(UTC).date()
    seed = f"{profile_id or 'none'}:{today.isoformat()}:"
    since = datetime(today.year, today.month, today.day, tzinfo=UTC) - NEW_FOR
    candidates = _candidates(restriction, profile_id, seed)
    pools: dict[FeaturedReason, list[MediaItem]] = {
        FeaturedReason.NEW: list(
            await db.scalars(candidates.where(_is_new(since)).limit(FEATURED_LIMIT))
        ),
        FeaturedReason.WATCHLIST: [],
        FeaturedReason.NEXT_UP: await _shows_of(db, restriction, next_up),
        FeaturedReason.RESUME: await _shows_of(db, restriction, continue_watching),
        FeaturedReason.PICK: list(await db.scalars(candidates.limit(FEATURED_LIMIT * 2))),
    }
    if profile_id is not None:
        pools[FeaturedReason.WATCHLIST] = list(
            await db.scalars(
                candidates.join(WatchlistEntry, WatchlistEntry.item_id == MediaItem.id)
                .where(WatchlistEntry.profile_id == profile_id)
                .limit(FEATURED_LIMIT)
            )
        )
    chosen: list[tuple[MediaItem, FeaturedReason]] = []
    seen: set[uuid.UUID] = set()
    for quota_pass in (True, False):
        for reason, pool in pools.items():
            taken = sum(1 for _, why in chosen if why == reason)
            for item in pool:
                if len(chosen) >= FEATURED_LIMIT or (quota_pass and taken >= _QUOTAS[reason]):
                    break
                if item.id in seen:
                    continue
                seen.add(item.id)
                chosen.append((item, reason))
                taken += 1
    return chosen
