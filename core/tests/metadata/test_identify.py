from __future__ import annotations

from pathlib import PurePosixPath
from typing import ClassVar

import pytest

from framehall.metadata import (
    Attribution,
    Candidate,
    Details,
    MatchState,
    MediaType,
    NfoData,
    SeasonInfo,
    parse_media_path,
)
from framehall.metadata.ids import ExternalIdKey
from framehall.metadata.providers import (
    MetadataProvider,
    ProviderNotConfiguredError,
    ProviderUnavailableError,
    identify,
    match_query,
)


class StubProvider(MetadataProvider):
    name: ClassVar[str] = "stub"
    display_name: ClassVar[str] = "Stub"
    attribution: ClassVar[Attribution] = Attribution(
        provider="stub", text="Stub", url="https://stub.example"
    )
    media_types: ClassVar[frozenset[MediaType]] = frozenset({MediaType.MOVIE, MediaType.SHOW})

    def __init__(
        self,
        name: str = "stub",
        *,
        results: list[Candidate] | None = None,
        found: list[Candidate] | None = None,
        error: Exception | None = None,
        media_types: frozenset[MediaType] | None = None,
    ) -> None:
        self.name = name  # type: ignore[misc]
        self.results = results or []
        self.found = found or []
        self.error = error
        if media_types is not None:
            self.media_types = media_types  # type: ignore[misc]
        self.calls: list[str] = []

    async def search(
        self, media_type: MediaType, title: str, year: int | None, *, language: str
    ) -> list[Candidate]:
        self.calls.append(f"search:{title}:{year}:{language}")
        if self.error is not None:
            raise self.error
        return self.results

    async def details(self, media_type: MediaType, provider_id: str, *, language: str) -> Details:
        raise NotImplementedError

    async def season(self, show_id: str, season_number: int, *, language: str) -> SeasonInfo:
        raise NotImplementedError

    async def find(self, media_type: MediaType, key: ExternalIdKey, value: str) -> list[Candidate]:
        self.calls.append(f"find:{key}:{value}")
        return self.found


def candidate(
    provider: str, provider_id: str, title: str, year: int | None, kind: MediaType = MediaType.MOVIE
) -> Candidate:
    return Candidate(
        provider=provider, provider_id=provider_id, media_type=kind, title=title, year=year
    )


def parsed(path: str, kind: str = "movies"):  # type: ignore[no-untyped-def]
    result = parse_media_path(PurePosixPath(path), kind)  # type: ignore[arg-type]
    assert result is not None
    return result


def test_match_query_for_movies_and_episodes() -> None:
    movie = match_query(parsed("Matrix (1999) [imdbid-tt0133093]/Matrix (1999).mkv"))
    assert movie is not None
    assert (movie.media_type, movie.title, movie.year) == (MediaType.MOVIE, "Matrix", 1999)
    assert movie.external_ids == {"imdb": "tt0133093"}

    nfo = NfoData(
        kind="movie",
        title="The Matrix",
        original_title="Matrix",
        year=1999,
        external_ids={"tmdb": "603"},
    )
    with_nfo = match_query(parsed("Matrix (1999)/Matrix (1999).mkv"), nfo)
    assert with_nfo is not None
    assert with_nfo.title == "The Matrix"
    assert with_nfo.alternative_titles == ("Matrix",)
    assert with_nfo.external_ids == {"tmdb": "603"}

    episode = match_query(parsed("Breaking Bad (2008)/Season 1/Breaking Bad - S01E01.mkv", "shows"))
    assert episode is not None
    assert (episode.media_type, episode.title, episode.year) == (
        MediaType.SHOW,
        "Breaking Bad",
        2008,
    )

    episode_nfo = NfoData(kind="episode", title="Pilot", external_ids={"tvdb": "349232"})
    ignored = match_query(
        parsed("Breaking Bad/Season 1/Breaking Bad - S01E01.mkv", "shows"), episode_nfo
    )
    assert ignored is not None
    assert ignored.external_ids == {}

    assert match_query(parsed("Artist/Album/01 - Song.mp3", "music")) is None
    assert match_query(parsed("Holiday.mp4", "videos")) is None


async def test_own_id_needs_no_request() -> None:
    stub = StubProvider("tmdb")
    query = match_query(parsed("Matrix (1999) {tmdb-603}.mkv"))
    assert query is not None
    result = await identify(query, [stub], language="de-DE")
    assert (result.state, result.provider, result.provider_id) == (
        MatchState.MATCHED,
        "tmdb",
        "603",
    )
    assert stub.calls == []


async def test_other_ids_are_looked_up() -> None:
    stub = StubProvider("tmdb", found=[candidate("tmdb", "603", "The Matrix", 1999)])
    query = match_query(parsed("Matrix (1999) [imdbid-tt0133093].mkv"))
    assert query is not None
    result = await identify(query, [stub], language="de-DE")
    assert result.provider_id == "603"
    assert stub.calls == ["find:imdb:tt0133093"]


async def test_search_and_choose() -> None:
    stub = StubProvider("tmdb", results=[candidate("tmdb", "27205", "Inception", 2010)])
    query = match_query(parsed("Inception (2010).mkv"))
    assert query is not None
    result = await identify(query, [stub], language="de-DE")
    assert (result.state, result.provider_id) == (MatchState.MATCHED, "27205")
    assert stub.calls == ["search:Inception:2010:de-DE"]


async def test_next_provider_when_the_first_is_not_configured_or_unsure() -> None:
    unconfigured = StubProvider("tmdb", error=ProviderNotConfiguredError("tmdb", "no key"))
    unsure = StubProvider(
        "other",
        results=[
            candidate("other", "1", "Twins", 2005, MediaType.SHOW),
            candidate("other", "2", "Twins", 2005, MediaType.SHOW),
        ],
    )
    sure = StubProvider("tvmaze", results=[candidate("tvmaze", "9", "Twins", 2005, MediaType.SHOW)])
    query = match_query(parsed("Twins (2005)/Season 1/Twins - S01E01.mkv", "shows"))
    assert query is not None
    result = await identify(query, [unconfigured, unsure, sure], language="de")
    assert (result.state, result.provider, result.provider_id) == (
        MatchState.MATCHED,
        "tvmaze",
        "9",
    )
    only_unsure = await identify(query, [unconfigured, unsure], language="de")
    assert only_unsure.state is MatchState.NEEDS_CONFIRMATION
    assert only_unsure.provider == "other"
    assert only_unsure.provider_id is None
    assert len(only_unsure.candidates) == 2


async def test_providers_without_the_media_type_are_skipped() -> None:
    shows_only = StubProvider("tvmaze", media_types=frozenset({MediaType.SHOW}))
    query = match_query(parsed("Inception (2010).mkv"))
    assert query is not None
    result = await identify(query, [shows_only], language="de")
    assert result.state is MatchState.UNMATCHED
    assert shows_only.calls == []


async def test_unavailable_providers_raise_so_the_job_retries() -> None:
    down = StubProvider("tmdb", error=ProviderUnavailableError("tmdb", "down"))
    query = match_query(parsed("Inception (2010).mkv"))
    assert query is not None
    with pytest.raises(ProviderUnavailableError):
        await identify(query, [down], language="de")
