"""Search, people pages and the new ``/items`` filters (``GET /api/v1/search``)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.auth.rate_limit import Limit
from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.library import matching
from framehall.library import search as search_service
from framehall.library.models import (
    ItemKind,
    ItemPerson,
    Library,
    LibraryKind,
    MediaItem,
    Person,
    PersonRole,
)
from framehall.library.scan import sort_title
from framehall.metadata.ids import ExternalIdKey
from framehall.metadata.models import Attribution, Candidate, Details, MediaType, SeasonInfo
from framehall.metadata.models import Person as ProviderPerson
from framehall.metadata.providers import MetadataProvider, ProviderUnavailableError
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, login
from tests.conftest import SettingsFactory

# Built at run time: secret scanners need not look at a made-up key.
TMDB_KEY = "ab" * 16


@dataclass
class Shelf:
    ids: dict[str, uuid.UUID] = field(default_factory=dict)
    people: dict[str, uuid.UUID] = field(default_factory=dict)


@pytest.fixture
def settings(make_settings: SettingsFactory, media_dir: Path) -> Settings:
    return make_settings(media_roots=[media_dir], metadata_providers="tmdb", tmdb_api_key=TMDB_KEY)


@pytest.fixture
async def shelf(db_engine: AsyncEngine) -> Shelf:
    """Movies, two shows and a home video, with people credited by a provider."""
    sessions = create_sessionmaker(db_engine)
    base = datetime(2026, 1, 1, tzinfo=UTC)
    shelf = Shelf()
    async with sessions() as db:
        library = Library(name="Filme", kind=LibraryKind.MOVIES)
        db.add(library)
        await db.flush()

        async def item(name: str, kind: ItemKind, title: str, **values: Any) -> MediaItem:
            row = MediaItem(
                library_id=library.id,
                kind=kind,
                match_key=f"{kind}:{name}",
                title=title,
                sort_title=sort_title(title),
                created_at=base + timedelta(days=len(shelf.ids)),
                **values,
            )
            db.add(row)
            await db.flush()
            shelf.ids[name] = row.id
            return row

        async def person(name: str, provider_id: str) -> Person:
            row = Person(name=name, provider="tmdb", provider_id=provider_id, image_version=0)
            db.add(row)
            await db.flush()
            shelf.people[name] = row.id
            return row

        async def credit(
            item_name: str,
            who: Person,
            role: PersonRole,
            position: int = 0,
            character: str | None = None,
        ) -> None:
            db.add(
                ItemPerson(
                    item_id=shelf.ids[item_name],
                    role=role,
                    position=position,
                    person_id=who.id,
                    character=character,
                )
            )

        await item(
            "amelie",
            ItemKind.MOVIE,
            "Amélie",
            original_title="Le Fabuleux Destin d'Amélie Poulain",
            year=2001,
            age_rating=12,
            genres=["Komödie", "Liebesfilm"],
        )
        await item(
            "delicatessen",
            ItemKind.MOVIE,
            "Delicatessen",
            year=1991,
            age_rating=16,
            genres=["Komödie"],
        )
        await item(
            "knight",
            ItemKind.MOVIE,
            "The Dark Knight",
            year=2008,
            age_rating=12,
            genres=["Action", "Krimi", "Drama"],
            external_ids={"tmdb": "155"},
        )
        await item(
            "interstellar",
            ItemKind.MOVIE,
            "Interstellar",
            year=2014,
            age_rating=12,
            genres=["Abenteuer", "Drama", "Science Fiction"],
            external_ids={"tmdb": "157336"},
        )
        await item(
            "pate",
            ItemKind.MOVIE,
            "Der Pate",
            year=1972,
            age_rating=16,
            genres=["Drama", "Krimi"],
            external_ids={"tmdb": "238"},
        )
        await item("bambi", ItemKind.MOVIE, "Bambi", year=1942, age_rating=0, genres=["Animation"])
        await item(
            "spider",
            ItemKind.MOVIE,
            "Spider-Man: No Way Home",
            year=2021,
            age_rating=12,
            genres=["Action"],
        )
        await item("hook", ItemKind.MOVIE, "Hook", year=1991, age_rating=12, genres=["Abenteuer"])
        await item(
            "knight_day",
            ItemKind.MOVIE,
            "Knight and Day",
            year=2010,
            age_rating=12,
            genres=["Action", "Abenteuer"],
        )
        await item("urlaub", ItemKind.VIDEO, "Urlaub am Meer", year=1999)
        dark = await item("dark", ItemKind.SHOW, "Dark", year=2017, age_rating=12, genres=["Drama"])
        season = await item(
            "dark1",
            ItemKind.SEASON,
            "Staffel 1",
            parent_id=dark.id,
            show_id=dark.id,
            season_number=1,
            age_rating=12,
        )
        await item(
            "secrets",
            ItemKind.EPISODE,
            "Secrets",
            parent_id=season.id,
            show_id=dark.id,
            season_number=1,
            episode_number=1,
            age_rating=12,
        )
        lost = await item("lost", ItemKind.SHOW, "Lost", year=2004, age_rating=12)
        await item(
            "pilot",
            ItemKind.EPISODE,
            "Secrets",
            parent_id=lost.id,
            show_id=lost.id,
            season_number=1,
            episode_number=5,
            age_rating=12,
        )

        jeunet = await person("Jean-Pierre Jeunet", "2419")
        tautou = await person("Audrey Tautou", "2405")
        nolan = await person("Christopher Nolan", "525")
        caine = await person("Michael Caine", "3895")
        bale = await person("Christian Bale", "3894")
        await credit("amelie", jeunet, PersonRole.DIRECTOR)
        await credit("amelie", jeunet, PersonRole.WRITER)
        await credit("amelie", tautou, PersonRole.CAST, character="Amélie Poulain")
        await credit("delicatessen", jeunet, PersonRole.DIRECTOR)
        await credit("knight", nolan, PersonRole.DIRECTOR)
        await credit("knight", nolan, PersonRole.WRITER)
        await credit("knight", bale, PersonRole.CAST, 0, "Bruce Wayne")
        await credit("knight", caine, PersonRole.CAST, 1, "Alfred")
        await credit("interstellar", nolan, PersonRole.DIRECTOR)
        await credit("interstellar", caine, PersonRole.CAST, 0, "Professor Brand")
        # A guest part in an episode counts for the show.
        await credit("secrets", caine, PersonRole.CAST, 0, "Der Fremde")
        await db.commit()
    return shelf


@dataclass
class FakeTmdb(MetadataProvider):
    name: ClassVar[str] = "tmdb"
    display_name: ClassVar[str] = "Fake TMDB"
    attribution: ClassVar[Attribution] = Attribution(
        provider="tmdb", text="Fake", url="https://www.themoviedb.org/"
    )
    media_types: ClassVar[frozenset[MediaType]] = frozenset({MediaType.MOVIE, MediaType.SHOW})

    titles: dict[str, Details] = field(default_factory=dict)
    searches: list[str] = field(default_factory=list)
    failure: Exception | None = None
    delay: float = 0.0

    async def search(
        self, media_type: MediaType, title: str, year: int | None, *, language: str
    ) -> list[Candidate]:
        self.searches.append(title)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.failure is not None:
            raise self.failure
        found = self.titles.get(title.casefold())
        if found is None or found.media_type != media_type:
            return []
        return [
            Candidate(
                provider="tmdb",
                provider_id=found.provider_id,
                media_type=found.media_type,
                title=found.title,
                year=found.year,
                popularity=10.0,
            )
        ]

    async def details(self, media_type: MediaType, provider_id: str, *, language: str) -> Details:
        return next(d for d in self.titles.values() if d.provider_id == provider_id)

    async def season(self, show_id: str, season_number: int, *, language: str) -> SeasonInfo:
        raise NotImplementedError

    async def find(self, media_type: MediaType, key: ExternalIdKey, value: str) -> list[Candidate]:
        return []


INCEPTION = Details(
    provider="tmdb",
    provider_id="27205",
    media_type=MediaType.MOVIE,
    title="Inception",
    year=2010,
    genres=("Action", "Science Fiction", "Abenteuer"),
    certifications={"US": "PG-13"},
    external_ids={"tmdb": "27205"},
    people=(
        ProviderPerson(name="Christopher Nolan", job="Director", provider_id="525"),
        ProviderPerson(name="Leonardo DiCaprio", job="Actor", provider_id="6193"),
        ProviderPerson(name="Michael Caine", job="Actor", provider_id="3895"),
    ),
)
GODFATHER = Details(
    provider="tmdb",
    provider_id="238",
    media_type=MediaType.MOVIE,
    title="The Godfather",
    year=1972,
    genres=("Drama", "Krimi"),
    certifications={"US": "R"},
    external_ids={"tmdb": "238"},
)


@pytest.fixture
def tmdb() -> FakeTmdb:
    return FakeTmdb(titles={"inception": INCEPTION, "the godfather": GODFATHER})


@pytest.fixture(autouse=True)
def fake_providers(monkeypatch: pytest.MonkeyPatch, tmdb: FakeTmdb) -> None:
    @asynccontextmanager
    async def open_fake(settings: Settings) -> AsyncIterator[matching.Providers]:
        del settings
        yield matching.Providers([tmdb], {})

    monkeypatch.setattr(matching, "open_providers", open_fake)


async def _select_profile(
    client: httpx.AsyncClient, headers: dict[str, str], name: str | None = None
) -> None:
    profiles = (await client.get("/api/v1/profiles", headers=headers)).json()["items"]
    chosen = next(p for p in profiles if name is None or p["display_name"] == name)
    response = await client.post(
        f"/api/v1/profiles/{chosen['id']}/select", json={}, headers=headers
    )
    assert response.status_code == 200, response.text


async def _search(
    client: httpx.AsyncClient, headers: dict[str, str], q: str, **params: Any
) -> dict[str, Any]:
    response = await client.get("/api/v1/search", params={"q": q, **params}, headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _titles(entries: list[dict[str, Any]]) -> list[str]:
    return [entry["title"] for entry in entries]


def _suggested(body: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    return [(entry["item"]["title"], entry["because"]) for entry in body["suggestions"]["items"]]


async def test_titles_match_without_case_accents_or_punctuation(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    body = await _search(client, viewer, "AMELIE")
    assert _titles(body["items"]) == ["Amélie"]
    assert body["q"] == "AMELIE"
    assert body["items"][0]["id"] == str(shelf.ids["amelie"])
    # The original title counts too, and punctuation is a space.
    assert _titles((await _search(client, viewer, "fabuleux destin"))["items"]) == ["Amélie"]
    assert _titles((await _search(client, viewer, "spider man"))["items"]) == [
        "Spider-Man: No Way Home"
    ]
    assert _titles((await _search(client, viewer, "  spider-man:  "))["items"]) == [
        "Spider-Man: No Way Home"
    ]
    # Exact, then prefix, then word start, then anywhere.
    assert _titles((await _search(client, viewer, "dark"))["items"]) == ["Dark", "The Dark Knight"]
    assert _titles((await _search(client, viewer, "knight"))["items"]) == [
        "Knight and Day",
        "The Dark Knight",
    ]
    assert _titles((await _search(client, viewer, "ark"))["items"]) == ["Dark", "The Dark Knight"]
    # Enough titles: no suggestions.
    body = await _search(client, viewer, "e")
    assert len(body["items"]) >= 3
    assert body["suggestions"] is None
    assert len((await _search(client, viewer, "e", limit=2))["items"]) == 2


async def test_episodes_need_their_exact_title_and_follow_their_show(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    body = await _search(client, viewer, "secrets")
    assert [(entry["kind"], entry["title"]) for entry in body["items"]] == [
        ("show", "Dark"),
        ("episode", "Secrets"),
        ("show", "Lost"),
        ("episode", "Secrets"),
    ]
    assert _titles((await _search(client, viewer, "secret"))["items"]) == []


async def test_people_with_their_items(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    body = await _search(client, viewer, "nolan")
    assert body["items"] == []
    [nolan] = body["people"]
    assert nolan["id"] == str(shelf.people["Christopher Nolan"])
    assert nolan["name"] == "Christopher Nolan"
    assert nolan["known_for"] == "director"
    assert nolan["item_count"] == 2
    assert nolan["image"] is None
    assert _titles(nolan["items"]) == ["Interstellar", "The Dark Knight"]
    # An episode's credit counts for its show.
    [caine] = (await _search(client, viewer, "michael caine"))["people"]
    assert caine["known_for"] == "cast"
    assert _titles(caine["items"]) == ["Dark", "Interstellar", "The Dark Knight"]
    # Several people: the best name match, then the one with more items.
    names = [person["name"] for person in (await _search(client, viewer, "chris"))["people"]]
    assert names == ["Christopher Nolan", "Christian Bale"]  # more items first
    jeunet = (await _search(client, viewer, "jeunet"))["people"][0]
    assert jeunet["known_for"] == "director"
    assert _titles(jeunet["items"]) == ["Amélie", "Delicatessen"]


async def test_years_decades_and_genres(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    body = await _search(client, viewer, "1991")
    assert body["year"] == {
        "from": 1991,
        "to": 1991,
        "items": body["year"]["items"],
    }
    assert _titles(body["year"]["items"]) == ["Delicatessen", "Hook"]
    for decade in ("90er", "1990s", "90s"):
        body = await _search(client, viewer, decade)
        assert (body["year"]["from"], body["year"]["to"]) == (1990, 1999), decade
        assert _titles(body["year"]["items"]) == ["Urlaub am Meer", "Delicatessen", "Hook"]
    assert (await _search(client, viewer, "1800"))["year"] is None
    assert (await _search(client, viewer, "dark"))["year"] is None

    body = await _search(client, viewer, "KOMODIE")
    assert body["genre"]["name"] == "Komödie"
    assert _titles(body["genre"]["items"]) == ["Amélie", "Delicatessen"]
    assert _titles((await _search(client, viewer, "drama"))["genre"]["items"]) == [
        "Dark",
        "Interstellar",
        "The Dark Knight",
        "Der Pate",
    ]
    # Other languages and spellings of the same genre, named in the server's language.
    body = await _search(client, viewer, "Comedy")
    assert body["genre"]["name"] == "Comedy"
    assert _titles(body["genre"]["items"]) == ["Amélie", "Delicatessen"]
    assert _titles((await _search(client, viewer, "crime"))["genre"]["items"]) == [
        "The Dark Knight",
        "Der Pate",
    ]
    assert (await _search(client, viewer, "Science-Fiction"))["genre"]["name"] == "Science Fiction"
    assert (await _search(client, viewer, "Western"))["genre"] is None


async def test_spelling_suggestions_without_a_lookup(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf, tmdb: FakeTmdb
) -> None:
    body = await _search(client, viewer, "interstelar")
    assert body["items"] == []
    assert body["suggestions"]["looked_up"] is None
    assert _suggested(body) == [
        ("Interstellar", [{"kind": "spelling", "role": None, "name": None}])
    ]
    # A misspelt word of a longer title, here the original one.
    body = await _search(client, viewer, "Fabulex")
    assert [title for title, _ in _suggested(body)] == ["Amélie"]
    # Found titles are not suggested again.
    body = await _search(client, viewer, "hook")
    assert _titles(body["items"]) == ["Hook"]
    assert "Hook" not in [title for title, _ in _suggested(body)]
    assert (await _search(client, viewer, "xq"))["suggestions"] == {
        "looked_up": None,
        "items": [],
    }
    # Without suggest=true nothing leaves the server.
    assert tmdb.searches == []


async def test_a_looked_up_title_brings_similar_ones(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf, tmdb: FakeTmdb
) -> None:
    body = await _search(client, viewer, "Inception", suggest="true")
    assert body["items"] == []
    assert body["suggestions"]["looked_up"] == {
        "title": "Inception",
        "year": 2010,
        "kind": "movie",
        "provider": "tmdb",
    }
    suggested = _suggested(body)
    nolan_and_caine = [
        {"kind": "person", "role": "director", "name": "Christopher Nolan"},
        {"kind": "person", "role": "cast", "name": "Michael Caine"},
    ]
    assert suggested[:2] == [
        ("Interstellar", nolan_and_caine),
        ("The Dark Knight", nolan_and_caine),
    ]
    # Genres alone (Abenteuer, Science Fiction, Action) and the year score lower.
    assert ("Hook", [{"kind": "genre", "role": None, "name": "Abenteuer"}]) not in suggested
    assert suggested[2:] == [
        (
            "Knight and Day",
            [
                {"kind": "genre", "role": None, "name": "Action"},
                {"kind": "genre", "role": None, "name": "Adventure"},
            ],
        )
    ]
    searched = len(tmdb.searches)
    assert searched > 0
    # A day-long cache: the same query (also spelt differently) asks nobody.
    again = await _search(client, viewer, "  INCEPTION ", suggest="true")
    assert again["suggestions"] == body["suggestions"]
    assert len(tmdb.searches) == searched


async def test_the_same_title_under_another_name_comes_first(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    body = await _search(client, viewer, "The Godfather", suggest="true")
    assert body["items"] == []
    assert body["suggestions"]["looked_up"]["title"] == "The Godfather"
    first, because = _suggested(body)[0]
    assert first == "Der Pate"
    assert because == [{"kind": "same_title", "role": None, "name": None}]


async def test_lookups_fall_back_to_spelling(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    shelf: Shelf,
    tmdb: FakeTmdb,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Nothing found at the provider: spelling, and that answer is cached too.
    body = await _search(client, viewer, "Interstelar", suggest="true")
    assert body["suggestions"]["looked_up"] is None
    assert [title for title, _ in _suggested(body)] == ["Interstellar"]
    searched = len(tmdb.searches)
    await _search(client, viewer, "interstelar", suggest="true")
    assert len(tmdb.searches) == searched

    # A failing provider is not cached.
    tmdb.failure = ProviderUnavailableError("tmdb", "down")
    body = await _search(client, viewer, "Inception", suggest="true")
    assert body["suggestions"]["looked_up"] is None
    tmdb.failure = None

    # Slow providers are given up on.
    monkeypatch.setattr(search_service, "LOOKUP_TIMEOUT_SECONDS", 0.05)
    tmdb.delay = 1.0
    body = await _search(client, viewer, "Inception", suggest="true")
    assert body["suggestions"]["looked_up"] is None
    tmdb.delay = 0.0
    body = await _search(client, viewer, "Inception", suggest="true")
    assert body["suggestions"]["looked_up"]["title"] == "Inception"

    # Short queries are never looked up.
    before = len(tmdb.searches)
    await _search(client, viewer, "in", suggest="true")
    assert len(tmdb.searches) == before


async def test_lookups_are_limited_per_account_and_server(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    create_user: UserFactory,
    shelf: Shelf,
    tmdb: FakeTmdb,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        search_service, "LOOKUPS_PER_ACCOUNT", Limit("search-lookup-account", 2, 60)
    )
    monkeypatch.setattr(search_service, "LOOKUPS_PER_SERVER", Limit("search-lookup-server", 3, 60))
    for query in ("Inception", "The Godfather"):
        body = await _search(client, viewer, query, suggest="true")
        assert body["suggestions"]["looked_up"] is not None, query
    searched = len(tmdb.searches)
    # The account's third lookup does not happen (no 429: spelling instead).
    body = await _search(client, viewer, "Oppenheimer", suggest="true")
    assert body["suggestions"]["looked_up"] is None
    assert len(tmdb.searches) == searched
    # Cached answers cost nothing.
    assert (await _search(client, viewer, "inception", suggest="true"))["suggestions"][
        "looked_up"
    ] is not None
    # The server's limit holds across accounts.
    await create_user("ben", role=UserRole.USER)
    ben = bearer((await login(client, "ben"))["access_token"])
    await _search(client, ben, "Tenet", suggest="true")
    after = len(tmdb.searches)
    assert after > searched
    await _search(client, ben, "Memento", suggest="true")
    assert len(tmdb.searches) == after


async def test_each_account_has_its_own_lookup_cache(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    create_user: UserFactory,
    shelf: Shelf,
    tmdb: FakeTmdb,
) -> None:
    """Security SE-1: a cached answer is faster, so it must not tell one account
    what another searched for."""
    await _search(client, viewer, "Inception", suggest="true")
    searched = len(tmdb.searches)
    await _search(client, viewer, "inception", suggest="true")
    assert len(tmdb.searches) == searched
    await create_user("ben", role=UserRole.USER)
    ben = bearer((await login(client, "ben"))["access_token"])
    body = await _search(client, ben, "Inception", suggest="true")
    assert body["suggestions"]["looked_up"]["title"] == "Inception"
    assert len(tmdb.searches) > searched


async def test_lookups_can_be_turned_off(
    make_settings: SettingsFactory,
    media_dir: Path,
    shelf: Shelf,
    tmdb: FakeTmdb,
    create_user: UserFactory,
) -> None:
    from framehall.app import create_app
    from tests.conftest import open_client

    app = create_app(
        make_settings(
            media_roots=[media_dir],
            metadata_providers="tmdb",
            tmdb_api_key=TMDB_KEY,
            search_lookups=False,
        )
    )
    async for client in open_client(app):
        await create_user("anna", role=UserRole.USER)
        headers = bearer((await login(client, "anna"))["access_token"])
        body = await _search(client, headers, "Inceptoin", suggest="true")
        assert body["suggestions"]["looked_up"] is None
    assert tmdb.searches == []


async def test_restricted_profiles_find_only_what_they_may_see(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    admin: dict[str, str],
    shelf: Shelf,
    tmdb: FakeTmdb,
) -> None:
    await create_user("kid", role=UserRole.CHILD)
    kid = bearer((await login(client, "kid"))["access_token"])
    response = await client.get("/api/v1/search", params={"q": "bambi"}, headers=kid)
    assert response.status_code == 409
    assert response.json()["code"] == "profile_required"
    await _select_profile(client, kid)  # max_age_rating 0, unrated hidden
    assert _titles((await _search(client, kid, "bambi"))["items"]) == ["Bambi"]
    for hidden in ("dark", "secrets", "der pate", "urlaub"):
        assert (await _search(client, kid, hidden))["items"] == [], hidden
    body = await _search(client, kid, "nolan")
    assert body["people"] == []
    assert (await _search(client, kid, "drama"))["genre"] is None
    assert (await _search(client, kid, "90er"))["year"] is None
    assert (await _search(client, kid, "interstelar"))["suggestions"]["items"] == []
    response = await client.get(f"/api/v1/people/{shelf.people['Christopher Nolan']}", headers=kid)
    assert response.status_code == 404
    assert response.json()["code"] == "person_not_found"

    # A profile up to 16: the looked-up title shows only when its certification fits.
    user = await create_user("teen_parent", role=UserRole.USER)
    response = await client.post(
        f"/api/v1/users/{user.id}/profiles",
        json={"display_name": "Teen", "is_child": True, "max_age_rating": 16},
        headers=admin,
    )
    assert response.status_code == 201, response.text
    teen = bearer((await login(client, "teen_parent"))["access_token"])
    await _select_profile(client, teen, "Teen")
    body = await _search(client, teen, "Inception", suggest="true")
    assert body["suggestions"]["looked_up"]["title"] == "Inception"  # PG-13 is 13
    body = await _search(client, teen, "The Godfather", suggest="true")
    assert body["suggestions"]["looked_up"] is None  # R is 17
    assert [title for title, _ in _suggested(body)] == []
    # A title without any certification does not fit either.
    tmdb.titles["inception"] = INCEPTION.model_copy(update={"certifications": {}})
    body = await _search(client, teen, "Inception 2010", suggest="true")
    assert body["suggestions"]["looked_up"] is None
    [caine] = (await _search(client, teen, "caine"))["people"]
    assert caine["item_count"] == 3


async def test_person_pages(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    response = await client.get(f"/api/v1/people/{shelf.people['Michael Caine']}", headers=viewer)
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["name"] == "Michael Caine"
    assert page["known_for"] == "cast"
    assert [
        (entry["item"]["title"], entry["roles"], entry["character"]) for entry in page["items"]
    ] == [
        ("Dark", ["cast"], "Der Fremde"),
        ("Interstellar", ["cast"], "Professor Brand"),
        ("The Dark Knight", ["cast"], "Alfred"),
    ]
    page = (
        await client.get(f"/api/v1/people/{shelf.people['Christopher Nolan']}", headers=viewer)
    ).json()
    assert [(entry["item"]["title"], entry["roles"]) for entry in page["items"]] == [
        ("Interstellar", ["director"]),
        ("The Dark Knight", ["director", "writer"]),
    ]
    response = await client.get(f"/api/v1/people/{uuid.uuid4()}", headers=viewer)
    assert response.status_code == 404
    assert response.json()["code"] == "person_not_found"


async def test_items_by_year_range_and_person(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    async def titles(**params: Any) -> list[str]:
        response = await client.get("/api/v1/items", params=params, headers=viewer)
        assert response.status_code == 200, response.text
        return [item["title"] for item in response.json()["items"]]

    assert await titles(kind="movie", year_from=1990, year_to=2001) == [
        "Amélie",
        "Delicatessen",
        "Hook",
    ]
    assert await titles(kind="movie", year_from=2010) == [
        "Interstellar",
        "Knight and Day",
        "Spider-Man: No Way Home",
    ]
    assert await titles(kind="movie", year_to=1950) == ["Bambi"]
    nolan = str(shelf.people["Christopher Nolan"])
    assert await titles(person_id=nolan) == ["The Dark Knight", "Interstellar"]
    assert await titles(person_id=nolan, role="writer") == ["The Dark Knight"]
    assert await titles(person_id=nolan, role="cast") == []
    caine = str(shelf.people["Michael Caine"])
    assert await titles(person_id=caine, kind="show") == ["Dark"]
    response = await client.get(
        "/api/v1/items", params={"person_id": nolan, "role": "producer"}, headers=viewer
    )
    assert response.status_code == 422


async def test_queries_are_checked(
    client: httpx.AsyncClient, viewer: dict[str, str], shelf: Shelf
) -> None:
    invalid: list[dict[str, str | int]] = [
        {},
        {"q": ""},
        {"q": "x" * 101},
        {"q": "a", "limit": 51},
        {"q": "a", "limit": 0},
    ]
    for params in invalid:
        response = await client.get("/api/v1/search", params=params, headers=viewer)
        assert response.status_code == 422, params
    response = await client.get("/api/v1/search", params={"q": "   "}, headers=viewer)
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_query"
    # Only punctuation folds to nothing: an empty answer, not an error.
    body = await _search(client, viewer, "!!!")
    assert body["items"] == []
    assert body["people"] == []
    assert body["suggestions"] == {"looked_up": None, "items": []}
    # LIKE wildcards are ordinary characters.
    assert _titles((await _search(client, viewer, "%"))["items"]) == []
    assert _titles((await _search(client, viewer, "_"))["items"]) == []
    assert len((await _search(client, viewer, "x" * 100))["items"]) == 0
