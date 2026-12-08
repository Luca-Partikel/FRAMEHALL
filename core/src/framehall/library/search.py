"""Search: titles, people, years, genres and suggestions (``GET /api/v1/search``).

Contract: ``handoff/apple/contracts/search.md`` (v0.3). Titles and names are
compared in their folded form (``framehall_fold()`` in the database: no case,
accents or punctuation), so the query and the stored text are folded by the
same function. Everything respects the profile's content restriction.

When fewer than three titles match, the search suggests others:

- with ``suggest=true`` and lookups on, the query is looked up at the first
  metadata provider (:class:`TitleLookups`: only the query text is sent, at
  most 20 lookups per account and 30 per server a minute, 2 s, cached for a
  day per account) and library titles like the one found are scored by
  :func:`framehall.metadata.similar.suggest`;
- otherwise titles that are spelled alike ("did you mean").

The query text is never logged or stored (Security MS-2): the cache key is a
hash, and log lines carry no query. Each account has its own cache (SE-1): a
cached answer comes back faster than a lookup, which would otherwise tell
an account what others on the server searched for.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Final, cast

import anyio
import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import ColumnElement, String, and_, case, distinct, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from framehall.api.errors import AppError
from framehall.auth.rate_limit import (
    Limit,
    RateLimiter,
    RateLimiterUnavailableError,
)
from framehall.config import Settings
from framehall.library import items as item_service
from framehall.library import matching
from framehall.library.artwork import person_image_url
from framehall.library.item_schemas import ItemSummary
from framehall.library.models import ItemKind, ItemPerson, MediaItem, Person, PersonRole
from framehall.library.search_schemas import (
    GenreResult,
    LookedUp,
    PersonItem,
    PersonPage,
    PersonResult,
    SearchResults,
    Suggestion,
    SuggestionReason,
    Suggestions,
    YearResult,
)
from framehall.metadata.genres import genre_keys, genre_keys_of, genre_name
from framehall.metadata.models import Details, MediaType
from framehall.metadata.providers import MetadataProviderError, lookup_title
from framehall.metadata.providers.lookup import MIN_QUERY_LENGTH
from framehall.metadata.search import year_range
from framehall.metadata.similar import (
    ProfilePerson,
    Role,
    TitleProfile,
    profile_from_details,
    suggest,
)
from framehall.metadata.similar import Reason as SimilarReason
from framehall.profiles.restrictions import ContentRestriction

log = structlog.get_logger(__name__)

MAX_QUERY_LENGTH: Final = 100
DEFAULT_SECTION_LIMIT: Final = 20
MAX_SECTION_LIMIT: Final = 50
# Kinds that search finds by title; episodes only on an exact title.
SEARCH_KINDS: Final = (ItemKind.MOVIE, ItemKind.SHOW, ItemKind.VIDEO)
# Kinds whose credits count for a person (an episode's for its show).
CREDITED_KINDS: Final = (
    ItemKind.MOVIE,
    ItemKind.SHOW,
    ItemKind.VIDEO,
    ItemKind.SEASON,
    ItemKind.EPISODE,
)
MAX_EPISODES: Final = 5
MAX_PEOPLE: Final = 5
PERSON_ITEMS: Final = 12
# Fewer title matches than this: suggestions.
SUGGEST_BELOW: Final = 3
MAX_SUGGESTIONS: Final = 12
# Spelling needs a few letters to compare.
MIN_SPELLING_LENGTH: Final = 3
# Library titles compared with a looked-up title (pre-selected in SQL, MS-2).
MAX_CANDIDATES: Final = 1500
ROLE_ORDER: Final = (PersonRole.DIRECTOR, PersonRole.CREATOR, PersonRole.WRITER, PersonRole.CAST)

LOOKUP_TIMEOUT_SECONDS: Final = 2.0
LOOKUP_CACHE_SECONDS: Final = 24 * 60 * 60
LOOKUP_CACHE_PREFIX: Final = "framehall:search:lookup:"
LOOKUPS_PER_ACCOUNT: Final = Limit("search-lookup-account", attempts=20, window_seconds=60)
# One lookup is up to 4 searches and 1 details request at the provider; this
# keeps a shared TMDB key and TVmaze's per-address limit safe (MS-2).
LOOKUPS_PER_SERVER: Final = Limit("search-lookup-server", attempts=30, window_seconds=60)
_SERVER: Final = "server"


class PersonNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "person_not_found", "There is no person with this id.")


def fold(value: Any) -> ColumnElement[str]:
    """SQL: the folded form of a text (migration ``e6f674e4b4e9``)."""
    return cast(ColumnElement[str], func.framehall_fold(value))


async def folded(db: AsyncSession, text: str) -> str:
    """``text`` folded by the database, so that both sides of a comparison agree."""
    return await db.scalar(select(fold(literal(text, String)))) or ""


def _escape_like(text: str) -> str:
    # Folding turns % _ and \ into spaces already; this keeps it safe regardless.
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _rank(columns: Sequence[ColumnElement[str]], query: str) -> ColumnElement[int]:
    """SQL: 0 exact, 1 prefix, 2 word start, 3 anywhere else."""
    pattern = _escape_like(query)
    return case(
        (or_(*(column == query for column in columns)), 0),
        (or_(*(column.like(f"{pattern}%", escape="\\") for column in columns)), 1),
        (or_(*(column.like(f"% {pattern}%", escape="\\") for column in columns)), 2),
        else_=3,
    )


def _contains(columns: Sequence[ColumnElement[str]], query: str) -> ColumnElement[bool]:
    pattern = f"%{_escape_like(query)}%"
    return or_(*(column.like(pattern, escape="\\") for column in columns))


def _newest_first() -> tuple[Any, ...]:
    return (MediaItem.year.desc().nulls_last(), MediaItem.sort_title, MediaItem.id)


# Looking a query up at a provider ------------------------------------------


@dataclass(frozen=True, slots=True)
class LookupResult:
    """What a provider knows about the title a query names, as search needs it."""

    provider: str
    profile: TitleProfile
    # Genre names in the server's metadata language, as items store them.
    genre_names: tuple[str, ...] = ()
    # Age rating from the certification in the server's metadata country.
    age_rating: int | None = None

    def to_json(self) -> str:
        profile = self.profile
        return json.dumps(
            {
                "provider": self.provider,
                "media_type": profile.media_type.value,
                "title": profile.title,
                "year": profile.year,
                "genres": sorted(profile.genres),
                "people": [[p.role, p.name, p.tmdb_id] for p in profile.people],
                "keywords": sorted(profile.keywords),
                "tmdb_id": profile.tmdb_id,
                "genre_names": list(self.genre_names),
                "age_rating": self.age_rating,
            },
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, raw: str | bytes) -> LookupResult:
        data = json.loads(raw)
        profile = TitleProfile(
            media_type=MediaType(data["media_type"]),
            title=str(data["title"]),
            year=data["year"],
            genres=frozenset(data["genres"]),
            people=tuple(
                ProfilePerson(cast(Role, role), str(name), tmdb_id)
                for role, name, tmdb_id in data["people"]
            ),
            keywords=frozenset(data["keywords"]),
            tmdb_id=data["tmdb_id"],
        )
        return cls(
            provider=str(data["provider"]),
            profile=profile,
            genre_names=tuple(data["genre_names"]),
            age_rating=data["age_rating"],
        )

    @classmethod
    def of(cls, details: Details, country: str) -> LookupResult:
        return cls(
            provider=details.provider,
            profile=profile_from_details(details),
            genre_names=tuple(name for name in details.genres if name)[:20],
            age_rating=details.age_rating(country),
        )


@dataclass
class TitleLookups:
    """Provider lookups for search, with their limits and a day-long cache."""

    settings: Settings
    redis: Redis
    limiter: RateLimiter
    # Set by find(): whether the last answer came from the cache (tests).
    last_cached: bool = field(default=False, init=False)

    @property
    def enabled(self) -> bool:
        return self.settings.search_lookups and bool(self.settings.active_metadata_providers)

    def _cache_key(self, query: str, account: uuid.UUID) -> str:
        settings = self.settings
        parts = [
            str(account),
            ",".join(settings.active_metadata_providers),
            settings.metadata_language,
            settings.metadata_country,
            " ".join(query.casefold().split()),
        ]
        digest = hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()
        return LOOKUP_CACHE_PREFIX + digest

    async def _cached(self, key: str) -> tuple[bool, LookupResult | None]:
        try:
            raw = await self.redis.get(key)
        except RedisError as exc:
            log.warning("search_lookup_cache_unavailable", error=type(exc).__name__)
            return False, None
        if raw is None:
            return False, None
        try:
            data = json.loads(raw)
            if data.get("found") is False:
                return True, None
            return True, LookupResult.from_json(raw)
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("search_lookup_cache_invalid", error=type(exc).__name__)
            return False, None

    async def _store(self, key: str, result: LookupResult | None) -> None:
        value = result.to_json() if result is not None else '{"found":false}'
        try:
            await self.redis.set(key, value, ex=LOOKUP_CACHE_SECONDS)
        except RedisError as exc:
            log.warning("search_lookup_cache_unavailable", error=type(exc).__name__)

    async def _allowed(self, account: uuid.UUID) -> bool:
        try:
            for limit, subject in (
                (LOOKUPS_PER_ACCOUNT, str(account)),
                (LOOKUPS_PER_SERVER, _SERVER),
            ):
                count, _ = await self.limiter.count(limit, subject)
                if count > limit.attempts:
                    log.info("search_lookup_limited", limit=limit.name)
                    return False
        except RateLimiterUnavailableError:
            return False
        return True

    async def find(self, query: str, account: uuid.UUID) -> LookupResult | None:
        """The title ``query`` names at the first provider, or ``None`` (also when
        lookups are off, limited, slow or failing: search then suggests by spelling)."""
        self.last_cached = False
        if not self.enabled or len("".join(query.split())) < MIN_QUERY_LENGTH:
            return None
        key = self._cache_key(query, account)
        hit, cached = await self._cached(key)
        if hit:
            self.last_cached = True
            return cached
        if not await self._allowed(account):
            return None
        try:
            async with asyncio.timeout(LOOKUP_TIMEOUT_SECONDS):
                async with matching.open_providers(self.settings) as providers:
                    details = await lookup_title(
                        query, providers.order, language=self.settings.metadata_language
                    )
        except TimeoutError:
            log.info("search_lookup_timed_out")
            return None
        except MetadataProviderError as exc:
            log.warning("search_lookup_failed", error=type(exc).__name__)
            return None
        result = LookupResult.of(details, self.settings.metadata_country) if details else None
        await self._store(key, result)
        return result


# Sections --------------------------------------------------------------------


async def _titles(
    db: AsyncSession, restriction: ContentRestriction, query: str, limit: int
) -> list[MediaItem]:
    columns = [fold(MediaItem.title), fold(MediaItem.original_title)]
    found = list(
        await db.scalars(
            select(MediaItem)
            .where(
                restriction.where(MediaItem.age_rating),
                MediaItem.kind.in_(SEARCH_KINDS),
                _contains(columns, query),
            )
            .order_by(_rank(columns, query), MediaItem.sort_title, *_newest_first())
            .limit(limit)
        )
    )
    episodes = list(
        await db.scalars(
            select(MediaItem)
            .where(
                restriction.where(MediaItem.age_rating),
                MediaItem.kind == ItemKind.EPISODE,
                fold(MediaItem.title) == query,
            )
            .order_by(
                MediaItem.show_id,
                MediaItem.season_number.nulls_last(),
                MediaItem.episode_number.nulls_last(),
                MediaItem.id,
            )
            .limit(MAX_EPISODES)
        )
    )
    if not episodes:
        return found
    seen = {item.id for item in found}
    show_ids = {episode.show_id for episode in episodes if episode.show_id not in seen}
    shows = {
        show.id: show
        for show in await db.scalars(
            select(MediaItem).where(
                MediaItem.id.in_(show_ids), restriction.where(MediaItem.age_rating)
            )
        )
    }
    for episode in episodes:
        show = shows.get(episode.show_id) if episode.show_id is not None else None
        if show is not None and show.id not in seen:
            found.append(show)
            seen.add(show.id)
        found.append(episode)
    return found


@dataclass
class _PersonHits:
    person: Person
    owners: list[uuid.UUID] = field(default_factory=list)
    roles: dict[uuid.UUID, set[PersonRole]] = field(default_factory=dict)
    characters: dict[uuid.UUID, str] = field(default_factory=dict)

    def known_for(self) -> PersonRole:
        counts = {role: 0 for role in ROLE_ORDER}
        for roles in self.roles.values():
            for role in roles:
                counts[role] += 1
        return max(ROLE_ORDER, key=lambda role: (counts[role], -ROLE_ORDER.index(role)))


def _owner() -> ColumnElement[uuid.UUID]:
    """SQL: the item a credit counts for (an episode's or season's show)."""
    return cast(ColumnElement[uuid.UUID], func.coalesce(MediaItem.show_id, MediaItem.id))


async def _credits(
    db: AsyncSession, restriction: ContentRestriction, people: Sequence[Person]
) -> dict[uuid.UUID, _PersonHits]:
    """Each person's visible items (shows for episode credits), newest first."""
    hits = {person.id: _PersonHits(person) for person in people}
    if not hits:
        return hits
    owner = _owner()
    rows = await db.execute(
        select(ItemPerson.person_id, owner, ItemPerson.role, ItemPerson.character)
        .join(MediaItem, MediaItem.id == ItemPerson.item_id)
        .where(
            ItemPerson.person_id.in_(list(hits)),
            MediaItem.kind.in_(CREDITED_KINDS),
            restriction.where(MediaItem.age_rating),
        )
        .order_by(ItemPerson.role, ItemPerson.position)
    )
    owners: set[uuid.UUID] = set()
    for person_id, owner_id, role, character in rows:
        entry = hits[person_id]
        entry.roles.setdefault(owner_id, set()).add(role)
        if character and role == PersonRole.CAST:
            entry.characters.setdefault(owner_id, character)
        owners.add(owner_id)
    # Owners the profile may see (a show can be hidden while an episode is not).
    visible = list(
        await db.scalars(
            select(MediaItem.id)
            .where(MediaItem.id.in_(owners), restriction.where(MediaItem.age_rating))
            .order_by(*_newest_first())
        )
    )
    for entry in hits.values():
        entry.owners = [item_id for item_id in visible if item_id in entry.roles]
        entry.roles = {item_id: entry.roles[item_id] for item_id in entry.owners}
    return hits


async def _people(
    db: AsyncSession, restriction: ContentRestriction, query: str
) -> list[_PersonHits]:
    name = fold(Person.name)
    count = func.count(distinct(_owner()))
    people = list(
        await db.scalars(
            select(Person)
            .join(ItemPerson, ItemPerson.person_id == Person.id)
            .join(MediaItem, MediaItem.id == ItemPerson.item_id)
            .where(
                _contains([name], query),
                MediaItem.kind.in_(CREDITED_KINDS),
                restriction.where(MediaItem.age_rating),
            )
            .group_by(Person.id)
            .order_by(_rank([name], query), count.desc(), Person.name, Person.id)
            .limit(MAX_PEOPLE)
        )
    )
    hits = await _credits(db, restriction, people)
    return [hits[person.id] for person in people if hits[person.id].owners]


async def _years(
    db: AsyncSession, restriction: ContentRestriction, span: tuple[int, int], limit: int
) -> list[MediaItem]:
    return list(
        await db.scalars(
            select(MediaItem)
            .where(
                restriction.where(MediaItem.age_rating),
                MediaItem.kind.in_(SEARCH_KINDS),
                MediaItem.year.between(*span),
            )
            .order_by(*_newest_first())
            .limit(limit)
        )
    )


async def _genre(
    db: AsyncSession,
    restriction: ContentRestriction,
    q: str,
    query: str,
    limit: int,
    language: str,
) -> tuple[str, list[MediaItem]] | None:
    """Items of the genre ``q`` names: a genre of the library spelt alike, or one
    with the same key in another language (``Krimi`` finds ``Crime``)."""
    names = (
        select(func.unnest(MediaItem.genres).label("name"))
        .where(restriction.where(MediaItem.age_rating), MediaItem.kind.in_(SEARCH_KINDS))
        .subquery()
    )
    rows = (await db.execute(select(names.c.name, fold(names.c.name)).distinct())).all()
    keys = set(genre_keys(q))
    exact = sorted(name for name, folded_name in rows if folded_name == query)
    matched = [
        name
        for name, folded_name in rows
        if folded_name == query or (keys and keys & set(genre_keys(name)))
    ]
    if not matched:
        return None
    shown = exact[0] if exact else genre_name(sorted(keys)[0], language)
    found = list(
        await db.scalars(
            select(MediaItem)
            .where(
                restriction.where(MediaItem.age_rating),
                MediaItem.kind.in_(SEARCH_KINDS),
                MediaItem.genres.overlap(matched),
            )
            .order_by(*_newest_first())
            .limit(limit)
        )
    )
    return shown, found


async def _spelling(
    db: AsyncSession,
    restriction: ContentRestriction,
    query: str,
    exclude: Iterable[uuid.UUID],
) -> list[MediaItem]:
    """Titles spelled like the query: trigram similarity of the whole title, or of
    the query with a part of it ("Godfathr" and "The Godfather Part II")."""
    if len(query.replace(" ", "")) < MIN_SPELLING_LENGTH:
        return []
    title, original = fold(MediaItem.title), fold(MediaItem.original_title)
    score = func.greatest(
        func.similarity(title, query),
        func.word_similarity(query, title),
        func.coalesce(func.similarity(original, query), 0),
        func.coalesce(func.word_similarity(query, original), 0),
    )
    return list(
        await db.scalars(
            select(MediaItem)
            .where(
                restriction.where(MediaItem.age_rating),
                MediaItem.kind.in_(SEARCH_KINDS),
                MediaItem.id.not_in(list(exclude)),
                or_(
                    title.op("%")(query),
                    title.op("%>")(query),
                    original.op("%")(query),
                    original.op("%>")(query),
                ),
            )
            .order_by(score.desc(), MediaItem.sort_title, MediaItem.id)
            .limit(MAX_SUGGESTIONS)
        )
    )


async def _candidates(
    db: AsyncSession,
    restriction: ContentRestriction,
    found: LookupResult,
    exclude: set[uuid.UUID],
) -> list[tuple[uuid.UUID, TitleProfile]]:
    """Visible movies and shows that can score at all: sharing a person, a genre
    or the provider entry with the looked-up title (pre-selected in SQL, MS-2)."""
    target = found.profile
    names = [person.name for person in target.people]
    folded_names: list[str] = []
    if names:
        row = (await db.execute(select(*(fold(literal(name, String)) for name in names)))).one()
        folded_names = [value for value in row if value]
    person_ids = [person.tmdb_id for person in target.people if person.tmdb_id]
    credited = aliased(MediaItem)
    by_person = (
        select(func.coalesce(credited.show_id, credited.id))
        .join(ItemPerson, ItemPerson.item_id == credited.id)
        .join(Person, Person.id == ItemPerson.person_id)
        .where(
            or_(
                and_(Person.provider == found.provider, Person.provider_id.in_(person_ids)),
                fold(Person.name).in_(folded_names),
            )
        )
    )
    genre_names = list(
        dict.fromkeys(
            [
                *found.genre_names,
                *(genre_name(key, "en") for key in target.genres),
            ]
        )
    )
    conditions: list[ColumnElement[bool]] = [MediaItem.id.in_(by_person)]
    if genre_names:
        conditions.append(MediaItem.genres.overlap(genre_names))
    if target.tmdb_id:
        conditions.append(MediaItem.external_ids["tmdb"].astext == target.tmdb_id)
    items = list(
        await db.scalars(
            select(MediaItem)
            .where(
                restriction.where(MediaItem.age_rating),
                MediaItem.kind.in_([ItemKind.MOVIE, ItemKind.SHOW]),
                MediaItem.id.not_in(list(exclude)),
                or_(*conditions),
            )
            .order_by(case((MediaItem.id.in_(by_person), 0), else_=1), MediaItem.id)
            .limit(MAX_CANDIDATES)
        )
    )
    people: dict[uuid.UUID, list[ProfilePerson]] = {item.id: [] for item in items}
    if items:
        rows = await db.execute(
            select(
                ItemPerson.item_id,
                ItemPerson.role,
                Person.name,
                Person.provider,
                Person.provider_id,
            )
            .join(Person, Person.id == ItemPerson.person_id)
            .where(ItemPerson.item_id.in_(list(people)))
            .order_by(ItemPerson.item_id, ItemPerson.role, ItemPerson.position)
        )
        for item_id, role, name, provider, provider_id in rows:
            person_id = provider_id if provider == found.provider else None
            people[item_id].append(ProfilePerson(role.value, name, person_id))
    profiles: list[tuple[uuid.UUID, TitleProfile]] = []
    for item in items:
        tmdb_id = item.external_ids.get("tmdb")
        profiles.append(
            (
                item.id,
                TitleProfile(
                    media_type=MediaType.MOVIE if item.kind == ItemKind.MOVIE else MediaType.SHOW,
                    title=item.title,
                    year=item.year,
                    genres=frozenset(genre_keys_of(item.genres)),
                    people=tuple(people[item.id]),
                    tmdb_id=tmdb_id if isinstance(tmdb_id, str) else None,
                ),
            )
        )
    return profiles


def _reason(reason: SimilarReason, language: str) -> SuggestionReason:
    match reason.kind:
        case "person":
            return SuggestionReason(
                kind="person",
                role=PersonRole(reason.role) if reason.role else None,
                name=reason.name,
            )
        case "genre":
            return SuggestionReason(kind="genre", name=reason.label(language))
        case "keyword":
            return SuggestionReason(kind="keyword", name=reason.name)
        case _:
            return SuggestionReason(kind=reason.kind)


# The endpoint ----------------------------------------------------------------


@dataclass
class _Collected:
    """Every item a response mentions, turned into summaries in one go."""

    items: dict[uuid.UUID, MediaItem] = field(default_factory=dict)

    def add(self, items: Iterable[MediaItem]) -> list[uuid.UUID]:
        ids = []
        for item in items:
            self.items.setdefault(item.id, item)
            ids.append(item.id)
        return ids

    async def summaries(
        self,
        db: AsyncSession,
        restriction: ContentRestriction,
        profile_id: uuid.UUID | None,
    ) -> dict[uuid.UUID, ItemSummary]:
        found = list(self.items.values())
        made = await item_service.summaries(db, restriction, profile_id, found)
        return {item.id: summary for item, summary in zip(found, made, strict=True)}


async def search(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    q: str,
    *,
    limit: int = DEFAULT_SECTION_LIMIT,
    lookups: TitleLookups | None = None,
    account: uuid.UUID,
    language: str,
) -> SearchResults:
    """Every section of a search. ``q`` is trimmed and at most
    :data:`MAX_QUERY_LENGTH` characters long (the endpoint checks)."""
    query = await folded(db, q)
    collected = _Collected()
    titles = await _titles(db, restriction, query, limit) if query else []
    title_ids = collected.add(titles)
    people = await _people(db, restriction, query) if query else []
    person_items: dict[uuid.UUID, list[uuid.UUID]] = {}
    for hits in people:
        shown = hits.owners[:PERSON_ITEMS]
        rows = {
            item.id: item
            for item in await db.scalars(select(MediaItem).where(MediaItem.id.in_(shown)))
        }
        person_items[hits.person.id] = collected.add(rows[item_id] for item_id in shown)
    span = year_range(q)
    year_ids = collected.add(await _years(db, restriction, span, limit)) if span else []
    genre = await _genre(db, restriction, q, query, limit, language) if query else None
    genre_ids = collected.add(genre[1]) if genre else []

    looked_up: LookedUp | None = None
    suggestion_rows: list[tuple[MediaItem, list[SuggestionReason]]] = []
    wants_suggestions = len(titles) < SUGGEST_BELOW
    if wants_suggestions:
        exclude = set(title_ids)
        result: LookupResult | None = None
        if lookups is not None and lookups.enabled:
            # No database connection is held while the provider answers.
            await db.commit()
            result = await lookups.find(q, account)
            if (
                result is not None
                and not restriction.unrestricted
                and (result.age_rating is None or not restriction.allows(result.age_rating))
            ):
                # A restricted profile sees a looked-up title only when its
                # certification fits; a missing one does not (MS-2).
                result = None
        if result is not None:
            target = result.profile
            candidates = await _candidates(db, restriction, result, exclude)
            ranked = await anyio.to_thread.run_sync(
                partial(suggest, target, candidates, limit=MAX_SUGGESTIONS)
            )
            rows = {
                item.id: item
                for item in await db.scalars(
                    select(MediaItem).where(MediaItem.id.in_([entry.key for entry in ranked]))
                )
            }
            suggestion_rows = [
                (rows[entry.key], [_reason(reason, language) for reason in entry.because])
                for entry in ranked
                if entry.key in rows
            ]
            looked_up = LookedUp(
                title=target.title,
                year=target.year,
                kind="movie" if target.media_type == MediaType.MOVIE else "show",
                provider=result.provider,
            )
        elif query:
            suggestion_rows = [
                (item, [SuggestionReason(kind="spelling")])
                for item in await _spelling(db, restriction, query, exclude)
            ]
        collected.add(item for item, _ in suggestion_rows)

    summaries = await collected.summaries(db, restriction, profile_id)
    return SearchResults(
        q=q,
        items=[summaries[item_id] for item_id in title_ids],
        people=[
            PersonResult(
                id=hits.person.id,
                name=hits.person.name,
                image=_image(hits.person),
                known_for=hits.known_for(),
                item_count=len(hits.owners),
                items=[summaries[item_id] for item_id in person_items[hits.person.id]],
            )
            for hits in people
        ],
        year=YearResult(
            from_=span[0], to=span[1], items=[summaries[item_id] for item_id in year_ids]
        )
        if span and year_ids
        else None,
        genre=GenreResult(name=genre[0], items=[summaries[item_id] for item_id in genre_ids])
        if genre and genre_ids
        else None,
        suggestions=Suggestions(
            looked_up=looked_up,
            items=[
                Suggestion(item=summaries[item.id], because=because)
                for item, because in suggestion_rows
            ],
        )
        if wants_suggestions
        else None,
    )


def _image(person: Person) -> str | None:
    if person.image_file is None:
        return None
    return person_image_url(person.id, person.image_version)


async def person_page(
    db: AsyncSession,
    restriction: ContentRestriction,
    profile_id: uuid.UUID | None,
    person_id: uuid.UUID,
) -> PersonPage:
    """A person with every item the profile may see; 404 when there is none."""
    person = await db.get(Person, person_id)
    if person is None:
        raise PersonNotFoundError
    hits = (await _credits(db, restriction, [person]))[person.id]
    if not hits.owners:
        raise PersonNotFoundError
    rows = {
        item.id: item
        for item in await db.scalars(select(MediaItem).where(MediaItem.id.in_(hits.owners)))
    }
    found = [rows[item_id] for item_id in hits.owners]
    made = await item_service.summaries(db, restriction, profile_id, found)
    return PersonPage(
        id=person.id,
        name=person.name,
        image=_image(person),
        known_for=hits.known_for(),
        items=[
            PersonItem(
                item=summary,
                roles=sorted(hits.roles[item.id], key=ROLE_ORDER.index),
                character=hits.characters.get(item.id),
            )
            for item, summary in zip(found, made, strict=True)
        ],
    )
