from __future__ import annotations

from datetime import date

import httpx
import pytest

from framehall.metadata import ImageKind, MediaType
from framehall.metadata.providers import (
    ProviderNotConfiguredError,
    ProviderNotFoundError,
    TmdbProvider,
    check_api_key,
)
from framehall.metadata.providers.tmdb import HOSTS, image_url
from tests.metadata import provider_data as data
from tests.metadata.fakes import FakeServer, http, json_response

API = "api.themoviedb.org"


def provider(server: FakeServer, key: str = data.TMDB_TOKEN) -> TmdbProvider:
    return TmdbProvider(key, http("tmdb", HOSTS, server))


def test_keys() -> None:
    assert check_api_key(data.TMDB_KEY) == "api_key"
    assert check_api_key(f" {data.TMDB_TOKEN} ") == "read_access_token"
    for bad in ("", "abc", data.TMDB_KEY.upper(), "eyJ.x.y", data.TMDB_KEY + "&x=1"):
        with pytest.raises(ProviderNotConfiguredError):
            check_api_key(bad)
    assert data.TMDB_TOKEN not in repr(
        TmdbProvider(data.TMDB_TOKEN, http("tmdb", HOSTS, FakeServer()))
    )


async def test_read_access_token_goes_in_a_header() -> None:
    server = FakeServer()
    server.json(API, "/3/search/movie", data.TMDB_SEARCH_MOVIE)
    await provider(server).search(MediaType.MOVIE, "Inception", 2010, language="de-DE")
    seen = server.seen[0]
    assert seen.headers["authorization"] == f"Bearer {data.TMDB_TOKEN}"
    assert "api_key" not in seen.query


async def test_api_key_goes_in_the_query() -> None:
    server = FakeServer()
    server.json(API, "/3/search/movie", data.TMDB_SEARCH_MOVIE)
    await provider(server, data.TMDB_KEY).search(MediaType.MOVIE, "Inception", None, language="de")
    seen = server.seen[0]
    assert seen.query["api_key"] == data.TMDB_KEY
    assert "authorization" not in seen.headers


async def test_search_movie() -> None:
    server = FakeServer()
    server.json(API, "/3/search/movie", data.TMDB_SEARCH_MOVIE)
    found = await provider(server).search(
        MediaType.MOVIE, "Inception &x=1\n", 2010, language="de-DE"
    )
    assert [(c.provider_id, c.title, c.year) for c in found] == [
        ("27205", "Inception", 2010),
        ("64956", "Inception: The Cobol Job", 2010),
    ]
    assert found[0].poster_url == "https://image.tmdb.org/t/p/w342/oYuLEt3zVCKq57qu2F8dT7NIa6f.jpg"
    assert found[0].external_ids == {"tmdb": "27205"}
    query = server.seen[0].query
    assert query == {
        "query": "Inception &x=1",
        "language": "de-DE",
        "include_adult": "false",
        "page": "1",
        "year": "2010",
    }


async def test_search_retries_without_year() -> None:
    server = FakeServer()
    answers = iter([{"results": []}, data.TMDB_SEARCH_MOVIE])
    server.route(API, "/3/search/movie", lambda _r: json_response(next(answers)))
    found = await provider(server).search(MediaType.MOVIE, "Inception", 2011, language="de-DE")
    assert len(found) == 2
    assert "year" in server.seen[0].query
    assert "year" not in server.seen[1].query


async def test_search_show_uses_first_air_date_year() -> None:
    server = FakeServer()
    server.json(
        API,
        "/3/search/tv",
        {"results": [{"id": 1396, "name": "Breaking Bad", "first_air_date": "2008-01-20"}]},
    )
    found = await provider(server).search(MediaType.SHOW, "Breaking Bad", 2008, language="de-DE")
    assert found[0].media_type is MediaType.SHOW
    assert found[0].year == 2008
    assert server.seen[0].query["first_air_date_year"] == "2008"


async def test_invalid_language_is_refused_before_any_request() -> None:
    server = FakeServer()
    with pytest.raises(ValueError, match="language"):
        await provider(server).search(MediaType.MOVIE, "x", None, language="de&api_key=1")
    assert server.seen == []


async def test_movie_details() -> None:
    server = FakeServer()
    answers = {"de-DE": data.TMDB_MOVIE, "en-US": data.TMDB_MOVIE_EN}

    def handler(request: httpx.Request) -> httpx.Response:
        return json_response(answers[request.url.params["language"]])

    server.route(API, "/3/movie/27205", handler)
    details = await provider(server).details(MediaType.MOVIE, "27205", language="de-DE")
    first = server.seen[0].query
    assert first["append_to_response"] == "credits,release_dates,external_ids,images,keywords"
    assert first["include_image_language"] == "de,en,null"
    assert details.title == "Inception"
    assert details.overview is not None
    assert details.overview.startswith("Cobb, a skilled thief")  # English fallback
    assert details.tagline == "Your mind is the scene of the crime."
    assert details.year == 2010
    assert details.release_date == date(2010, 7, 15)
    assert details.runtime_minutes == 148
    assert details.genres == ("Action", "Science Fiction")
    assert details.genre_keys == ("action", "science_fiction")
    assert details.keywords == ("dream", "heist")
    assert details.studios == ("Legendary Pictures", "Syncopy")
    assert details.countries == ("US", "GB")
    assert details.certifications == {"DE": "12", "US": "PG-13"}
    assert details.age_rating("DE") == 12
    assert details.external_ids == {"tmdb": "27205", "imdb": "tt1375666"}
    assert [r.source for r in details.ratings] == ["tmdb"]
    assert [(p.name, p.job) for p in details.people] == [
        ("Leonardo DiCaprio", "Actor"),
        ("Elliot Page", "Actor"),
        ("Christopher Nolan", "Director"),
        ("Christopher Nolan", "Screenplay"),
    ]
    assert (
        details.people[0].image_url
        == "https://image.tmdb.org/t/p/w185/wo2hJpn04vbtmh0B9utCFdsQhxM.jpg"
    )
    assert [(i.kind, i.url.rsplit("/", 1)[-1]) for i in details.images] == [
        (ImageKind.POSTER, "de.jpg"),
        (ImageKind.POSTER, "en.jpg"),
        (ImageKind.BACKDROP, "bd.jpg"),
        (ImageKind.LOGO, "logo.png"),
    ]
    poster = details.best_image(ImageKind.POSTER, "de")
    assert poster is not None
    assert poster.url.endswith("/de.jpg")


async def test_show_details_and_season() -> None:
    server = FakeServer()
    server.json(API, "/3/tv/1396", data.TMDB_SHOW)
    server.json(API, "/3/tv/1396/season/1", data.TMDB_SEASON)
    tmdb = provider(server)
    show = await tmdb.details(MediaType.SHOW, "1396", language="de-DE")
    assert show.media_type is MediaType.SHOW
    assert show.end_date == date(2013, 9, 29)
    assert show.runtime_minutes == 45
    assert show.studios == ("AMC",)
    assert show.countries == ("US",)
    assert show.genres == ("Drama", "Krimi", "x")
    # Id 18 is drama, "Krimi" has no id and is read by name, 10765 is two genres.
    assert show.genre_keys == ("drama", "crime", "science_fiction", "fantasy")
    assert show.keywords == ("drug dealer", "meth")
    assert server.seen[0].query["append_to_response"].endswith(",keywords")
    assert show.age_rating("DE") == 16
    assert show.external_ids == {"tmdb": "1396", "imdb": "tt0903747", "tvdb": "81189"}
    assert [(s.season_number, s.episode_count) for s in show.seasons] == [(0, 9), (1, 7)]
    assert ("Vince Gilligan", "Creator") in [(p.name, p.job) for p in show.people]
    season = await tmdb.season("1396", 1, language="de-DE")
    assert [(e.episode_number, e.title) for e in season.episodes] == [
        (1, "Der Einstieg"),
        (2, "Die Katze ist im Sack"),
    ]
    episode = season.episode(1)
    assert episode is not None
    assert episode.runtime_minutes == 58
    assert episode.images[0].kind is ImageKind.THUMB
    assert season.episode_on(date(2008, 1, 27)) is not None
    assert season.episode(9) is None


async def test_ids_are_checked_before_they_reach_a_path() -> None:
    server = FakeServer()
    tmdb = provider(server)
    for bad in ("603/../../account", "0603", "abc", ""):
        with pytest.raises(ProviderNotFoundError):
            await tmdb.details(MediaType.MOVIE, bad, language="de-DE")
    with pytest.raises(ProviderNotFoundError):
        await tmdb.season("1396", -1, language="de-DE")
    assert server.seen == []


async def test_missing_entry() -> None:
    server = FakeServer()
    with pytest.raises(ProviderNotFoundError):
        await provider(server).details(MediaType.MOVIE, "999999", language="de-DE")
    server.json(API, "/3/movie/5", {"success": False})
    with pytest.raises(ProviderNotFoundError):
        await provider(server).details(MediaType.MOVIE, "5", language="de-DE")


async def test_find_by_imdb_id() -> None:
    server = FakeServer()
    server.json(API, "/3/find/tt0133093", data.TMDB_FIND)
    found = await provider(server).find(MediaType.MOVIE, "imdb", "tt0133093")
    assert [c.provider_id for c in found] == ["603"]
    assert server.seen[0].query["external_source"] == "imdb_id"
    assert await provider(server).find(MediaType.SHOW, "imdb", "tt0133093") == []
    assert await provider(server).find(MediaType.MOVIE, "imdb", "../x") == []
    assert await provider(server).find(MediaType.MOVIE, "musicbrainz", "x") == []
    assert await provider(server).find(MediaType.MOVIE, "tvdb", "123") == []  # 404 → empty


def test_image_url() -> None:
    assert image_url("/a.jpg") == "https://image.tmdb.org/t/p/original/a.jpg"
    for bad in ("a.jpg", "/../a.jpg", "/a.svg", "//evil/a.jpg", None, 5):
        assert image_url(bad) is None
