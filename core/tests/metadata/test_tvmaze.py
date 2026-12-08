from __future__ import annotations

from datetime import date

import httpx
import pytest

from framehall.metadata import ImageKind, MediaType
from framehall.metadata.providers import ProviderNotFoundError, TvmazeProvider
from framehall.metadata.providers.tvmaze import HOSTS
from tests.metadata import provider_data as data
from tests.metadata.fakes import FakeServer, http

API = "api.tvmaze.com"


def provider(server: FakeServer) -> TvmazeProvider:
    return TvmazeProvider(http("tvmaze", HOSTS, server))


async def test_search() -> None:
    server = FakeServer()
    server.json(API, "/search/shows", data.TVMAZE_SEARCH)
    found = await provider(server).search(MediaType.SHOW, "Breaking Bad", 2008, language="de")
    assert [(c.provider_id, c.title, c.year) for c in found] == [
        ("169", "Breaking Bad", 2008),
        ("7", "Breaking Bad: The Other", 2020),
    ]
    assert found[0].external_ids == {"tvdb": "81189", "imdb": "tt0903747", "tvmaze": "169"}
    assert (
        found[0].overview == "Breaking Bad follows protagonist Walter White & his partner.\nSecond."
    )
    assert server.seen[0].query == {"q": "Breaking Bad"}
    assert await provider(server).search(MediaType.MOVIE, "x", None, language="de") == []


async def test_details() -> None:
    server = FakeServer()
    server.json(API, "/shows/169", data.TVMAZE_SHOW)
    server.json(API, "/shows/169/seasons", data.TVMAZE_SEASONS)
    server.json(API, "/shows/169/images", data.TVMAZE_IMAGES)
    show = await provider(server).details(MediaType.SHOW, "169", language="de")
    assert server.seen[0].query == {"embed": "cast"}
    assert show.title == "Breaking Bad"
    assert show.genres == ("Drama", "Crime", "Thriller")
    assert show.genre_keys == ("drama", "crime", "thriller")
    assert show.studios == ("AMC",)
    assert show.countries == ("US",)
    assert show.end_date == date(2013, 9, 29)
    assert show.ratings[0].value == 9.2
    assert [(p.name, p.character) for p in show.people] == [("Bryan Cranston", "Walter White")]
    assert [(i.kind, i.score) for i in show.images] == [
        (ImageKind.POSTER, 1.0),
        (ImageKind.BACKDROP, 0.0),
    ]
    # A season image on another host is dropped.
    assert [(s.season_number, s.images) for s in show.seasons] == [(1, ()), (2, ())]
    with pytest.raises(ProviderNotFoundError):
        await provider(server).details(MediaType.MOVIE, "169", language="de")


async def test_seasons_come_from_one_cached_episode_list() -> None:
    server = FakeServer()
    server.json(API, "/shows/169/episodes", data.TVMAZE_EPISODES)
    tvmaze = provider(server)
    first = await tvmaze.season("169", 1, language="de")
    second = await tvmaze.season("169", 2, language="de")
    assert [(e.episode_number, e.title) for e in first.episodes] == [
        (1, "Pilot"),
        (2, "Cat's in the Bag..."),
    ]
    assert first.episodes[0].overview == "Walter's life changes."
    assert first.air_date == date(2008, 1, 20)
    assert second.episodes[0].air_date is None
    assert server.paths() == ["/shows/169/episodes"]
    assert server.seen[0].query == {"specials": "1"}
    with pytest.raises(ProviderNotFoundError):
        await tvmaze.season("169", 9, language="de")
    with pytest.raises(ProviderNotFoundError):
        await tvmaze.season("16/9", 1, language="de")


async def test_lookup_follows_the_redirect() -> None:
    server = FakeServer()
    server.route(
        API,
        "/lookup/shows",
        lambda _r: httpx.Response(301, headers={"location": "https://api.tvmaze.com/shows/169"}),
    )
    server.json(API, "/shows/169", data.TVMAZE_SHOW)
    found = await provider(server).find(MediaType.SHOW, "tvdb", "81189")
    assert [c.provider_id for c in found] == ["169"]
    assert server.seen[0].query == {"thetvdb": "81189"}


async def test_lookup_misses() -> None:
    server = FakeServer()
    tvmaze = provider(server)
    assert await tvmaze.find(MediaType.SHOW, "imdb", "tt0903747") == []
    assert await tvmaze.find(MediaType.SHOW, "tmdb", "1396") == []
    assert await tvmaze.find(MediaType.MOVIE, "imdb", "tt0903747") == []
    assert await tvmaze.find(MediaType.SHOW, "imdb", "bad") == []
