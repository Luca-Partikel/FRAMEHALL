"""Watchlists ("My list"): movies, shows and videos a profile keeps for later.

A watchlist belongs to the active profile, like watch progress. Only items
the profile may see are listed or accepted, and a hidden entry stays hidden
until the profile may see the item again.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import WATCHLIST_UPDATED
from framehall.library.items import MAX_OFFSET, require_profile, visible_item
from framehall.library.models import ItemKind, MediaItem, WatchlistEntry
from framehall.profiles.restrictions import ContentRestriction

LISTABLE_KINDS: Final = frozenset({ItemKind.MOVIE, ItemKind.SHOW, ItemKind.VIDEO})


class NotListableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422, "item_not_listable", "Only movies, shows and videos go on the watchlist."
        )


def _announce(
    db: AsyncSession, principal: Principal, profile_id: uuid.UUID, item: MediaItem, on: bool
) -> None:
    publish_after_commit(
        db,
        Event(
            WATCHLIST_UPDATED,
            {"profile_id": profile_id, "item_id": item.id, "on_watchlist": on},
            Audience.for_profile(principal.user_id, profile_id, item.age_rating),
        ),
    )


async def add(
    db: AsyncSession, principal: Principal, restriction: ContentRestriction, item_id: uuid.UUID
) -> None:
    """Put an item on the active profile's watchlist; adding it again keeps the first date."""
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, item_id)
    if item.kind not in LISTABLE_KINDS:
        raise NotListableError
    added = await db.execute(
        insert(WatchlistEntry)
        .values(profile_id=profile_id, item_id=item.id)
        .on_conflict_do_nothing(index_elements=[WatchlistEntry.profile_id, WatchlistEntry.item_id])
        .returning(WatchlistEntry.item_id)
    )
    if added.first() is not None:
        _announce(db, principal, profile_id, item, True)
    await db.commit()


async def remove(
    db: AsyncSession, principal: Principal, restriction: ContentRestriction, item_id: uuid.UUID
) -> None:
    """Take an item off the active profile's watchlist (also when it was not on it)."""
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, item_id)
    removed = await db.execute(
        delete(WatchlistEntry)
        .where(WatchlistEntry.profile_id == profile_id, WatchlistEntry.item_id == item.id)
        .returning(WatchlistEntry.item_id)
    )
    if removed.first() is not None:
        _announce(db, principal, profile_id, item, False)
    await db.commit()


async def page(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID,
    *,
    limit: int,
    offset: int,
) -> tuple[list[MediaItem], int | None]:
    """One page of the watchlist, newest first, and the offset of the next page."""
    rows = list(
        await db.scalars(
            select(MediaItem)
            .join(WatchlistEntry, WatchlistEntry.item_id == MediaItem.id)
            .where(WatchlistEntry.profile_id == profile_id, restriction.where(MediaItem.age_rating))
            .order_by(WatchlistEntry.added_at.desc(), MediaItem.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    next_offset = offset + limit if len(rows) > limit else None
    if next_offset is not None and next_offset > MAX_OFFSET:
        next_offset = None
    return rows[:limit], next_offset
