"""Metadata matching with artwork, people and ratings (WP-B11).

The job runs against fake providers (``matching.open_providers`` is
replaced), so no test reaches TMDB or TVmaze.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.auth.rate_limit import Limit
from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.events.bus import PUBLISHER, Event
from framehall.jobs.models import Job, JobState
from framehall.jobs.types import JobContext, JobError, PermanentJobError, Progress
from framehall.library import artwork as store
from framehall.library import matching, metadata_router
from framehall.library.jobs import METADATA, MetadataPayload, MetadataResult
from framehall.library.models import (
    ArtworkKind,
    ItemArtwork,
    ItemPerson,
    ItemRating,
    LibraryKind,
    MediaItem,
    MetadataState,
    Person,
)
from framehall.metadata import (
    Attribution,
    Candidate,
    Details,
    EpisodeInfo,
    ExternalIdKey,
    Image,
    ImageKind,
    MediaType,
    Rating,
    SeasonInfo,
)
from framehall.metadata import Person as ProviderPerson
from framehall.metadata.providers import (
    FetchedImage,
    MetadataProvider,
    ProviderAuthError,
    ProviderNotFoundError,
    ProviderRateLimitedError,
    ProviderResponseError,
)
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, execute, fetch_value, login
from tests.conftest import SettingsFactory
from tests.library.catalogue import Catalogue, build

Sessions = async_sessionmaker[AsyncSession]
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
TMDB = "https://image.tmdb.org/t/p/original"


class RecordingPublisher:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def submit(self, events: Any) -> None:
        self.events.extend(events)


@pytest.fixture
def sessions(db_engine: AsyncEngine) -> Sessions:
    return create_sessionmaker(db_engine, info={PUBLISHER: RecordingPublisher()})


@pytest.fixture
def settings(make_settings: SettingsFactory, media_dir: Path) -> Settings:
    return make_settings(
        media_roots=[media_dir],
        tmdb_api_key="0" * 32,
        metadata_language="de-DE",
        metadata_country="DE",
    )


@pytest.fixture
async def catalogue(db_engine: AsyncEngine, media_dir: Path) -> Catalogue:
    return await build(db_engine, media_dir)


@dataclass
class FakeProvider(MetadataProvider):
    """Answers from dictionaries; ``hook`` runs inside every search."""

    name: ClassVar[str] = "tmdb"
    display_name: ClassVar[str] = "Fake TMDB"
    attribution: ClassVar[Attribution] = Attribution(
        provider="tmdb", text="Fake", url="https://www.themoviedb.org/"
    )
    media_types: ClassVar[frozenset[MediaType]] = frozenset({MediaType.MOVIE, MediaType.SHOW})

    found: dict[str, list[Candidate]] = field(default_factory=dict)
    entries: dict[str, Details | Exception] = field(default_factory=dict)
    seasons: dict[tuple[str, int], SeasonInfo] = field(default_factory=dict)
    searches: list[str] = field(default_factory=list)
    hook: Callable[[], Any] | None = None

    async def search(
        self, media_type: MediaType, title: str, year: int | None, *, language: str
    ) -> list[Candidate]:
        self.searches.append(title)
        if self.hook is not None:
            await self.hook()
        return list(self.found.get(title, []))

    async def details(self, media_type: MediaType, provider_id: str, *, language: str) -> Details:
        entry = self.entries.get(provider_id)
        if entry is None:
            raise ProviderNotFoundError(self.name, "not found")
        if isinstance(entry, Exception):
            raise entry
        return entry

    async def season(self, show_id: str, season_number: int, *, language: str) -> SeasonInfo:
        season = self.seasons.get((show_id, season_number))
        if season is None:
            raise ProviderNotFoundError(self.name, "not found")
        return season

    async def find(self, media_type: MediaType, key: ExternalIdKey, value: str) -> list[Candidate]:
        return []


@dataclass
class FakeImages:
    images: dict[str, bytes | Exception] = field(default_factory=dict)
    fetched: list[str] = field(default_factory=list)

    async def get_image(self, url: str) -> FetchedImage:
        self.fetched.append(url)
        data = self.images.get(url, PNG)
        if isinstance(data, Exception):
            raise data
        return FetchedImage(data, "image/jpeg" if data.startswith(b"\xff\xd8") else "image/png")


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def images() -> FakeImages:
    return FakeImages()


@pytest.fixture(autouse=True)
def fake_providers(
    monkeypatch: pytest.MonkeyPatch, provider: FakeProvider, images: FakeImages
) -> None:
    @asynccontextmanager
    async def open_fake(settings: Settings) -> AsyncIterator[matching.Providers]:
        del settings
        yield matching.Providers([provider], {"tmdb": images})

    monkeypatch.setattr(matching, "open_providers", open_fake)


async def run(
    sessions: Sessions, settings: Settings, payload: MetadataPayload
) -> tuple[MetadataResult, list[Progress]]:
    progress: list[Progress] = []

    async def report(value: Progress) -> None:
        progress.append(value)

    context = JobContext(
        job_id=uuid.uuid4(),
        job_type=METADATA.name,
        attempt=1,
        max_attempts=4,
        sessions=sessions,
        _report=report,
        _settings=lambda: settings,
    )
    result = await matching.run_metadata(payload, context)
    assert isinstance(result, MetadataResult)
    return result, progress


def candidate(provider_id: str, title: str, year: int, media_type: MediaType) -> Candidate:
    return Candidate(
        provider="tmdb",
        provider_id=provider_id,
        media_type=media_type,
        title=title,
        year=year,
        overview="An overview.",
    )


def hook_details(**changes: Any) -> Details:
    values: dict[str, Any] = {
        "provider": "tmdb",
        "provider_id": "879",
        "media_type": MediaType.MOVIE,
        "title": "Hook",
        "original_title": "Hook",
        "overview": "Peter Banning returns to Neverland.",
        "tagline": "What if Peter Pan grew up?",
        "year": 1991,
        "release_date": date(1991, 12, 11),
        "runtime_minutes": 142,
        "genres": ("Adventure", "Fantasy"),
        "studios": ("Amblin Entertainment",),
        "certifications": {"DE": "6", "US": "PG"},
        "ratings": (Rating(source="tmdb", value=6.8, votes=5000),),
        "external_ids": {"imdb": "tt0102057"},
        "people": (
            ProviderPerson(
                name="Robin Williams",
                character="Peter Banning",
                job="Actor",
                order=0,
                image_url=f"{TMDB}/robin.jpg",
                provider_id="2157",
            ),
            ProviderPerson(
                name="Dustin Hoffman",
                character="Captain Hook",
                job="Actor",
                order=1,
                provider_id="4483",
            ),
            ProviderPerson(
                name="Steven Spielberg",
                job="Director",
                image_url=f"{TMDB}/spielberg.jpg",
                provider_id="488",
            ),
            ProviderPerson(name="Jim V. Hart", job="Writer", provider_id="1"),
        ),
        "images": (
            Image(kind=ImageKind.POSTER, url=f"{TMDB}/hook-en.jpg", language="en", score=5),
            Image(kind=ImageKind.POSTER, url=f"{TMDB}/hook-de.jpg", language="de", score=4),
            Image(kind=ImageKind.BACKDROP, url=f"{TMDB}/hook-back.jpg", score=5),
            Image(kind=ImageKind.LOGO, url=f"{TMDB}/hook-logo.png", language="de"),
        ),
    }
    values.update(changes)
    return Details.model_validate(values)


async def _only(db_engine: AsyncEngine, catalogue: Catalogue, *names: str) -> None:
    """Mark every other movie and show as edited, so jobs leave them alone."""
    await execute(
        db_engine,
        "UPDATE media_items SET metadata_state = 'manual' "
        "WHERE kind IN ('movie', 'show') AND NOT (id = ANY(:keep))",
        keep=[catalogue.ids[name] for name in names],
    )


async def _item(sessions: Sessions, item_id: uuid.UUID) -> MediaItem:
    async with sessions() as db:
        return await db.get_one(MediaItem, item_id)


async def _artwork(sessions: Sessions, item_id: uuid.UUID) -> dict[ArtworkKind, ItemArtwork]:
    async with sessions() as db:
        rows = await db.scalars(select(ItemArtwork).where(ItemArtwork.item_id == item_id))
        return {row.kind: row for row in rows}


async def test_a_movie_gets_details_artwork_people_and_ratings(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    images: FakeImages,
    client: httpx.AsyncClient,
    viewer: dict[str, str],
) -> None:
    await _only(db_engine, catalogue, "hook")
    provider.found["Hook"] = [
        candidate("879", "Hook", 1991, MediaType.MOVIE),
        candidate("1", "Hooked", 2009, MediaType.MOVIE),
    ]
    provider.entries["879"] = hook_details()
    hook = catalogue.ids["hook"]

    result, progress = await run(
        sessions, settings, MetadataPayload(library_id=catalogue.library_id)
    )

    assert result.model_dump() == {
        "identified": 1,
        "matched": 1,
        "needs_confirmation": 0,
        "unmatched": 0,
        "refreshed": 0,
        "images": 5,
        "skipped": None,
    }
    assert progress[-1].current == progress[-1].total == 1
    item = await _item(sessions, hook)
    assert item.metadata_state == MetadataState.MATCHED
    assert (item.metadata_provider, item.metadata_provider_id) == ("tmdb", "879")
    assert item.tagline == "What if Peter Pan grew up?"
    assert item.runtime_minutes == 142
    assert item.certification == "6"
    # FSK 6 is below the catalogue's 12: an age rating is only ever raised.
    assert item.age_rating == 12
    assert item.external_ids == {"imdb": "tt0102057", "tmdb": "879"}
    assert item.genres == ["Adventure", "Fantasy"]
    assert item.metadata_refreshed_at is not None
    # Sized TMDB URLs; the German poster for a German server.
    assert set(images.fetched) == {
        "https://image.tmdb.org/t/p/w780/hook-de.jpg",
        "https://image.tmdb.org/t/p/w1280/hook-back.jpg",
        "https://image.tmdb.org/t/p/w500/hook-logo.png",
        "https://image.tmdb.org/t/p/w185/robin.jpg",
        "https://image.tmdb.org/t/p/w185/spielberg.jpg",
    }
    artwork = await _artwork(sessions, hook)
    assert set(artwork) == {ArtworkKind.POSTER, ArtworkKind.BACKDROP, ArtworkKind.LOGO}
    poster = artwork[ArtworkKind.POSTER]
    assert poster.version == 1
    assert poster.content_type == "image/png"
    path = store.artwork_path(settings, poster.file_name)
    assert path.read_bytes() == PNG
    assert path.stat().st_mode & 0o777 == 0o600

    async with sessions() as db:
        credits = list(
            await db.execute(
                select(ItemPerson.role, ItemPerson.position, Person.name, ItemPerson.character)
                .join(Person, Person.id == ItemPerson.person_id)
                .where(ItemPerson.item_id == hook)
                .order_by(ItemPerson.role, ItemPerson.position)
            )
        )
        ratings = list(await db.scalars(select(ItemRating).where(ItemRating.item_id == hook)))
    assert [tuple(row) for row in credits] == [
        ("cast", 0, "Robin Williams", "Peter Banning"),
        ("cast", 1, "Dustin Hoffman", "Captain Hook"),
        ("director", 0, "Steven Spielberg", None),
        ("writer", 0, "Jim V. Hart", None),
    ]
    assert [(r.source, r.value, r.votes) for r in ratings] == [("tmdb", 6.8, 5000)]

    # What clients see: URLs on this server only.
    detail = (await client.get(f"/api/v1/items/{hook}", headers=viewer)).json()
    assert detail["artwork"] == {
        "poster": f"/api/v1/items/{hook}/artwork/poster?v=1",
        "backdrop": f"/api/v1/items/{hook}/artwork/backdrop?v=1",
        "logo": f"/api/v1/items/{hook}/artwork/logo?v=1",
        "thumb": None,
    }
    assert detail["tagline"] == "What if Peter Pan grew up?"
    assert detail["runtime_minutes"] == 142
    assert detail["certification"] == "6"
    assert detail["ratings"] == [{"source": "tmdb", "value": 6.8, "votes": 5000}]
    assert {"source": "imdb", "url": "https://www.imdb.com/title/tt0102057/"} in detail["links"]
    assert {"source": "tmdb", "url": "https://www.themoviedb.org/movie/879"} in detail["links"]
    people = detail["people"]
    assert [(p["name"], p["role"]) for p in people] == [
        ("Robin Williams", "cast"),
        ("Dustin Hoffman", "cast"),
        ("Steven Spielberg", "director"),
        ("Jim V. Hart", "writer"),
    ]
    assert people[0]["image"] is not None
    assert people[1]["image"] is None
    listed = (await client.get("/api/v1/items", params={"kind": "movie"}, headers=viewer)).json()
    summary = next(entry for entry in listed["items"] if entry["id"] == str(hook))
    assert summary["artwork"]["poster"] == f"/api/v1/items/{hook}/artwork/poster?v=1"

    response = await client.get(detail["artwork"]["poster"], headers=viewer)
    assert response.status_code == 200
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert response.headers["x-content-type-options"] == "nosniff"
    # An old version's URL is answered, but must not be kept.
    stale = await client.get(f"/api/v1/items/{hook}/artwork/poster?v=7", headers=viewer)
    assert stale.status_code == 200
    assert stale.headers["cache-control"] == "private, no-cache"
    photo = await client.get(people[0]["image"], headers=viewer)
    assert photo.status_code == 200
    assert photo.content == PNG
    missing = await client.get(f"/api/v1/items/{hook}/artwork/thumb", headers=viewer)
    assert missing.status_code == 404
    assert missing.json()["code"] == "artwork_not_found"
    assert (await client.get(detail["artwork"]["poster"])).status_code == 401


async def test_a_refresh_downloads_only_changed_images_and_removes_old_files(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    images: FakeImages,
) -> None:
    await _only(db_engine, catalogue, "hook")
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.entries["879"] = hook_details()
    payload = MetadataPayload(library_id=catalogue.library_id)
    await run(sessions, settings, payload)
    first = await _artwork(sessions, catalogue.ids["hook"])

    # Nothing is due: the item is matched and was refreshed.
    images.fetched.clear()
    result, _ = await run(sessions, settings, payload)
    assert result.identified == result.refreshed == 0
    assert images.fetched == []

    # A refresh asks again; only the new poster is downloaded.
    provider.entries["879"] = hook_details(
        images=(
            Image(kind=ImageKind.POSTER, url=f"{TMDB}/hook-new.jpg", language="de"),
            Image(kind=ImageKind.BACKDROP, url=f"{TMDB}/hook-back.jpg"),
            Image(kind=ImageKind.LOGO, url=f"{TMDB}/hook-logo.png", language="de"),
        ),
        certifications={"DE": "16"},
    )
    images.images["https://image.tmdb.org/t/p/w780/hook-new.jpg"] = JPEG
    result, _ = await run(sessions, settings, payload.model_copy(update={"refresh": True}))
    assert (result.identified, result.refreshed, result.images) == (0, 1, 1)
    assert images.fetched == ["https://image.tmdb.org/t/p/w780/hook-new.jpg"]
    second = await _artwork(sessions, catalogue.ids["hook"])
    poster = second[ArtworkKind.POSTER]
    assert poster.version == 2
    assert poster.content_type == "image/jpeg"
    assert poster.file_name.endswith(".jpg")
    assert store.artwork_path(settings, poster.file_name).read_bytes() == JPEG
    assert not store.artwork_path(settings, first[ArtworkKind.POSTER].file_name).exists()
    assert second[ArtworkKind.BACKDROP].file_name == first[ArtworkKind.BACKDROP].file_name
    item = await _item(sessions, catalogue.ids["hook"])
    # FSK 16 raises the rating, which the show's episodes would follow.
    assert item.age_rating == 16
    assert item.certification == "16"

    # The film is deleted: a library run a day later removes its files.
    files = [store.artwork_path(settings, row.file_name) for row in second.values()]
    await execute(db_engine, "DELETE FROM media_items WHERE id = :id", id=catalogue.ids["hook"])
    await run(sessions, settings, payload)
    assert all(path.exists() for path in files)
    for path in files:
        os.utime(path, (1_000_000_000, 1_000_000_000))
    photo = await fetch_value(db_engine, "SELECT image_file FROM people WHERE provider_id = '488'")
    await run(sessions, settings, payload)
    assert not any(path.exists() for path in files)
    # The people stay (other items may credit them later), and so do their photos.
    assert store.artwork_path(settings, photo).exists()


async def test_a_second_film_updates_a_person_an_earlier_one_stored(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    images: FakeImages,
) -> None:
    """A recurring actor: the first film stored them without a photo, the second
    brings a photo and another spelling. The job runs as the metadata role,
    which may change the person (with ``updated_at``) and goes on with the film."""
    await _only(db_engine, catalogue, "hook", "matrix")
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.found["The Matrix"] = [candidate("603", "The Matrix", 1999, MediaType.MOVIE)]
    provider.entries["879"] = hook_details()
    provider.entries["603"] = hook_details(
        provider_id="603",
        title="The Matrix",
        original_title="The Matrix",
        year=1999,
        release_date=date(1999, 3, 31),
        certifications={"DE": "16"},
        people=(
            ProviderPerson(
                name="Dustin L. Hoffman",
                character="Agent",
                job="Actor",
                order=0,
                image_url=f"{TMDB}/hoffman.jpg",
                provider_id="4483",
            ),
        ),
        images=(),
    )
    payload = MetadataPayload(library_id=catalogue.library_id)
    first, _ = await run(
        sessions, settings, payload.model_copy(update={"item_id": catalogue.ids["hook"]})
    )
    assert first.matched == 1
    stored = await fetch_value(
        db_engine,
        "SELECT updated_at FROM people WHERE provider = 'tmdb' AND provider_id = '4483'",
    )

    second, _ = await run(
        sessions, settings, payload.model_copy(update={"item_id": catalogue.ids["matrix"]})
    )

    assert (second.matched, second.images) == (1, 1)
    assert (await _item(sessions, catalogue.ids["matrix"])).metadata_state == (
        MetadataState.MATCHED
    )
    async with sessions() as db:
        person = await db.scalar(
            select(Person).where(Person.provider == "tmdb", Person.provider_id == "4483")
        )
        assert person is not None
        credited = set(
            await db.scalars(select(ItemPerson.item_id).where(ItemPerson.person_id == person.id))
        )
    assert person.name == "Dustin L. Hoffman"
    assert person.image_version == 1
    assert person.image_source_url == "https://image.tmdb.org/t/p/w185/hoffman.jpg"
    assert person.image_file is not None
    assert store.artwork_path(settings, person.image_file).exists()
    assert person.updated_at > stored
    assert credited == {catalogue.ids["hook"], catalogue.ids["matrix"]}


async def test_an_uncertain_match_waits_for_an_administrator(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    client: httpx.AsyncClient,
    admin: dict[str, str],
    viewer: dict[str, str],
) -> None:
    await _only(db_engine, catalogue, "matrix")
    matrix = catalogue.ids["matrix"]
    provider.found["The Matrix"] = [
        candidate("603", "The Matrix", 1999, MediaType.MOVIE),
        candidate("604", "The Matrix", 1999, MediaType.MOVIE),
    ]
    result, _ = await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    assert (result.identified, result.needs_confirmation) == (1, 1)
    item = await _item(sessions, matrix)
    assert item.metadata_state == MetadataState.NEEDS_CONFIRMATION
    assert item.metadata_checked_at is not None

    path = f"/api/v1/items/{matrix}/match-candidates"
    assert (await client.get(path, headers=viewer)).status_code == 403
    found = (await client.get(path, headers=admin)).json()
    assert found["metadata_state"] == "needs_confirmation"
    assert [c["provider_id"] for c in found["candidates"]] == ["603", "604"]
    assert found["candidates"][0]["title"] == "The Matrix"

    # Checked a moment ago: the next run leaves it alone.
    provider.searches.clear()
    await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    assert provider.searches == []

    response = await client.post(
        f"/api/v1/items/{matrix}/match",
        json={"provider": "tmdb", "provider_id": "603"},
        headers=admin,
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    async with sessions() as db:
        job = await db.get_one(Job, uuid.UUID(job_id))
        payload = MetadataPayload.model_validate(job.payload)
        assert job.queue == "metadata"
    assert payload.match is not None
    assert payload.match.provider_id == "603"
    action = await fetch_value(
        db_engine,
        "SELECT action FROM audit_events WHERE target_id = :id ORDER BY created_at DESC LIMIT 1",
        id=matrix,
    )
    assert action == "item.match_requested"

    provider.entries["603"] = hook_details(
        provider_id="603", title="The Matrix", year=1999, tagline="Welcome to the Real World."
    )
    result, _ = await run(sessions, settings, payload)
    assert result.refreshed == 1
    item = await _item(sessions, matrix)
    assert item.metadata_state == MetadataState.MATCHED
    assert item.metadata_provider_id == "603"
    assert item.match_candidates is None
    found = (await client.get(path, headers=admin)).json()
    assert (found["metadata_state"], found["provider_id"], found["candidates"]) == (
        "matched",
        "603",
        [],
    )


async def test_a_manual_match_of_an_unknown_entry_fails_the_job(
    sessions: Sessions, settings: Settings, catalogue: Catalogue
) -> None:
    payload = MetadataPayload.model_validate(
        {
            "library_id": catalogue.library_id,
            "item_id": catalogue.ids["hook"],
            "match": {"provider": "tmdb", "provider_id": "999"},
        }
    )
    with pytest.raises(PermanentJobError) as raised:
        await run(sessions, settings, payload)
    assert raised.value.code == "metadata_match_not_found"


async def test_a_show_fills_its_seasons_and_episodes(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    client: httpx.AsyncClient,
    viewer: dict[str, str],
) -> None:
    await _only(db_engine, catalogue, "dark")
    provider.found["Dark"] = [candidate("70523", "Dark", 2017, MediaType.SHOW)]
    provider.entries["70523"] = hook_details(
        provider_id="70523",
        media_type=MediaType.SHOW,
        title="Dark",
        original_title="Dark",
        year=2017,
        certifications={"DE": "16"},
        people=(),
        images=(
            Image(kind=ImageKind.POSTER, url=f"{TMDB}/dark.jpg"),
            Image(kind=ImageKind.BACKDROP, url=f"{TMDB}/dark-back.jpg"),
        ),
    )
    provider.seasons[("70523", 1)] = SeasonInfo(
        season_number=1,
        title="Staffel 1",
        overview="Winden, 2019.",
        images=(Image(kind=ImageKind.POSTER, url=f"{TMDB}/dark-s1.jpg"),),
        episodes=(
            EpisodeInfo(
                season_number=1,
                episode_number=1,
                title="Geheimnisse",
                runtime_minutes=51,
                images=(Image(kind=ImageKind.THUMB, url=f"{TMDB}/dark-s1e1.jpg"),),
            ),
            EpisodeInfo(season_number=1, episode_number=2, title="Lügen"),
        ),
    )
    # Season 2 is unknown to the provider: its items keep what they have.
    result, _ = await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    assert (result.matched, result.images) == (1, 4)

    show = await _item(sessions, catalogue.ids["dark"])
    assert show.age_rating == 16
    s1 = await _item(sessions, catalogue.ids["s1"])
    assert (s1.title, s1.overview) == ("Staffel 1", "Winden, 2019.")
    e11 = await _item(sessions, catalogue.ids["e11"])
    assert (e11.title, e11.runtime_minutes) == ("Geheimnisse", 51)
    # The show's raised rating reached its episodes.
    assert e11.age_rating == 16
    assert (await _item(sessions, catalogue.ids["e12"])).title == "Lügen"
    s2 = await _item(sessions, catalogue.ids["s2"])
    assert s2.title == "Season 2"
    assert s2.metadata_refreshed_at is not None

    e11_detail = (await client.get(f"/api/v1/items/{catalogue.ids['e11']}", headers=viewer)).json()
    artwork = e11_detail["artwork"]
    # Its own still; the season's poster; the show's backdrop.
    assert artwork["thumb"] == f"/api/v1/items/{catalogue.ids['e11']}/artwork/thumb?v=1"
    assert artwork["poster"] == f"/api/v1/items/{catalogue.ids['s1']}/artwork/poster?v=1"
    assert artwork["backdrop"] == f"/api/v1/items/{catalogue.ids['dark']}/artwork/backdrop?v=1"
    e21 = (await client.get(f"/api/v1/items/{catalogue.ids['e21']}", headers=viewer)).json()
    assert e21["artwork"]["poster"] == f"/api/v1/items/{catalogue.ids['dark']}/artwork/poster?v=1"
    assert e21["artwork"]["thumb"] is None

    # A new episode appears: the next run fills it without asking for the show again.
    await execute(
        db_engine,
        "UPDATE media_items SET metadata_refreshed_at = NULL WHERE id = :id",
        id=catalogue.ids["e12"],
    )
    await execute(
        db_engine,
        "UPDATE media_items SET title = 'Episode 1x2' WHERE id = :id",
        id=catalogue.ids["e12"],
    )
    provider.searches.clear()
    result, _ = await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    assert (result.identified, result.refreshed, result.images) == (0, 1, 0)
    assert provider.searches == []
    assert (await _item(sessions, catalogue.ids["e12"])).title == "Lügen"


async def test_edited_and_locked_items_keep_their_text(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
) -> None:
    await _only(db_engine, catalogue, "hook", "bambi")
    # Bambi was edited by an administrator: automatic runs leave it alone.
    await execute(
        db_engine,
        "UPDATE media_items SET metadata_state = 'manual' WHERE id = :id",
        id=catalogue.ids["bambi"],
    )
    # Hook's .nfo says <lockdata>: its text stays, artwork and ratings still come.
    await execute(
        db_engine,
        "UPDATE media_items SET metadata_locked = true, overview = 'Meine Beschreibung' "
        "WHERE id = :id",
        id=catalogue.ids["hook"],
    )
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.entries["879"] = hook_details(title="Hook (1991)", certifications={"DE": "16"})
    result, _ = await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    assert (result.identified, result.matched) == (1, 1)
    assert provider.searches == ["Hook"]
    hook = await _item(sessions, catalogue.ids["hook"])
    assert (hook.title, hook.overview, hook.tagline) == ("Hook", "Meine Beschreibung", None)
    # A lock never keeps an age rating low (MN-5).
    assert hook.age_rating == 16
    assert hook.metadata_state == MetadataState.MATCHED
    assert set(await _artwork(sessions, catalogue.ids["hook"])) == {
        ArtworkKind.POSTER,
        ArtworkKind.BACKDROP,
        ArtworkKind.LOGO,
    }
    assert (await _item(sessions, catalogue.ids["bambi"])).metadata_state == MetadataState.MANUAL


async def test_a_match_picked_meanwhile_is_not_undone(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
) -> None:
    await _only(db_engine, catalogue, "hook")
    hook = catalogue.ids["hook"]

    async def picked_meanwhile() -> None:
        await execute(
            db_engine,
            "UPDATE media_items SET metadata_state = 'matched', metadata_provider = 'tmdb', "
            "metadata_provider_id = '42', metadata_refreshed_at = now() WHERE id = :id",
            id=hook,
        )

    provider.hook = picked_meanwhile
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.entries["879"] = hook_details()
    await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    item = await _item(sessions, hook)
    assert item.metadata_provider_id == "42"
    assert item.tagline is None
    assert await _artwork(sessions, hook) == {}
    # Images downloaded for the dropped result were removed again.
    assert not any(store.artwork_dir(settings).rglob("*.png"))

    # The same for "nothing found".
    await execute(
        db_engine,
        "UPDATE media_items SET metadata_state = 'unmatched', metadata_provider = NULL, "
        "metadata_provider_id = NULL, metadata_refreshed_at = NULL WHERE id = :id",
        id=hook,
    )
    provider.found.clear()
    await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    item = await _item(sessions, hook)
    assert (item.metadata_state, item.metadata_provider_id) == (MetadataState.MATCHED, "42")


async def test_provider_errors(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    images: FakeImages,
) -> None:
    await _only(db_engine, catalogue, "hook", "matrix")
    payload = MetadataPayload(library_id=catalogue.library_id)
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.found["The Matrix"] = [candidate("603", "The Matrix", 1999, MediaType.MOVIE)]
    provider.entries["603"] = hook_details(provider_id="603", title="The Matrix", year=1999)

    # One entry the provider describes badly: that item waits, the next is matched.
    provider.entries["879"] = ProviderResponseError("tmdb", "bad JSON")
    result, _ = await run(sessions, settings, payload)
    assert result.matched == 1
    hook = await _item(sessions, catalogue.ids["hook"])
    assert hook.metadata_state == MetadataState.UNMATCHED
    assert hook.metadata_checked_at is not None
    assert (await _item(sessions, catalogue.ids["matrix"])).metadata_state == MetadataState.MATCHED

    # A refused image is left out; the rest is applied.
    await execute(
        db_engine,
        "UPDATE media_items SET metadata_checked_at = NULL WHERE id = :id",
        id=catalogue.ids["hook"],
    )
    provider.entries["879"] = hook_details()
    images.images["https://image.tmdb.org/t/p/w780/hook-de.jpg"] = ProviderAuthError("tmdb", "403")
    images.images["https://image.tmdb.org/t/p/w500/hook-logo.png"] = ProviderResponseError(
        "tmdb", "not an image"
    )
    result, _ = await run(sessions, settings, payload)
    assert result.matched == 1
    assert set(await _artwork(sessions, catalogue.ids["hook"])) == {ArtworkKind.BACKDROP}

    refresh = payload.model_copy(update={"refresh": True})
    # A refused key stops the job for good.
    provider.entries["603"] = ProviderAuthError("tmdb", "invalid key")
    with pytest.raises(PermanentJobError) as permanent:
        await run(sessions, settings, refresh)
    assert permanent.value.code == ProviderAuthError.code
    # Rate limits and outages retry later.
    provider.entries["603"] = ProviderRateLimitedError("tmdb", "slow down", retry_after=None)
    with pytest.raises(JobError) as retried:
        await run(sessions, settings, refresh)
    assert not isinstance(retried.value, PermanentJobError)
    assert retried.value.code == ProviderRateLimitedError.code


async def test_provider_text_loses_control_characters(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security MA-1: PostgreSQL refuses NUL; bidi overrides disguise text."""
    await _only(db_engine, catalogue, "hook", "matrix")
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.found["The Matrix"] = [candidate("603", "The Matrix", 1999, MediaType.MOVIE)]
    provider.entries["879"] = hook_details(
        title="Hook\x00\u202e",
        overview="Line one\x00.\r\n\r\nLine\x1b two\u2066.",
        tagline="\x07What if?",
        genres=("Adven\x00ture", "\x00"),
    )
    provider.entries["603"] = hook_details(provider_id="603", title="The Matrix", year=1999)
    result, _ = await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    assert result.matched == 2
    hook = await _item(sessions, catalogue.ids["hook"])
    assert (hook.title, hook.tagline, hook.genres) == ("Hook", "What if?", ["Adventure"])
    assert hook.overview == "Line one.\n\nLine two."

    # Should a value still be refused, that item waits and the others go on.
    monkeypatch.setattr(matching, "_long_text", lambda value, limit=0: value)
    provider.entries["879"] = hook_details(overview="Broken\x00")
    result, _ = await run(
        sessions, settings, MetadataPayload(library_id=catalogue.library_id, refresh=True)
    )
    assert result.refreshed == 1  # The Matrix
    hook = await _item(sessions, catalogue.ids["hook"])
    assert hook.overview == "Line one.\n\nLine two."


async def test_images_are_served_only_as_regular_files_in_the_store(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    tmp_path: Path,
) -> None:
    """Security MA-2: the store is written by the worker that talks to the internet."""
    await _only(db_engine, catalogue, "hook")
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.entries["879"] = hook_details()
    await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    hook = catalogue.ids["hook"]
    artwork = await _artwork(sessions, hook)
    poster = f"/api/v1/items/{hook}/artwork/poster?v=1"

    response = await client.get(poster, headers=viewer)
    assert response.status_code == 200
    etag = response.headers["etag"]
    again = await client.get(poster, headers={**viewer, "If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""

    secret = tmp_path / "secret.txt"
    secret.write_text("not an image")
    # The poster file replaced by a link to a secret.
    path = store.artwork_path(settings, artwork[ArtworkKind.POSTER].file_name)
    path.unlink()
    path.symlink_to(secret)
    assert (await client.get(poster, headers=viewer)).status_code == 404
    # Or by a hard link to it (Security MA-5).
    path.unlink()
    os.link(secret, path)
    assert (await client.get(poster, headers=viewer)).status_code == 404
    # A shard folder replaced by a link to another folder holding the same name.
    backdrop = store.artwork_path(settings, artwork[ArtworkKind.BACKDROP].file_name)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    backdrop.rename(elsewhere / backdrop.name)
    shard = backdrop.parent
    for entry in shard.iterdir():
        entry.rename(elsewhere / entry.name)
    shard.rmdir()
    shard.symlink_to(elsewhere)
    response = await client.get(f"/api/v1/items/{hook}/artwork/backdrop?v=1", headers=viewer)
    assert response.status_code == 404
    assert response.json()["code"] == "artwork_not_found"


async def test_no_providers_means_nothing_to_do(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @asynccontextmanager
    async def none(settings: Settings) -> AsyncIterator[matching.Providers]:
        del settings
        yield matching.Providers([], {})

    monkeypatch.setattr(matching, "open_providers", none)
    result, _ = await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    assert result.skipped == "no_providers"


async def test_images_follow_what_a_profile_may_see(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    client: httpx.AsyncClient,
    create_user: UserFactory,
) -> None:
    await _only(db_engine, catalogue, "hook")
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.entries["879"] = hook_details()
    await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))
    hook = catalogue.ids["hook"]
    person = await fetch_value(db_engine, "SELECT id FROM people WHERE provider_id = '2157'")

    await create_user("kid", role=UserRole.CHILD)
    kid = bearer((await login(client, "kid"))["access_token"])
    profiles = (await client.get("/api/v1/profiles", headers=kid)).json()["items"]
    await client.post(f"/api/v1/profiles/{profiles[0]['id']}/select", json={}, headers=kid)
    # Hook is rated 12; the child profile is for all ages.
    for path in (f"/api/v1/items/{hook}/artwork/poster", f"/api/v1/people/{person}/image"):
        response = await client.get(path, headers=kid)
        assert response.status_code == 404, path
    response = await client.get(f"/api/v1/people/{uuid.uuid4()}/image", headers=kid)
    assert response.json()["code"] == "artwork_not_found"


async def test_admin_requests_queue_jobs(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    sessions: Sessions,
) -> None:
    hook = catalogue.ids["hook"]
    match = f"/api/v1/items/{hook}/match"
    # TVmaze has shows only; episodes follow their show.
    response = await client.post(
        match, json={"provider": "tvmaze", "provider_id": "1"}, headers=admin
    )
    assert response.status_code == 422
    assert response.json()["code"] == "metadata_provider_unsupported"
    response = await client.post(
        f"/api/v1/items/{catalogue.ids['e11']}/match",
        json={"provider": "tmdb", "provider_id": "1"},
        headers=admin,
    )
    assert response.json()["code"] == "item_not_matchable"
    response = await client.post(
        match, json={"provider": "tmdb", "provider_id": "x1"}, headers=admin
    )
    assert response.status_code == 422
    assert (
        await client.post(
            f"/api/v1/items/{uuid.uuid4()}/match",
            json={"provider": "tmdb", "provider_id": "1"},
            headers=admin,
        )
    ).status_code == 404

    # A waiting match takes the newest pick.
    first = await client.post(match, json={"provider": "tmdb", "provider_id": "1"}, headers=admin)
    second = await client.post(match, json={"provider": "tmdb", "provider_id": "2"}, headers=admin)
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    job_id = uuid.UUID(first.json()["job_id"])
    async with sessions() as db:
        job = await db.get_one(Job, job_id)
        assert job.payload["match"] == {"provider": "tmdb", "provider_id": "2"}
    # One a worker has started cannot change.
    await execute(
        db_engine,
        "UPDATE jobs SET state = 'running', lease_owner = 'test', "
        "lease_expires_at = now() + interval '1 minute' WHERE id = :id",
        id=job_id,
    )
    third = await client.post(match, json={"provider": "tmdb", "provider_id": "3"}, headers=admin)
    assert third.status_code == 409
    assert third.json()["code"] == "metadata_match_in_progress"
    # The same pick again is simply that job.
    again = await client.post(match, json={"provider": "tmdb", "provider_id": "2"}, headers=admin)
    assert again.json()["job_id"] == str(job_id)

    refresh = await client.post(f"/api/v1/items/{hook}/metadata/refresh", headers=admin)
    assert refresh.status_code == 202
    library = await client.post(
        f"/api/v1/libraries/{catalogue.library_id}/metadata/refresh", headers=admin
    )
    assert library.status_code == 202
    async with sessions() as db:
        jobs = {
            job.idempotency_key: (job.payload, job.state)
            for job in await db.scalars(select(Job).where(Job.type == METADATA.name))
        }
    assert jobs[f"metadata-item:{hook}"][0]["refresh"] is True
    assert jobs[f"metadata-refresh:{catalogue.library_id}"] == (
        {"library_id": str(catalogue.library_id), "item_id": None, "refresh": True, "match": None},
        JobState.QUEUED,
    )
    actions = await fetch_value(
        db_engine, "SELECT array_agg(action ORDER BY created_at) FROM audit_events"
    )
    assert actions[-2:] == [
        "item.metadata_refresh_requested",
        "library.metadata_refresh_requested",
    ]
    response = await client.post(
        f"/api/v1/libraries/{uuid.uuid4()}/metadata/refresh", headers=admin
    )
    assert response.status_code == 404


async def test_music_libraries_are_not_matched(
    client: httpx.AsyncClient, admin: dict[str, str], catalogue: Catalogue, db_engine: AsyncEngine
) -> None:
    await execute(
        db_engine,
        "UPDATE libraries SET kind = :kind WHERE id = :id",
        kind=LibraryKind.MUSIC.value,
        id=catalogue.library_id,
    )
    response = await client.post(
        f"/api/v1/libraries/{catalogue.library_id}/metadata/refresh", headers=admin
    )
    assert response.status_code == 422
    assert response.json()["code"] == "item_not_matchable"
    response = await client.get(
        f"/api/v1/items/{catalogue.ids['band']}/match-candidates", headers=admin
    )
    assert response.json()["code"] == "item_not_matchable"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, ["tmdb", "tvmaze"]),
        ({"tmdb_api_key": None}, ["tvmaze"]),
        ({"metadata_providers": "tvmaze,tmdb"}, ["tvmaze", "tmdb"]),
        ({"metadata_providers": ""}, []),
    ],
)
async def test_attributions_and_disabled_providers(
    make_settings: SettingsFactory,
    media_dir: Path,
    create_user: UserFactory,
    catalogue: Catalogue,
    overrides: dict[str, Any],
    expected: list[str],
) -> None:
    from framehall.app import create_app
    from tests.conftest import open_client

    values: dict[str, Any] = {
        "media_roots": [media_dir],
        "tmdb_api_key": "0" * 32,
        "metadata_country": "DE",
        **overrides,
    }
    settings = make_settings(**values)
    assert settings.active_metadata_providers == expected
    await create_user("adam", role=UserRole.ADMIN)
    async for client in open_client(create_app(settings)):
        headers = bearer((await login(client, "adam"))["access_token"])
        credits = (await client.get("/api/v1/about/attributions", headers=headers)).json()
        assert [entry["provider"] for entry in credits] == expected
        assert all(entry["text"] and entry["url"].startswith("https://") for entry in credits)
        response = await client.post(
            f"/api/v1/items/{catalogue.ids['dark']}/metadata/refresh", headers=headers
        )
        if expected:
            assert response.status_code == 202
        else:
            assert response.status_code == 409
            assert response.json()["code"] == "metadata_providers_disabled"


def _logo_png(ink: int) -> bytes:
    """Type in one grey level on a transparent background, like provider logos."""
    from io import BytesIO

    from PIL import Image as Picture

    picture = Picture.new("RGBA", (92, 30), (0, 0, 0, 0))
    picture.paste((ink, ink, ink, 255), (10, 8, 82, 22))
    buffer = BytesIO()
    picture.save(buffer, "PNG")
    return buffer.getvalue()


async def test_a_logo_that_reads_on_dark_screens_is_stored(
    sessions: Sessions,
    settings: Settings,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
    images: FakeImages,
) -> None:
    """The best-voted logo is black type; the apps would show the title as text."""
    await _only(db_engine, catalogue, "hook")
    provider.found["Hook"] = [candidate("879", "Hook", 1991, MediaType.MOVIE)]
    provider.entries["879"] = hook_details(
        images=(
            Image(kind=ImageKind.LOGO, url=f"{TMDB}/hook-black.png", language="en", score=5),
            Image(kind=ImageKind.LOGO, url=f"{TMDB}/hook-white.png", language="en", score=4),
        )
    )
    images.images["https://image.tmdb.org/t/p/w92/hook-black.png"] = _logo_png(0)
    images.images["https://image.tmdb.org/t/p/w92/hook-white.png"] = _logo_png(255)

    await run(sessions, settings, MetadataPayload(library_id=catalogue.library_id))

    artwork = await _artwork(sessions, catalogue.ids["hook"])
    assert artwork[ArtworkKind.LOGO].source_url == "https://image.tmdb.org/t/p/w500/hook-white.png"
    assert images.fetched[:3] == [
        "https://image.tmdb.org/t/p/w92/hook-black.png",
        "https://image.tmdb.org/t/p/w92/hook-white.png",
        "https://image.tmdb.org/t/p/w500/hook-white.png",
    ]


def test_artwork_names_and_sizes(settings: Settings) -> None:
    for bad in ("../x.jpg", "a" * 32 + ".gif", "A" * 32 + ".jpg", "a" * 31 + ".jpg"):
        with pytest.raises(ValueError, match="not a stored artwork file name"):
            store.artwork_path(settings, bad)
    name = "ab" + "0" * 30 + ".webp"
    assert store.artwork_path(settings, name) == store.artwork_dir(settings) / "ab" / name
    assert (
        store.sized_url("https://image.tmdb.org/t/p/original/x.jpg", ImageKind.PROFILE)
        == "https://image.tmdb.org/t/p/w185/x.jpg"
    )
    assert (
        store.sized_url("https://image.tmdb.org/t/p/w92/x.jpg", ImageKind.BACKDROP)
        == "https://image.tmdb.org/t/p/w1280/x.jpg"
    )
    other = "https://static.tvmaze.com/uploads/images/original_untouched/1/1.jpg"
    assert store.sized_url(other, ImageKind.POSTER) == other
    written = store.write_artwork(settings, PNG, "image/png")
    assert written.endswith(".png")
    store.remove_artwork(settings, [written, "f" * 32 + ".jpg"])
    assert not store.artwork_path(settings, written).exists()

    kept, old, fresh = (store.write_artwork(settings, PNG, "image/png") for _ in range(3))
    for name in (kept, old):
        os.utime(store.artwork_path(settings, name), (1_000_000_000, 1_000_000_000))
    stray = store.artwork_path(settings, old).parent / "notes.txt"
    stray.write_text("not ours")
    os.utime(stray, (1_000_000_000, 1_000_000_000))
    assert store.sweep_artwork(settings, {kept}, older_than=1_500_000_000) == 1
    assert store.artwork_path(settings, kept).exists()
    assert not store.artwork_path(settings, old).exists()
    assert store.artwork_path(settings, fresh).exists()
    assert stray.exists()
    assert store.sweep_artwork(settings, set(), older_than=1_000_000_000) == 0


# Titles to check (Studio's match review)


async def _states(db_engine: AsyncEngine, **states: tuple[uuid.UUID, MetadataState]) -> None:
    async with create_sessionmaker(db_engine)() as db:
        for item_id, state in states.values():
            item = await db.get_one(MediaItem, item_id)
            item.metadata_state = state
        await db.commit()


async def test_items_can_be_listed_by_match_state(
    client: httpx.AsyncClient, admin: dict[str, str], catalogue: Catalogue, db_engine: AsyncEngine
) -> None:
    ids = catalogue.ids
    await _states(
        db_engine,
        matrix=(ids["matrix"], MetadataState.NEEDS_CONFIRMATION),
        hook=(ids["hook"], MetadataState.MATCHED),
        dark=(ids["dark"], MetadataState.MANUAL),
    )

    async def listed(*states: str, **filters: str) -> dict[str, str]:
        params: list[tuple[str, str | int | float | bool | None]] = [
            ("library_id", str(catalogue.library_id))
        ]
        params += [("metadata_state", state) for state in states]
        params += list(filters.items())
        response = await client.get("/api/v1/items", params=params, headers=admin)
        assert response.status_code == 200, response.text
        return {item["title"]: item["metadata_state"] for item in response.json()["items"]}

    assert await listed("needs_confirmation") == {"The Matrix": "needs_confirmation"}
    assert await listed("needs_confirmation", "unmatched", kind="movie") == {
        "The Matrix": "needs_confirmation",
        "Bambi": "unmatched",
        "100% Home_Video": "unmatched",
    }
    everything = await listed()
    assert (everything["Hook"], everything["Dark"]) == ("matched", "manual")
    response = await client.get("/api/v1/items", params={"metadata_state": "lost"}, headers=admin)
    assert response.status_code == 422
    detail = (await client.get(f"/api/v1/items/{ids['matrix']}", headers=admin)).json()
    assert detail["metadata_state"] == "needs_confirmation"


async def test_an_administrator_searches_the_providers_for_a_title(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    viewer: dict[str, str],
    catalogue: Catalogue,
    db_engine: AsyncEngine,
    provider: FakeProvider,
) -> None:
    matrix = catalogue.ids["matrix"]
    await _states(db_engine, matrix=(matrix, MetadataState.NEEDS_CONFIRMATION))
    provider.found["Matrix Reloaded"] = [
        candidate("605", "The Matrix Revolutions", 2003, MediaType.MOVIE),
        candidate("604", "The Matrix Reloaded", 2003, MediaType.MOVIE),
    ]
    path = f"/api/v1/items/{matrix}/match-search"
    params = {"q": "  Matrix \n Reloaded ", "year": "2003"}
    assert (await client.get(path, params=params, headers=viewer)).status_code == 403
    assert provider.searches == []

    response = await client.get(path, params=params, headers=admin)
    assert response.status_code == 200, response.text
    found = response.json()
    # Only the title, on one line, reaches the provider.
    assert provider.searches == ["Matrix Reloaded"]
    assert (found["metadata_state"], found["provider"], found["provider_id"]) == (
        "needs_confirmation",
        None,
        None,
    )
    assert [c["provider_id"] for c in found["candidates"]] == ["604", "605"]  # best first
    assert found["candidates"][0] == {
        "provider": "tmdb",
        "provider_id": "604",
        "media_type": "movie",
        "title": "The Matrix Reloaded",
        "original_title": None,
        "year": 2003,
        "overview": "An overview.",
        "score": found["candidates"][0]["score"],
    }
    assert found["candidates"][0]["score"] > found["candidates"][1]["score"]

    provider.searches.clear()
    for bad, code in (
        ({"q": " \n "}, "query_blank"),
        ({"q": "x" * 201}, "validation_error"),
        ({"q": "Matrix", "year": "99"}, "validation_error"),
    ):
        response = await client.get(path, params=bad, headers=admin)
        assert (response.status_code, response.json()["code"]) == (422, code)
    response = await client.get(
        f"/api/v1/items/{catalogue.ids['band']}/match-search", params=params, headers=admin
    )
    assert response.json()["code"] == "item_not_matchable"
    response = await client.get(
        f"/api/v1/items/{uuid.uuid4()}/match-search", params=params, headers=admin
    )
    assert response.status_code == 404
    assert provider.searches == []


async def test_a_failing_or_slow_provider_answers_503(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    catalogue: Catalogue,
    provider: FakeProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = f"/api/v1/items/{catalogue.ids['dark']}/match-search"

    async def fail() -> None:
        raise ProviderRateLimitedError("tmdb", "slow down", retry_after=10)

    provider.hook = fail
    response = await client.get(path, params={"q": "Dark"}, headers=admin)
    assert (response.status_code, response.json()["code"]) == (503, "metadata_provider_unavailable")

    async def hang() -> None:
        await asyncio.sleep(5)

    provider.hook = hang
    monkeypatch.setattr(metadata_router, "MATCH_SEARCH_TIMEOUT_SECONDS", 0.05)
    response = await client.get(path, params={"q": "Dark"}, headers=admin)
    assert (response.status_code, response.json()["code"]) == (503, "metadata_provider_unavailable")


async def test_a_search_needs_a_provider_that_lists_such_titles(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    catalogue: Catalogue,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = f"/api/v1/items/{catalogue.ids['hook']}/match-search"

    @asynccontextmanager
    async def shows_only(settings: Settings) -> AsyncIterator[matching.Providers]:
        del settings
        yield matching.Providers([TvmazeOnly()], {})

    monkeypatch.setattr(matching, "open_providers", shows_only)
    response = await client.get(path, params={"q": "Hook"}, headers=admin)
    assert (response.status_code, response.json()["code"]) == (
        422,
        "metadata_provider_unsupported",
    )
    settings: Settings = app.state.settings
    monkeypatch.setattr(
        app.state, "settings", settings.model_copy(update={"metadata_providers": []})
    )
    response = await client.get(path, params={"q": "Hook"}, headers=admin)
    assert (response.status_code, response.json()["code"]) == (409, "metadata_providers_disabled")


async def test_searches_are_limited_per_account_and_for_the_server(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    catalogue: Catalogue,
    create_user: UserFactory,
    provider: FakeProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        metadata_router, "MATCH_SEARCHES_PER_ACCOUNT", Limit("match-search-account", 2, 60)
    )
    monkeypatch.setattr(
        metadata_router, "MATCH_SEARCHES_PER_SERVER", Limit("match-search-server", 3, 60)
    )
    await create_user("berta", role=UserRole.ADMIN)
    other = bearer((await login(client, "berta"))["access_token"])
    path = f"/api/v1/items/{catalogue.ids['hook']}/match-search"
    statuses = [
        (await client.get(path, params={"q": "Hook"}, headers=headers)).status_code
        for headers in (admin, admin, admin, other, other)
    ]
    assert statuses == [200, 200, 429, 200, 429]  # the third of the server's three
    response = await client.get(path, params={"q": "Hook"}, headers=other)
    assert response.headers["retry-after"]
    assert len(provider.searches) == 3


@dataclass
class TvmazeOnly(FakeProvider):
    name: ClassVar[str] = "tvmaze"
    media_types: ClassVar[frozenset[MediaType]] = frozenset({MediaType.SHOW})
