"""Browsing items, manual metadata and watch progress (WP-B10).

Every query here is filtered by the caller's ``ContentRestriction``: an item
the active profile may not see does not exist for it (``404``), and lists
and counts leave it out. Watch progress belongs to the active profile.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from sqlalchemy import (
    ColumnElement,
    Select,
    SmallInteger,
    and_,
    case,
    delete,
    exists,
    false,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.auth.service import RequestOrigin
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import ITEMS_CHANGED, PROGRESS_UPDATED
from framehall.library.artwork import item_artwork_url, person_image_url
from framehall.library.item_schemas import (
    ArtworkOut,
    ItemDetail,
    ItemSummary,
    PersonCredit,
    ProgressUpdate,
    RatingOut,
    VersionOut,
)
from framehall.library.models import (
    PLAYABLE_KINDS,
    ArtworkKind,
    ItemArtwork,
    ItemKind,
    ItemPerson,
    ItemRating,
    LibraryRoot,
    MediaItem,
    MediaVersion,
    MetadataState,
    Person,
    PersonRole,
    WatchlistEntry,
    WatchProgress,
)
from framehall.library.scan import sort_title
from framehall.profiles.restrictions import ContentRestriction, ProfileRequiredError
from framehall.server.audit import record_audit_event

SortKey = Literal["title", "-added_at", "-year", "release_date", "-last_played_at"]
CONTAINER_KINDS: Final = frozenset(
    {ItemKind.SHOW, ItemKind.SEASON, ItemKind.ARTIST, ItemKind.ALBUM}
)
# Kinds whose age rating is their own; the others follow their show or album.
RATED_KINDS: Final = frozenset(
    {ItemKind.MOVIE, ItemKind.SHOW, ItemKind.VIDEO, ItemKind.ARTIST, ItemKind.ALBUM}
)
HOME_ROW_LIMIT: Final = 20
MAX_OFFSET: Final = 100_000
# The last 5 % or the last 3 minutes count as watched.
COMPLETION_SHARE: Final = 0.95
COMPLETION_REMAINING_SECONDS: Final = 180.0


class ItemNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "item_not_found", "There is no item with this id.")


class NotPlayableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "item_not_playable",
            "Only movies, episodes, tracks and videos have progress of their own.",
        )


class AgeRatingInheritedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "age_rating_inherited",
            "Seasons and episodes take the rating of their show, tracks that of their album.",
        )


def _invalid_cursor() -> AppError:
    return AppError(400, "invalid_cursor", "The cursor is not valid.")


def encode_offset(offset: int) -> str:
    raw = json.dumps({"o": offset}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        offset = json.loads(raw)["o"]
    except (binascii.Error, ValueError, KeyError, TypeError) as exc:
        raise _invalid_cursor() from exc
    if not isinstance(offset, int) or isinstance(offset, bool) or not 0 <= offset <= MAX_OFFSET:
        raise _invalid_cursor()
    return offset


def _completed_by(profile_id: uuid.UUID | None) -> ColumnElement[bool]:
    """SQL: the profile completed the item in the current row of ``media_items``."""
    if profile_id is None:
        return false()
    return exists().where(
        WatchProgress.item_id == MediaItem.id,
        WatchProgress.profile_id == profile_id,
        WatchProgress.completed.is_(True),
    )


async def visible_item(
    db: AsyncSession, restriction: ContentRestriction, item_id: uuid.UUID
) -> MediaItem:
    item = await db.get(MediaItem, item_id)
    if item is None or not restriction.allows(item.age_rating):
        raise ItemNotFoundError
    return item


@dataclass(frozen=True)
class ItemQuery:
    library_id: uuid.UUID | None = None
    kinds: Sequence[ItemKind] = ()
    parent_id: uuid.UUID | None = None
    genre: str | None = None
    year: int | None = None
    year_from: int | None = None
    year_to: int | None = None
    # Items a person is credited in (a show also for credits on its episodes).
    person_id: uuid.UUID | None = None
    role: PersonRole | None = None
    unwatched: bool = False
    q: str | None = None
    metadata_states: Sequence[MetadataState] = ()
    sort: SortKey = "title"
    limit: int = 50
    offset: int = 0


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filtered(
    query: ItemQuery, restriction: ContentRestriction, profile_id: uuid.UUID | None
) -> Select[MediaItem]:
    statement = select(MediaItem).where(restriction.where(MediaItem.age_rating))
    if query.library_id is not None:
        statement = statement.where(MediaItem.library_id == query.library_id)
    if query.kinds:
        statement = statement.where(MediaItem.kind.in_(list(query.kinds)))
    if query.metadata_states:
        statement = statement.where(MediaItem.metadata_state.in_(list(query.metadata_states)))
    if query.parent_id is not None:
        statement = statement.where(MediaItem.parent_id == query.parent_id)
    if query.genre:
        statement = statement.where(MediaItem.genres.contains([query.genre]))
    if query.year is not None:
        statement = statement.where(MediaItem.year == query.year)
    if query.year_from is not None:
        statement = statement.where(MediaItem.year >= query.year_from)
    if query.year_to is not None:
        statement = statement.where(MediaItem.year <= query.year_to)
    if query.person_id is not None:
        statement = statement.where(MediaItem.id.in_(credited_items(query.person_id, query.role)))
    if query.q:
        pattern = f"%{_escape_like(query.q.strip())}%"
        statement = statement.where(
            or_(
                MediaItem.title.ilike(pattern, escape="\\"),
                MediaItem.original_title.ilike(pattern, escape="\\"),
            )
        )
    if query.unwatched:
        episode = aliased(MediaItem)
        open_children = exists().where(
            or_(episode.show_id == MediaItem.id, episode.parent_id == MediaItem.id),
            episode.kind.in_([ItemKind.EPISODE, ItemKind.TRACK]),
            restriction.where(episode.age_rating),
            ~exists().where(
                WatchProgress.item_id == episode.id,
                WatchProgress.profile_id == profile_id,
                WatchProgress.completed.is_(True),
            )
            if profile_id is not None
            else true_(),
        )
        statement = statement.where(
            case(
                (MediaItem.kind.in_(list(PLAYABLE_KINDS)), ~_completed_by(profile_id)),
                else_=open_children,
            )
        )
    return statement


def credited_items(person_id: uuid.UUID, role: PersonRole | None = None) -> Select[Any]:
    """SQL: ids of the items a person is credited in; a credit on an episode or
    season counts for its show."""
    credited = aliased(MediaItem)
    statement = (
        select(func.coalesce(credited.show_id, credited.id))
        .join(ItemPerson, ItemPerson.item_id == credited.id)
        .where(ItemPerson.person_id == person_id)
    )
    if role is not None:
        statement = statement.where(ItemPerson.role == role)
    return statement


def true_() -> ColumnElement[bool]:
    return ~false()


def _ordered(
    statement: Select[MediaItem], sort: SortKey, profile_id: uuid.UUID | None
) -> Select[MediaItem]:
    match sort:
        case "-added_at":
            return statement.order_by(MediaItem.created_at.desc(), MediaItem.id.desc())
        case "-year":
            return statement.order_by(
                MediaItem.year.desc().nulls_last(), MediaItem.sort_title, MediaItem.id
            )
        case "release_date":
            return statement.order_by(
                MediaItem.release_date.asc().nulls_last(), MediaItem.sort_title, MediaItem.id
            )
        case "-last_played_at":
            progress = aliased(WatchProgress)
            joined = statement.outerjoin(
                progress,
                and_(
                    progress.item_id == MediaItem.id,
                    progress.profile_id == profile_id if profile_id else false(),
                ),
            )
            return joined.order_by(
                progress.last_played_at.desc().nulls_last(), MediaItem.sort_title, MediaItem.id
            )
        case _:
            return statement.order_by(
                MediaItem.sort_title,
                MediaItem.season_number.nulls_first(),
                MediaItem.episode_number.nulls_first(),
                MediaItem.id,
            )


async def list_items(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    query: ItemQuery,
) -> tuple[list[MediaItem], int | None]:
    """One page of items and the offset of the next page (``None`` at the end)."""
    statement = _ordered(_filtered(query, restriction, profile_id), query.sort, profile_id)
    rows = list(await db.scalars(statement.offset(query.offset).limit(query.limit + 1)))
    next_offset = query.offset + query.limit if len(rows) > query.limit else None
    if next_offset is not None and next_offset > MAX_OFFSET:
        next_offset = None
    return rows[: query.limit], next_offset


async def children(
    db: AsyncSession, restriction: ContentRestriction, item: MediaItem
) -> list[MediaItem]:
    """Seasons of a show, episodes of a season, albums of an artist, tracks of an album."""
    statement = (
        select(MediaItem)
        .where(MediaItem.parent_id == item.id, restriction.where(MediaItem.age_rating))
        .order_by(
            MediaItem.season_number.nulls_last(),
            MediaItem.disc_number.nulls_first(),
            MediaItem.episode_number.nulls_last(),
            MediaItem.track_number.nulls_last(),
            MediaItem.year.nulls_last(),
            MediaItem.sort_title,
            MediaItem.id,
        )
    )
    return list(await db.scalars(statement))


async def summaries(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    items: Sequence[MediaItem],
) -> list[ItemSummary]:
    found = await _decorations(db, restriction, profile_id, items)
    return [
        ItemSummary.of(
            item,
            progress=found.progress.get(item.id),
            child_count=found.child_counts.get(item.id, 0)
            if item.kind in CONTAINER_KINDS
            else None,
            unwatched_count=found.unwatched.get(item.id, 0)
            if item.kind in (ItemKind.SHOW, ItemKind.SEASON, ItemKind.ALBUM)
            else None,
            on_watchlist=item.id in found.watchlist,
            artwork=found.artwork.get(item.id),
        )
        for item in items
    ]


@dataclass
class _Decorations:
    """What summaries add to items: the profile's progress and watchlist, and counts."""

    progress: dict[uuid.UUID, WatchProgress]
    child_counts: dict[uuid.UUID, int]
    unwatched: dict[uuid.UUID, int]
    watchlist: set[uuid.UUID]
    artwork: dict[uuid.UUID, ArtworkOut]


async def _artwork(db: AsyncSession, items: Sequence[MediaItem]) -> dict[uuid.UUID, ArtworkOut]:
    """Image URLs of items; seasons and episodes fall back to their season's or show's."""
    if not items:
        return {}
    ids = {item.id for item in items}
    ids |= {item.show_id for item in items if item.show_id is not None}
    ids |= {item.parent_id for item in items if item.kind == ItemKind.EPISODE and item.parent_id}
    versions: dict[uuid.UUID, dict[ArtworkKind, int]] = {}
    for item_id, kind, version in await db.execute(
        select(ItemArtwork.item_id, ItemArtwork.kind, ItemArtwork.version).where(
            ItemArtwork.item_id.in_(ids)
        )
    ):
        versions.setdefault(item_id, {})[kind] = version

    def first(kind: ArtworkKind, *owners: uuid.UUID | None) -> str | None:
        for owner in owners:
            if owner is not None and kind in versions.get(owner, {}):
                return item_artwork_url(owner, kind, versions[owner][kind])
        return None

    found: dict[uuid.UUID, ArtworkOut] = {}
    for item in items:
        season = item.parent_id if item.kind == ItemKind.EPISODE else None
        found[item.id] = ArtworkOut(
            poster=first(ArtworkKind.POSTER, item.id, season, item.show_id),
            backdrop=first(ArtworkKind.BACKDROP, item.id, item.show_id),
            logo=first(ArtworkKind.LOGO, item.id, item.show_id),
            thumb=first(ArtworkKind.THUMB, item.id),
        )
    return found


async def _decorations(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    items: Sequence[MediaItem],
) -> _Decorations:
    progress: dict[uuid.UUID, WatchProgress] = {}
    watchlist: set[uuid.UUID] = set()
    if profile_id is not None and items:
        watchlist = set(
            await db.scalars(
                select(WatchlistEntry.item_id).where(
                    WatchlistEntry.profile_id == profile_id,
                    WatchlistEntry.item_id.in_([item.id for item in items]),
                )
            )
        )
    playable = [item.id for item in items if item.kind in PLAYABLE_KINDS]
    if profile_id is not None and playable:
        progress = {
            row.item_id: row
            for row in await db.scalars(
                select(WatchProgress).where(
                    WatchProgress.profile_id == profile_id, WatchProgress.item_id.in_(playable)
                )
            )
        }
    containers = [item.id for item in items if item.kind in CONTAINER_KINDS]
    child_counts: dict[uuid.UUID, int] = {}
    unwatched: dict[uuid.UUID, int] = {}
    if containers:
        rows = await db.execute(
            select(MediaItem.parent_id, func.count())
            .where(MediaItem.parent_id.in_(containers), restriction.where(MediaItem.age_rating))
            .group_by(MediaItem.parent_id)
        )
        child_counts = {parent: count for parent, count in rows if parent is not None}
        open_items = and_(
            MediaItem.kind.in_([ItemKind.EPISODE, ItemKind.TRACK]),
            restriction.where(MediaItem.age_rating),
            ~_completed_by(profile_id),
        )
        shows = [item.id for item in items if item.kind == ItemKind.SHOW]
        if shows:
            rows = await db.execute(
                select(MediaItem.show_id, func.count())
                .where(MediaItem.show_id.in_(shows), open_items)
                .group_by(MediaItem.show_id)
            )
            unwatched.update({show: count for show, count in rows if show is not None})
        parents = [item.id for item in items if item.kind in (ItemKind.SEASON, ItemKind.ALBUM)]
        if parents:
            rows = await db.execute(
                select(MediaItem.parent_id, func.count())
                .where(MediaItem.parent_id.in_(parents), open_items)
                .group_by(MediaItem.parent_id)
            )
            unwatched.update({parent: count for parent, count in rows if parent is not None})
    return _Decorations(progress, child_counts, unwatched, watchlist, await _artwork(db, items))


async def detail(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    item: MediaItem,
    *,
    with_paths: bool,
) -> ItemDetail:
    found = await _decorations(db, restriction, profile_id, [item])
    rows = await db.execute(
        select(MediaVersion, LibraryRoot.path)
        .join(LibraryRoot, LibraryRoot.id == MediaVersion.root_id)
        .where(MediaVersion.item_id == item.id)
        .order_by(
            MediaVersion.part.nulls_first(),
            MediaVersion.height.desc().nulls_last(),
            MediaVersion.relative_path,
        )
    )
    versions = [
        VersionOut.of(version, path=f"{root}/{version.relative_path}" if with_paths else None)
        for version, root in rows
    ]
    return ItemDetail.of_detail(
        item,
        versions=versions,
        progress=found.progress.get(item.id),
        child_count=found.child_counts.get(item.id, 0) if item.kind in CONTAINER_KINDS else None,
        unwatched_count=found.unwatched.get(item.id, 0)
        if item.kind in (ItemKind.SHOW, ItemKind.SEASON, ItemKind.ALBUM)
        else None,
        on_watchlist=item.id in found.watchlist,
        artwork=found.artwork.get(item.id),
        people=await _credits(db, item.id),
        ratings=[
            RatingOut(source=rating.source, value=rating.value, votes=rating.votes)
            for rating in await db.scalars(
                select(ItemRating).where(ItemRating.item_id == item.id).order_by(ItemRating.source)
            )
        ],
    )


_ROLE_ORDER = (PersonRole.CAST, PersonRole.DIRECTOR, PersonRole.CREATOR, PersonRole.WRITER)


async def _credits(db: AsyncSession, item_id: uuid.UUID) -> list[PersonCredit]:
    rows = await db.execute(
        select(ItemPerson, Person)
        .join(Person, Person.id == ItemPerson.person_id)
        .where(ItemPerson.item_id == item_id)
    )
    credits = sorted(list(rows), key=lambda row: (_ROLE_ORDER.index(row[0].role), row[0].position))
    return [
        PersonCredit(
            id=person.id,
            name=person.name,
            role=credit.role,
            character=credit.character,
            image=person_image_url(person.id, person.image_version)
            if person.image_file is not None
            else None,
        )
        for credit, person in credits
    ]


async def home(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    library_ids: Sequence[uuid.UUID],
) -> tuple[list[MediaItem], list[MediaItem], dict[uuid.UUID, list[MediaItem]]]:
    """Continue watching, next up and recently added (per library)."""
    continue_watching: list[MediaItem] = []
    next_up: list[MediaItem] = []
    if profile_id is not None:
        continue_watching = list(
            await db.scalars(
                select(MediaItem)
                .join(WatchProgress, WatchProgress.item_id == MediaItem.id)
                .where(
                    WatchProgress.profile_id == profile_id,
                    WatchProgress.completed.is_(False),
                    WatchProgress.position_seconds > 0,
                    restriction.where(MediaItem.age_rating),
                )
                .order_by(WatchProgress.last_played_at.desc(), MediaItem.id)
                .limit(HOME_ROW_LIMIT)
            )
        )
        next_up = await _next_up(db, restriction, profile_id, {i.id for i in continue_watching})
    recently_added: dict[uuid.UUID, list[MediaItem]] = {}
    for library_id in library_ids:
        recently_added[library_id] = list(
            await db.scalars(
                select(MediaItem)
                .where(
                    MediaItem.library_id == library_id,
                    MediaItem.kind.in_(
                        [ItemKind.MOVIE, ItemKind.EPISODE, ItemKind.ALBUM, ItemKind.VIDEO]
                    ),
                    restriction.where(MediaItem.age_rating),
                )
                .order_by(MediaItem.created_at.desc(), MediaItem.id.desc())
                .limit(HOME_ROW_LIMIT)
            )
        )
    return continue_watching, next_up, recently_added


async def _next_up(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID,
    exclude: set[uuid.UUID],
) -> list[MediaItem]:
    """For shows watched recently: the first episode after the last one completed."""
    latest = (
        select(MediaItem.show_id, func.max(WatchProgress.last_played_at).label("played"))
        .join(WatchProgress, WatchProgress.item_id == MediaItem.id)
        .where(
            WatchProgress.profile_id == profile_id,
            WatchProgress.completed.is_(True),
            MediaItem.kind == ItemKind.EPISODE,
        )
        .group_by(MediaItem.show_id)
        .order_by(func.max(WatchProgress.last_played_at).desc())
        .limit(HOME_ROW_LIMIT)
    )
    found: list[MediaItem] = []
    for show_id, _ in (await db.execute(latest)).all():
        last = await db.execute(
            select(MediaItem.season_number, MediaItem.episode_number)
            .join(WatchProgress, WatchProgress.item_id == MediaItem.id)
            .where(
                MediaItem.show_id == show_id,
                WatchProgress.profile_id == profile_id,
                WatchProgress.completed.is_(True),
            )
            .order_by(WatchProgress.last_played_at.desc())
            .limit(1)
        )
        season, episode = last.one()
        candidate = await db.scalar(
            select(MediaItem)
            .where(
                MediaItem.show_id == show_id,
                MediaItem.kind == ItemKind.EPISODE,
                restriction.where(MediaItem.age_rating),
                tuple_(
                    func.coalesce(MediaItem.season_number, 0),
                    func.coalesce(MediaItem.episode_number, 0),
                )
                > tuple_(season or 0, episode or 0),
                ~_completed_by(profile_id),
            )
            .order_by(
                MediaItem.season_number.nulls_first(),
                MediaItem.episode_number.nulls_first(),
                MediaItem.id,
            )
            .limit(1)
        )
        if candidate is not None and candidate.id not in exclude:
            found.append(candidate)
    return found


def announce_items(
    db: AsyncSession, library_id: uuid.UUID, item_ids: list[uuid.UUID], ratings: set[int | None]
) -> None:
    for rating in ratings:
        publish_after_commit(
            db,
            Event(
                ITEMS_CHANGED,
                {"library_id": library_id, "item_ids": item_ids, "change": "updated"},
                Audience.for_content(rating),
            ),
        )


async def update_item(
    db: AsyncSession,
    principal: Principal,
    origin: RequestOrigin,
    item_id: uuid.UUID,
    changes: dict[str, Any],
) -> MediaItem:
    item = await db.get(MediaItem, item_id, with_for_update=True, populate_existing=True)
    if item is None:
        raise ItemNotFoundError
    if "age_rating" in changes and item.kind not in RATED_KINDS:
        raise AgeRatingInheritedError
    old_rating = item.age_rating
    audit: dict[str, Any] = {}
    for field, value in changes.items():
        if field == "title" and value is None:
            continue
        current = getattr(item, field)
        if field == "genres":
            value = list(dict.fromkeys(value or []))
            current = list(current)
        if value != current:
            audit[field] = {"from": current, "to": value}
            setattr(item, field, value)
    if "title" in audit and "sort_title" not in changes:
        item.sort_title = sort_title(item.title)
    if not audit:
        return item
    item.metadata_state = MetadataState.MANUAL
    if "age_rating" in audit:
        await propagate_rating(db, item)
    record_audit_event(
        db,
        "item.updated",
        actor_user_id=principal.user_id,
        target_type="media_item",
        target_id=item.id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
        details={key: value for key, value in audit.items() if key != "overview"},
    )
    announce_items(db, item.library_id, [item.id], {old_rating, item.age_rating})
    await db.commit()
    await db.refresh(item)
    return item


async def propagate_rating(db: AsyncSession, item: MediaItem) -> None:
    """Seasons and episodes follow their show; tracks their album; albums and
    tracks their artist. An episode whose own ``.nfo`` rates it higher keeps
    that rating (``library.scan.inherited_rating``)."""
    # GREATEST ignores NULL: no own rating means the show's.
    rating = func.greatest(literal(item.age_rating, SmallInteger), MediaItem.own_age_rating)
    if item.kind == ItemKind.SHOW:
        condition: ColumnElement[bool] = MediaItem.show_id == item.id
    elif item.kind == ItemKind.ALBUM:
        condition = MediaItem.parent_id == item.id
    elif item.kind == ItemKind.ARTIST:
        albums = select(MediaItem.id).where(MediaItem.parent_id == item.id).scalar_subquery()
        condition = or_(MediaItem.parent_id == item.id, MediaItem.parent_id.in_(albums))
    else:
        return
    await db.execute(
        update(MediaItem)
        .where(condition)
        .values(age_rating=rating)
        .execution_options(synchronize_session=False)
    )


def _is_complete(position: float, duration: float | None) -> bool:
    if not duration or duration <= 0:
        return False
    return (
        position >= duration * COMPLETION_SHARE
        or duration - position <= COMPLETION_REMAINING_SECONDS
    )


def _announce_progress(
    db: AsyncSession,
    principal: Principal,
    profile_id: uuid.UUID,
    item: MediaItem,
    position: float,
    completed: bool,
) -> None:
    # Only the sockets where this profile is active, and only while it may
    # still see the item (Security LIB-3): another profile of the account, a
    # child profile above all, learns nothing about what was played.
    publish_after_commit(
        db,
        Event(
            PROGRESS_UPDATED,
            {
                "profile_id": profile_id,
                "item_id": item.id,
                "position_seconds": position,
                "completed": completed,
            },
            Audience.for_profile(principal.user_id, profile_id, item.age_rating),
        ),
    )


def require_profile(principal: Principal) -> uuid.UUID:
    """Watch progress belongs to a profile: one must be active."""
    if principal.session.profile_id is None:
        raise ProfileRequiredError
    return principal.session.profile_id


async def set_progress(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    item_id: uuid.UUID,
    body: ProgressUpdate,
) -> WatchProgress:
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, item_id)
    if item.kind not in PLAYABLE_KINDS:
        raise NotPlayableError
    now = datetime.now(UTC)
    played_at = min(body.played_at or now, now)
    completed = (
        body.completed
        if body.completed is not None
        else _is_complete(body.position_seconds, item.duration_seconds)
    )
    statement = insert(WatchProgress).values(
        profile_id=profile_id,
        item_id=item.id,
        position_seconds=body.position_seconds,
        completed=completed,
        play_count=1 if completed else 0,
        last_played_at=played_at,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[WatchProgress.profile_id, WatchProgress.item_id],
        set_={
            "position_seconds": statement.excluded.position_seconds,
            "completed": statement.excluded.completed,
            "play_count": WatchProgress.play_count
            + case(
                (and_(statement.excluded.completed, ~WatchProgress.completed), 1),
                else_=0,
            ),
            "last_played_at": statement.excluded.last_played_at,
            "updated_at": func.now(),
        },
        # An older report (an offline client syncing late) never overwrites a newer one.
        where=WatchProgress.last_played_at <= statement.excluded.last_played_at,
    )
    result = await db.execute(statement.returning(WatchProgress.item_id))
    if result.first() is not None:
        _announce_progress(db, principal, profile_id, item, body.position_seconds, completed)
    await db.commit()
    stored = await db.get_one(WatchProgress, (profile_id, item.id), populate_existing=True)
    return stored


async def _playable_below(
    db: AsyncSession, restriction: ContentRestriction, item: MediaItem
) -> list[uuid.UUID]:
    if item.kind in PLAYABLE_KINDS:
        return [item.id]
    if item.kind == ItemKind.SHOW:
        condition: ColumnElement[bool] = MediaItem.show_id == item.id
    elif item.kind == ItemKind.ARTIST:
        albums = select(MediaItem.id).where(MediaItem.parent_id == item.id).scalar_subquery()
        condition = MediaItem.parent_id.in_(albums)
    else:
        condition = MediaItem.parent_id == item.id
    return list(
        await db.scalars(
            select(MediaItem.id).where(
                condition,
                MediaItem.kind.in_(list(PLAYABLE_KINDS)),
                restriction.where(MediaItem.age_rating),
            )
        )
    )


async def mark_watched(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    item_id: uuid.UUID,
) -> None:
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, item_id)
    targets = await _playable_below(db, restriction, item)
    if targets:
        now = datetime.now(UTC)
        statement = insert(WatchProgress).values(
            [
                {
                    "profile_id": profile_id,
                    "item_id": target,
                    "position_seconds": 0.0,
                    "completed": True,
                    "play_count": 1,
                    "last_played_at": now,
                }
                for target in targets
            ]
        )
        statement = statement.on_conflict_do_update(
            index_elements=[WatchProgress.profile_id, WatchProgress.item_id],
            set_={
                "position_seconds": 0.0,
                "completed": True,
                "play_count": WatchProgress.play_count
                + case((WatchProgress.completed, 0), else_=1),
                "last_played_at": now,
                "updated_at": func.now(),
            },
        )
        await db.execute(statement)
    _announce_progress(db, principal, profile_id, item, 0.0, True)
    await db.commit()


async def clear_progress(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    item_id: uuid.UUID,
) -> None:
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, item_id)
    targets = await _playable_below(db, restriction, item)
    if targets:
        await db.execute(
            delete(WatchProgress).where(
                WatchProgress.profile_id == profile_id, WatchProgress.item_id.in_(targets)
            )
        )
    _announce_progress(db, principal, profile_id, item, 0.0, False)
    await db.commit()
