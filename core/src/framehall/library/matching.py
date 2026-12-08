"""Matching library items at metadata providers and keeping what they know (WP-B11).

The ``library.metadata`` job (``framehall.library.jobs.METADATA``) runs on
the ``metadata`` queue. For one library it:

1. identifies movies and shows that are not matched yet at the configured
   providers (TMDB first, TVmaze for shows), with the ids from file names
   and ``.nfo`` files first, then a title search
   (``framehall.metadata.providers.identify``);
2. applies the matched entry's details: title, overview, tagline, runtime,
   genres, studios, certification, ratings, cast and crew;
3. for shows, applies the seasons and episodes present in the library;
4. downloads posters, backdrops, logos, episode stills and photos of people
   into the artwork store (``framehall.library.artwork``).

Rules:

- Items an administrator edited (``manual``) are left alone, unless the
  administrator picks a match for one.
- An item whose own ``.nfo`` locks it keeps its text. The provider still
  adds artwork, people and ratings, and may raise its age rating but never
  lower it; nor may a lock protect it (Security MN-5).
- Unmatched items are tried again after a week; uncertain matches wait for
  an administrator (``match_candidates``).
- Provider text is plain text; the provider models strip HTML (MN-3).
- Network work happens outside database transactions; each item is applied
  in one short transaction, so a failure keeps what was done before it.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

import structlog
from sqlalchemy import and_, delete, exists, or_, select
from sqlalchemy.exc import DataError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from framehall.config import Settings
from framehall.jobs.types import JobContext, JobError, PermanentJobError
from framehall.library import artwork as store
from framehall.library.items import announce_items, propagate_rating
from framehall.library.jobs import METADATA, MetadataPayload, MetadataResult
from framehall.library.local_artwork import is_local
from framehall.library.models import (
    MAX_MATCH_CANDIDATES,
    TITLE_MAX_LENGTH,
    ArtworkKind,
    ItemArtwork,
    ItemKind,
    ItemPerson,
    ItemRating,
    MediaItem,
    MetadataState,
    Person,
    PersonRole,
)
from framehall.library.scan import sort_title
from framehall.metadata import (
    Details,
    Image,
    ImageKind,
    MatchQuery,
    MatchState,
    MediaType,
    ScoredCandidate,
    SeasonInfo,
    choose,
    clean_external_ids,
)
from framehall.metadata import Person as ProviderPerson
from framehall.metadata.logos import choose_logo
from framehall.metadata.providers import (
    FetchedImage,
    MetadataProvider,
    MetadataProviderError,
    ProviderAuthError,
    ProviderNotConfiguredError,
    ProviderNotFoundError,
    ProviderRateLimitedError,
    ProviderUnavailableError,
    TmdbProvider,
    TvmazeProvider,
    identify,
    tmdb_http,
    tvmaze_http,
)
from framehall.sources.http import SafeHttpClient

log = structlog.get_logger(__name__)

# Unmatched items are searched for again after this long.
RECHECK_AFTER: Final = timedelta(days=7)
# Photos downloaded per item: the leading cast and every director and creator.
CAST_PHOTOS: Final = 12
MAX_CAST: Final = 50
MAX_CREW: Final = 20
# Unreferenced image files are deleted once this old (files of running jobs stay).
SWEEP_AFTER: Final = timedelta(days=1)
MAX_SEASONS: Final = 100
_CREW_ROLES: Final = {
    "Director": PersonRole.DIRECTOR,
    "Creator": PersonRole.CREATOR,
    "Screenplay": PersonRole.WRITER,
    "Writer": PersonRole.WRITER,
    "Novel": PersonRole.WRITER,
    "Story": PersonRole.WRITER,
}
_ITEM_IMAGES: Final = (
    (ImageKind.POSTER, ArtworkKind.POSTER),
    (ImageKind.BACKDROP, ArtworkKind.BACKDROP),
    (ImageKind.LOGO, ArtworkKind.LOGO),
)
_MAX_SMALLINT: Final = 32_767


class ImageSource(Protocol):
    async def get_image(self, url: str) -> FetchedImage: ...


@dataclass
class Providers:
    """The configured providers in the order they are asked, and their image clients."""

    order: list[MetadataProvider]
    images: dict[str, ImageSource]

    def named(self, name: str) -> MetadataProvider | None:
        return next((provider for provider in self.order if provider.name == name), None)


@asynccontextmanager
async def _open_providers(settings: Settings) -> AsyncIterator[Providers]:
    async with SafeHttpClient() as client:
        providers = Providers([], {})
        for name in settings.active_metadata_providers:
            if name == "tmdb" and settings.tmdb_api_key is not None:
                http = tmdb_http(client)
                providers.order.append(TmdbProvider(settings.tmdb_api_key.get_secret_value(), http))
                providers.images["tmdb"] = http
            elif name == "tvmaze":
                http = tvmaze_http(client)
                providers.order.append(TvmazeProvider(http))
                providers.images["tvmaze"] = http
        yield providers


# Replaced in tests with providers that answer without a network.
open_providers = _open_providers


def _now() -> datetime:
    return datetime.now(UTC)


# C0 and C1 control characters but tab and line breaks, DEL, and bidirectional
# overrides and isolates: PostgreSQL refuses NUL, and the rest only disguises
# text (Security MA-1).
_UNSAFE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
OVERVIEW_MAX_LENGTH: Final = 10_000


def _text(value: str | None, limit: int = TITLE_MAX_LENGTH) -> str | None:
    """One line of provider text: unsafe characters removed, spaces collapsed."""
    text = " ".join(_UNSAFE.sub("", value or "").split())
    return text[:limit] or None


def _long_text(value: str | None, limit: int = OVERVIEW_MAX_LENGTH) -> str | None:
    """Provider text with paragraphs (overviews)."""
    text = _UNSAFE.sub("", value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return text[:limit] or None


def _raised(current: int | None, found: int | None) -> int | None:
    """An age rating may be set or raised from outside, never lowered (MN-5)."""
    if found is None:
        return current
    return found if current is None else max(current, found)


def candidate_json(scored: ScoredCandidate) -> dict[str, Any]:
    candidate = scored.candidate
    return {
        "provider": candidate.provider,
        "provider_id": candidate.provider_id,
        "media_type": candidate.media_type.value,
        "title": _text(candidate.title) or "?",
        "original_title": _text(candidate.original_title),
        "year": candidate.year,
        "overview": _text(candidate.overview, 1000),
        "score": round(scored.score, 3),
    }


@dataclass(frozen=True, slots=True)
class EntrySearch:
    """An administrator's search at the providers: candidates in the providers'
    order, each provider's best first; how many providers list such entries and
    how many of them answered."""

    candidates: list[dict[str, Any]]
    asked: int
    answered: int


async def search_entries(
    settings: Settings, media_type: MediaType, title: str, year: int | None
) -> EntrySearch:
    """Entries the configured providers list for ``title`` (and ``year``).

    Only the title and the year are sent. A provider that fails is skipped.
    """
    candidates: list[dict[str, Any]] = []
    asked = answered = 0
    async with open_providers(settings) as providers:
        for provider in providers.order:
            if not provider.supports(media_type):
                continue
            asked += 1
            try:
                found = await provider.search(
                    media_type, title, year, language=settings.metadata_language
                )
            except ProviderNotConfiguredError:
                asked -= 1
                continue
            except MetadataProviderError as exc:
                log.warning(
                    "metadata_entry_search_failed", provider=provider.name, error=type(exc).__name__
                )
                continue
            answered += 1
            ranked = choose(MatchQuery(media_type=media_type, title=title, year=year), found)
            candidates.extend(candidate_json(scored) for scored in ranked.ranked)
    return EntrySearch(candidates, asked=asked, answered=answered)


def pick_image(images: Sequence[Image], kind: ImageKind, language: str) -> Image | None:
    """Like ``Details.best_image``, for season and episode images."""
    found = [image for image in images if image.kind is kind]
    if not found:
        return None
    textless_first = kind in (ImageKind.BACKDROP, ImageKind.THUMB)

    def rank(image: Image) -> tuple[int, float]:
        if image.language is None:
            preference = 0 if textless_first else 1
        elif image.language == language:
            preference = 1 if textless_first else 0
        else:
            preference = 2
        return preference, -(image.score or 0.0)

    return min(found, key=rank)


@dataclass(frozen=True)
class _Snapshot:
    """What identification needs of an item, read outside any transaction."""

    id: uuid.UUID
    kind: ItemKind
    title: str
    original_title: str | None
    year: int | None
    external_ids: dict[str, Any]
    state: MetadataState
    provider: str | None
    provider_id: str | None

    def outdated(self, item: MediaItem, payload: MetadataPayload) -> bool:
        """Whether another job matched the item since this snapshot was read.

        A manual match always applies; an automatic result must not undo a
        match someone picked while this job was asking the providers.
        """
        if payload.match is not None:
            return False
        return (item.metadata_state, item.metadata_provider, item.metadata_provider_id) != (
            self.state,
            self.provider,
            self.provider_id,
        )


@dataclass(frozen=True)
class _Stored:
    """An image written to the store, waiting for its row."""

    source: str
    url: str
    file_name: str
    content_type: str
    size: int


@dataclass
class _Fetched:
    """Everything downloaded for one movie or show before it is applied."""

    provider: MetadataProvider
    details: Details
    seasons: dict[int, SeasonInfo] = field(default_factory=dict)
    artwork: dict[tuple[uuid.UUID, ArtworkKind], _Stored] = field(default_factory=dict)
    photos: dict[str, _Stored] = field(default_factory=dict)


class _Run:
    """One run of the metadata job."""

    def __init__(
        self,
        context: JobContext,
        settings: Settings,
        providers: Providers,
        result: MetadataResult,
    ) -> None:
        self.context = context
        self.sessions: async_sessionmaker[AsyncSession] = context.sessions
        self.settings = settings
        self.providers = providers
        self.result = result
        self.language = settings.metadata_language
        self.written: list[str] = []

    async def pending(self, payload: MetadataPayload) -> list[uuid.UUID]:
        top = and_(
            MediaItem.library_id == payload.library_id,
            MediaItem.kind.in_([ItemKind.MOVIE, ItemKind.SHOW]),
        )
        if payload.item_id is not None:
            condition = and_(top, MediaItem.id == payload.item_id)
        else:
            child = aliased(MediaItem)
            matched = MediaItem.metadata_state == MetadataState.MATCHED
            wanted = [
                and_(
                    MediaItem.metadata_state == MetadataState.UNMATCHED,
                    or_(
                        MediaItem.metadata_checked_at.is_(None),
                        MediaItem.metadata_checked_at < _now() - RECHECK_AFTER,
                    ),
                ),
                and_(matched, MediaItem.metadata_refreshed_at.is_(None)),
                # New seasons or episodes of a matched show.
                and_(
                    matched,
                    exists().where(
                        child.show_id == MediaItem.id, child.metadata_refreshed_at.is_(None)
                    ),
                ),
            ]
            if payload.refresh:
                wanted.append(matched)
            condition = and_(top, or_(*wanted))
        async with self.sessions() as db:
            return list(
                await db.scalars(
                    select(MediaItem.id).where(condition).order_by(MediaItem.created_at)
                )
            )

    async def _snapshot(self, item_id: uuid.UUID) -> _Snapshot | None:
        async with self.sessions() as db:
            item = await db.get(MediaItem, item_id)
            if item is None:
                return None
            return _Snapshot(
                id=item.id,
                kind=item.kind,
                title=item.title,
                original_title=item.original_title,
                year=item.year,
                external_ids=dict(item.external_ids),
                state=item.metadata_state,
                provider=item.metadata_provider,
                provider_id=item.metadata_provider_id,
            )

    async def item(self, item_id: uuid.UUID, payload: MetadataPayload) -> None:
        snapshot = await self._snapshot(item_id)
        if snapshot is None:
            return
        if snapshot.state == MetadataState.MANUAL and payload.match is None:
            return
        media_type = MediaType.MOVIE if snapshot.kind == ItemKind.MOVIE else MediaType.SHOW
        provider: MetadataProvider | None
        if payload.match is not None:
            provider = self.providers.named(payload.match.provider)
            if provider is None or not provider.supports(media_type):
                raise PermanentJobError(
                    "This provider is not set up for this kind of item.",
                    code="metadata_provider_not_configured",
                )
            provider_id = payload.match.provider_id
        elif (
            snapshot.state == MetadataState.MATCHED
            and snapshot.provider is not None
            and snapshot.provider_id is not None
            and (provider := self.providers.named(snapshot.provider)) is not None
        ):
            provider_id = snapshot.provider_id
        else:
            query = MatchQuery(
                media_type=media_type,
                title=snapshot.title,
                year=snapshot.year,
                alternative_titles=tuple(
                    title
                    for title in (snapshot.original_title,)
                    if title and title != snapshot.title
                ),
                external_ids=clean_external_ids(
                    {key: str(value) for key, value in snapshot.external_ids.items()}
                ),
            )
            identification = await identify(query, self.providers.order, language=self.language)
            self.result.identified += 1
            if identification.state is not MatchState.MATCHED or identification.provider_id is None:
                await self._not_matched(
                    snapshot, payload, identification.state, identification.candidates
                )
                return
            provider = self.providers.named(identification.provider or "")
            if provider is None:
                return
            provider_id = identification.provider_id
        try:
            details = await provider.details(media_type, provider_id, language=self.language)
        except ProviderNotFoundError:
            if payload.match is not None:
                raise PermanentJobError(
                    "The provider has no entry with this id.", code="metadata_match_not_found"
                ) from None
            # The provider removed the entry: identify the item again next time.
            await self._not_matched(snapshot, payload, MatchState.UNMATCHED, ())
            return
        fetched = _Fetched(provider, details)
        try:
            await self._download(snapshot, fetched)
            await self._apply(snapshot, fetched, payload)
        except BaseException:
            await asyncio.to_thread(store.remove_artwork, self.settings, self.written)
            raise
        finally:
            self.written = []

    async def _not_matched(
        self,
        snapshot: _Snapshot,
        payload: MetadataPayload,
        state: MatchState,
        candidates: Sequence[ScoredCandidate],
    ) -> None:
        async with self.sessions() as db:
            item = await db.get(
                MediaItem, snapshot.id, with_for_update=True, populate_existing=True
            )
            if (
                item is None
                or item.metadata_state == MetadataState.MANUAL
                or snapshot.outdated(item, payload)
            ):
                return
            uncertain = state is MatchState.NEEDS_CONFIRMATION
            item.metadata_state = (
                MetadataState.NEEDS_CONFIRMATION if uncertain else MetadataState.UNMATCHED
            )
            item.metadata_provider = item.metadata_provider_id = None
            item.metadata_refreshed_at = None
            item.match_candidates = [
                candidate_json(scored) for scored in candidates[:MAX_MATCH_CANDIDATES]
            ] or None
            item.metadata_checked_at = _now()
            await db.commit()
        if uncertain:
            self.result.needs_confirmation += 1
        else:
            self.result.unmatched += 1

    async def _image(
        self, source: str, image: Image | None, kind: ImageKind, known: str | None
    ) -> _Stored | None:
        """Download ``image`` unless it is the one stored already (``known`` URL)
        or the item has an image next to its files there (it wins)."""
        if image is None or is_local(known):
            return None
        url = store.sized_url(image.url, kind)
        if url == known:
            return None
        fetcher = self.providers.images.get(source)
        if fetcher is None:
            return None
        try:
            fetched = await fetcher.get_image(url)
        except (ProviderRateLimitedError, ProviderUnavailableError):
            raise
        except MetadataProviderError as error:
            # Image hosts need no key: a refused image is that image's problem.
            log.info("artwork_not_downloaded", provider=source, kind=kind.value, error=error.code)
            return None
        name = await asyncio.to_thread(
            store.write_artwork, self.settings, fetched.data, fetched.content_type
        )
        self.written.append(name)
        self.result.images += 1
        return _Stored(source, url, name, fetched.content_type, len(fetched.data))

    async def _download(self, snapshot: _Snapshot, fetched: _Fetched) -> None:
        details, source = fetched.details, fetched.provider.name
        language = self.language[:2]
        children: list[tuple[uuid.UUID, ItemKind, int | None]] = []
        async with self.sessions() as db:
            if snapshot.kind == ItemKind.SHOW:
                children = [
                    (row.id, row.kind, row.season_number)
                    for row in await db.execute(
                        select(MediaItem.id, MediaItem.kind, MediaItem.season_number).where(
                            MediaItem.show_id == snapshot.id
                        )
                    )
                ]
            ids = [snapshot.id, *(child_id for child_id, _, _ in children)]
            known = {
                (item_id, kind): url
                for item_id, kind, url in await db.execute(
                    select(ItemArtwork.item_id, ItemArtwork.kind, ItemArtwork.source_url).where(
                        ItemArtwork.item_id.in_(ids)
                    )
                )
            }
            provider_ids = [person.provider_id for person in details.people if person.provider_id]
            photos = {
                provider_id: url
                for provider_id, url in await db.execute(
                    select(Person.provider_id, Person.image_source_url).where(
                        Person.provider == source, Person.provider_id.in_(provider_ids)
                    )
                )
            }
        for image_kind, kind in _ITEM_IMAGES:
            known_url = known.get((snapshot.id, kind))
            image = details.best_image(image_kind, language)
            if image_kind is ImageKind.LOGO and not is_local(known_url):
                # One that reads on the apps' dark screens, where the provider has one.
                previews = self.providers.images.get(source)
                image = await choose_logo(details.images, language, previews)
            stored = await self._image(source, image, image_kind, known_url)
            if stored is not None:
                fetched.artwork[(snapshot.id, kind)] = stored
        for person in _photographed(details.people):
            if person.provider_id is None or person.image_url is None:
                continue
            image = Image(kind=ImageKind.PROFILE, url=person.image_url)
            stored = await self._image(
                source, image, ImageKind.PROFILE, photos.get(person.provider_id)
            )
            if stored is not None:
                fetched.photos[person.provider_id] = stored
        if snapshot.kind != ItemKind.SHOW:
            return
        numbers = sorted({number for _, _, number in children if number is not None})
        for season_number in numbers[:MAX_SEASONS]:
            try:
                season = await fetched.provider.season(
                    details.provider_id, season_number, language=self.language
                )
            except ProviderNotFoundError:
                continue
            fetched.seasons[season_number] = season
        for child_id, child_kind, number in children:
            season_info = fetched.seasons.get(number) if number is not None else None
            if season_info is None:
                continue
            if child_kind == ItemKind.SEASON:
                stored = await self._image(
                    source,
                    pick_image(season_info.images, ImageKind.POSTER, language),
                    ImageKind.POSTER,
                    known.get((child_id, ArtworkKind.POSTER)),
                )
                if stored is not None:
                    fetched.artwork[(child_id, ArtworkKind.POSTER)] = stored
        await self._episode_stills(fetched, children, known, language)

    async def _episode_stills(
        self,
        fetched: _Fetched,
        children: list[tuple[uuid.UUID, ItemKind, int | None]],
        known: dict[tuple[uuid.UUID, ArtworkKind], str],
        language: str,
    ) -> None:
        episodes = [child_id for child_id, kind, _ in children if kind == ItemKind.EPISODE]
        if not episodes:
            return
        async with self.sessions() as db:
            rows = list(
                await db.execute(
                    select(
                        MediaItem.id,
                        MediaItem.season_number,
                        MediaItem.episode_number,
                        MediaItem.release_date,
                    ).where(MediaItem.id.in_(episodes))
                )
            )
        for episode_id, season_number, episode_number, aired in rows:
            season_info = fetched.seasons.get(season_number) if season_number is not None else None
            if season_info is None:
                continue
            if episode_number is not None:
                info = season_info.episode(episode_number)
            else:
                info = season_info.episode_on(aired) if aired is not None else None
            if info is None:
                continue
            stored = await self._image(
                fetched.provider.name,
                pick_image(info.images, ImageKind.THUMB, language),
                ImageKind.THUMB,
                known.get((episode_id, ArtworkKind.THUMB)),
            )
            if stored is not None:
                fetched.artwork[(episode_id, ArtworkKind.THUMB)] = stored

    async def _apply(
        self, snapshot: _Snapshot, fetched: _Fetched, payload: MetadataPayload
    ) -> None:
        replaced: list[str] = []
        async with self.sessions() as db:
            item = await db.get(
                MediaItem, snapshot.id, with_for_update=True, populate_existing=True
            )
            if item is None or (
                payload.match is None
                and (
                    item.metadata_state == MetadataState.MANUAL or snapshot.outdated(item, payload)
                )
            ):
                written, self.written = self.written, []
                await asyncio.to_thread(store.remove_artwork, self.settings, written)
                return
            old_rating = item.age_rating
            now = _now()
            apply_details(item, fetched.details, self.settings, now)
            replaced += await _store_people(db, item.id, fetched)
            await _store_ratings(db, item.id, fetched.details)
            present = {item.id}
            if item.kind == ItemKind.SHOW:
                present |= await _apply_seasons(db, item, fetched, now)
            replaced += await _store_artwork(
                db,
                {key: value for key, value in fetched.artwork.items() if key[0] in present},
            )
            await db.flush()
            if item.age_rating != old_rating:
                await propagate_rating(db, item)
            announce_items(db, item.library_id, [item.id], {old_rating, item.age_rating})
            await db.commit()
        # Committed: from here on, a failure must not delete what rows refer to.
        written, self.written = self.written, []
        # Images of children deleted meanwhile, or of people dropped, have no row.
        in_use = await self._stored_names(set(written))
        orphans = [name for name in written if name not in in_use]
        await asyncio.to_thread(store.remove_artwork, self.settings, [*replaced, *orphans])
        if payload.match is not None or snapshot.state == MetadataState.MATCHED:
            self.result.refreshed += 1
        else:
            self.result.matched += 1

    async def mark_checked(self, item_id: uuid.UUID) -> None:
        async with self.sessions() as db:
            item = await db.get(MediaItem, item_id, with_for_update=True, populate_existing=True)
            if item is not None:
                item.metadata_checked_at = _now()
                await db.commit()

    async def sweep(self) -> None:
        """Remove image files of deleted items and replaced photos."""
        async with self.sessions() as db:
            in_use = set(await db.scalars(select(ItemArtwork.file_name)))
            in_use |= {
                name
                for name in await db.scalars(
                    select(Person.image_file).where(Person.image_file.is_not(None))
                )
                if name is not None
            }
        older_than = (_now() - SWEEP_AFTER).timestamp()
        removed = await asyncio.to_thread(
            store.sweep_artwork, self.settings, in_use, older_than=older_than
        )
        if removed:
            log.info("artwork_swept", removed=removed)

    async def _stored_names(self, names: set[str]) -> set[str]:
        if not names:
            return set()
        async with self.sessions() as db:
            found = set(
                await db.scalars(
                    select(ItemArtwork.file_name).where(ItemArtwork.file_name.in_(names))
                )
            )
            found |= set(
                await db.scalars(select(Person.image_file).where(Person.image_file.in_(names)))
            )
        return {name for name in found if name is not None}


def _photographed(people: Sequence[ProviderPerson]) -> list[ProviderPerson]:
    """Whose photo is kept: the leading cast, then directors and creators."""
    cast = [person for person in people if person.job == "Actor"][:CAST_PHOTOS]
    crew = [person for person in people if person.job in ("Director", "Creator")][:MAX_CREW]
    return [*cast, *crew]


def apply_details(item: MediaItem, details: Details, settings: Settings, now: datetime) -> None:
    """Set a movie's or show's fields from its provider entry."""
    if not item.metadata_locked:
        item.title = _text(details.title) or item.title
        item.sort_title = sort_title(item.title)
        original = _text(details.original_title)
        item.original_title = original if original and original != item.title else None
        if details.year is not None and 1800 <= details.year <= 2200:
            item.year = details.year
        if details.release_date is not None:
            item.release_date = details.release_date
        item.overview = _long_text(details.overview) or item.overview
        item.tagline = _text(details.tagline)
        if details.runtime_minutes is not None:
            item.runtime_minutes = min(details.runtime_minutes, _MAX_SMALLINT)
        if details.genres:
            genres = (_text(genre, 100) for genre in details.genres)
            item.genres = list(dict.fromkeys(genre for genre in genres if genre))[:50]
        if details.studios:
            studios = (_text(studio, 200) for studio in details.studios)
            item.studios = list(dict.fromkeys(studio for studio in studios if studio))[:50]
    country = settings.metadata_country
    certification = _text(details.certifications.get(country), 20)
    item.certification = certification
    item.age_rating = _raised(item.age_rating, details.age_rating(country))
    item.external_ids = {
        **item.external_ids,
        **clean_external_ids({**details.external_ids, details.provider: details.provider_id}),
    }
    item.metadata_state = MetadataState.MATCHED
    item.metadata_provider = details.provider
    item.metadata_provider_id = details.provider_id
    item.match_candidates = None
    item.metadata_checked_at = item.metadata_refreshed_at = now


def _roles(people: Sequence[ProviderPerson]) -> list[tuple[PersonRole, ProviderPerson]]:
    found: list[tuple[PersonRole, ProviderPerson]] = []
    seen: set[tuple[PersonRole, str]] = set()
    cast = crew = 0
    for person in people:
        if person.provider_id is None:
            continue
        role = PersonRole.CAST if person.job == "Actor" else _CREW_ROLES.get(person.job or "")
        if role is None or (role, person.provider_id) in seen:
            continue
        if role == PersonRole.CAST:
            cast += 1
            if cast > MAX_CAST:
                continue
        else:
            crew += 1
            if crew > MAX_CREW:
                continue
        seen.add((role, person.provider_id))
        found.append((role, person))
    return found


async def _store_people(db: AsyncSession, item_id: uuid.UUID, fetched: _Fetched) -> list[str]:
    """Replace the item's cast and crew; returns photo files no longer used."""
    source = fetched.provider.name
    roles = _roles(fetched.details.people)
    ids = list(dict.fromkeys(person.provider_id for _, person in roles if person.provider_id))
    people = {
        person.provider_id: person
        for person in await db.scalars(
            select(Person)
            .where(Person.provider == source, Person.provider_id.in_(ids))
            .with_for_update()
        )
    }
    replaced: list[str] = []
    for _, found in roles:
        provider_id = found.provider_id
        if provider_id is None:
            continue
        name = _text(found.name) or "?"
        person = people.get(provider_id)
        if person is None:
            person = Person(name=name, provider=source, provider_id=provider_id, image_version=0)
            db.add(person)
            people[provider_id] = person
        elif person.name != name:
            person.name = name
        photo = fetched.photos.get(provider_id)
        if photo is not None and person.image_source_url != photo.url:
            if person.image_file is not None:
                replaced.append(person.image_file)
            person.image_file = photo.file_name
            person.image_content_type = photo.content_type
            person.image_source_url = photo.url
            person.image_version = (person.image_version or 0) + 1
    await db.flush()
    await db.execute(delete(ItemPerson).where(ItemPerson.item_id == item_id))
    positions: dict[PersonRole, int] = {}
    for role, found in roles:
        if found.provider_id is None:
            continue
        position = positions.get(role, 0)
        positions[role] = position + 1
        db.add(
            ItemPerson(
                item_id=item_id,
                role=role,
                position=position,
                person_id=people[found.provider_id].id,
                character=_text(found.character) if role == PersonRole.CAST else None,
            )
        )
    return replaced


async def _store_ratings(db: AsyncSession, item_id: uuid.UUID, details: Details) -> None:
    sources = {rating.source for rating in details.ratings}
    if not sources:
        return
    await db.execute(
        delete(ItemRating).where(ItemRating.item_id == item_id, ItemRating.source.in_(sources))
    )
    for rating in {rating.source: rating for rating in details.ratings}.values():
        db.add(
            ItemRating(
                item_id=item_id, source=rating.source, value=rating.value, votes=rating.votes
            )
        )


async def _store_artwork(
    db: AsyncSession, images: dict[tuple[uuid.UUID, ArtworkKind], _Stored]
) -> list[str]:
    """Rows for downloaded images; returns the files they replace. An image
    next to the files that a scan stored meanwhile stays (its row wins; the
    downloaded file is left to the caller's orphan cleanup)."""
    replaced: list[str] = []
    for (item_id, kind), stored in images.items():
        row = await db.get(ItemArtwork, (item_id, kind), with_for_update=True)
        if row is not None and is_local(row.source_url):
            continue
        if row is None:
            db.add(
                ItemArtwork(
                    item_id=item_id,
                    kind=kind,
                    version=1,
                    source=stored.source,
                    source_url=stored.url,
                    file_name=stored.file_name,
                    content_type=stored.content_type,
                    size_bytes=stored.size,
                )
            )
            continue
        replaced.append(row.file_name)
        row.version += 1
        row.source = stored.source
        row.source_url = stored.url
        row.file_name = stored.file_name
        row.content_type = stored.content_type
        row.size_bytes = stored.size
    return replaced


async def _apply_seasons(
    db: AsyncSession, show: MediaItem, fetched: _Fetched, now: datetime
) -> set[uuid.UUID]:
    """Fill the show's seasons and episodes; returns the ids still present."""
    children = list(
        await db.scalars(select(MediaItem).where(MediaItem.show_id == show.id).with_for_update())
    )
    for child in children:
        season = (
            fetched.seasons.get(child.season_number) if child.season_number is not None else None
        )
        if season is not None and not child.metadata_locked:
            if child.kind == ItemKind.SEASON:
                child.title = _text(season.title) or child.title
                child.sort_title = sort_title(child.title)
                child.overview = _long_text(season.overview) or child.overview
                child.release_date = season.air_date or child.release_date
            else:
                if child.episode_number is not None:
                    episode = season.episode(child.episode_number)
                elif child.release_date is not None:
                    episode = season.episode_on(child.release_date)
                else:
                    episode = None
                if episode is not None:
                    child.title = _text(episode.title) or child.title
                    child.sort_title = sort_title(child.title)
                    child.overview = _long_text(episode.overview) or child.overview
                    child.release_date = episode.air_date or child.release_date
                    if episode.runtime_minutes is not None:
                        child.runtime_minutes = min(episode.runtime_minutes, _MAX_SMALLINT)
        child.metadata_refreshed_at = now
    return {child.id for child in children}


@METADATA.handler
async def run_metadata(payload: MetadataPayload, context: JobContext) -> MetadataResult:
    settings = context.settings
    result = MetadataResult()
    async with open_providers(settings) as providers:
        if not providers.order:
            result.skipped = "no_providers"
            return result
        run = _Run(context, settings, providers, result)
        pending = await run.pending(payload)
        for done, item_id in enumerate(pending, start=1):
            try:
                await run.item(item_id, payload)
            except ProviderAuthError:
                raise PermanentJobError(
                    "The metadata provider refused FRAMEHALL's key.",
                    code=ProviderAuthError.code,
                ) from None
            except (ProviderRateLimitedError, ProviderUnavailableError) as error:
                # Items done so far are kept; the retry continues with the rest.
                raise JobError(
                    "The metadata provider is not answering; trying again later.",
                    code=error.code,
                ) from None
            except MetadataProviderError as error:
                # One entry the provider describes badly: leave the item for next week.
                log.warning("metadata_item_failed", item_id=str(item_id), error=error.code)
                await run.mark_checked(item_id)
            except DataError as error:
                # Values the database refuses (Security MA-1): the same, so one
                # entry cannot stop every later item of the library.
                log.warning(
                    "metadata_item_failed", item_id=str(item_id), error=type(error.orig).__name__
                )
                await run.mark_checked(item_id)
            await context.report_progress(done, len(pending))
        if payload.item_id is None:
            await run.sweep()
    return result
