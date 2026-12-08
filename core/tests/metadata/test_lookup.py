from __future__ import annotations

from typing import ClassVar

import pytest

from framehall.metadata import (
    Attribution,
    Candidate,
    Details,
    MediaType,
    SeasonInfo,
)
from framehall.metadata.ids import ExternalIdKey
from framehall.metadata.providers import (
    MetadataProvider,
    ProviderNotConfiguredError,
    ProviderUnavailableError,
    best_lookup_candidate,
    lookup_title,
)


def candidate(
    provider_id: str,
    title: str,
    year: int | None,
    popularity: float = 1.0,
    kind: MediaType = MediaType.MOVIE,
    original_title: str | None = None,
) -> Candidate:
    return Candidate(
        provider="stub",
        provider_id=provider_id,
        media_type=kind,
        title=title,
        original_title=original_title,
        year=year,
        popularity=popularity,
    )


class LookupProvider(MetadataProvider):
    name: ClassVar[str] = "stub"
    display_name: ClassVar[str] = "Stub"
    attribution: ClassVar[Attribution] = Attribution(
        provider="stub", text="Stub", url="https://stub.example"
    )
    media_types: ClassVar[frozenset[MediaType]] = frozenset({MediaType.MOVIE, MediaType.SHOW})

    def __init__(
        self, results: dict[MediaType, list[Candidate]], error: Exception | None = None
    ) -> None:
        self.results = results
        self.error = error
        self.calls: list[str] = []

    async def search(
        self, media_type: MediaType, title: str, year: int | None, *, language: str
    ) -> list[Candidate]:
        self.calls.append(f"search:{media_type}:{title}:{year}:{language}")
        if self.error is not None:
            raise self.error
        return self.results.get(media_type, [])

    async def details(self, media_type: MediaType, provider_id: str, *, language: str) -> Details:
        self.calls.append(f"details:{media_type}:{provider_id}:{language}")
        return Details(provider="stub", provider_id=provider_id, media_type=media_type, title="T")

    async def season(self, show_id: str, season_number: int, *, language: str) -> SeasonInfo:
        raise NotImplementedError

    async def find(self, media_type: MediaType, key: ExternalIdKey, value: str) -> list[Candidate]:
        raise NotImplementedError


DUNE = [
    candidate("438631", "Dune", 2021, popularity=90),
    candidate("841", "Dune", 1984, popularity=30),
    candidate("693134", "Dune: Part Two", 2024, popularity=120),
]


@pytest.mark.parametrize(
    ("query", "candidates", "expected"),
    [
        ("Dune", DUNE, "438631"),
        ("dune 1984", DUNE, "841"),
        ("Dune (2021)", DUNE, "438631"),
        ("Dune Part Two", DUNE, "693134"),
        (
            "Blade Runner 2049",
            [
                candidate("78", "Blade Runner", 1982, popularity=80),
                candidate("335984", "Blade Runner 2049", 2017, popularity=60),
            ],
            "335984",
        ),
        ("Der Pate", [candidate("238", "The Godfather", 1972, original_title="Der Pate")], "238"),
        ("Incepshun", [candidate("27205", "Inception", 2010)], None),
        ("Inception", [], None),
    ],
)
def test_best_lookup_candidate(
    query: str, candidates: list[Candidate], expected: str | None
) -> None:
    best = best_lookup_candidate(query, candidates)
    assert (best.provider_id if best else None) == expected


async def test_lookup_searches_movies_and_shows_and_returns_details() -> None:
    provider = LookupProvider(
        {
            MediaType.MOVIE: [candidate("1", "Dark", 2005, popularity=2)],
            MediaType.SHOW: [candidate("70523", "Dark", 2017, popularity=50, kind=MediaType.SHOW)],
        }
    )
    details = await lookup_title("  Dark ", [provider], language="de-DE")
    assert details is not None
    assert details.provider_id == "70523"
    assert provider.calls == [
        "search:movie:Dark:None:de-DE",
        "search:show:Dark:None:de-DE",
        "details:show:70523:de-DE",
    ]


async def test_a_trailing_year_is_searched_both_ways() -> None:
    provider = LookupProvider({MediaType.MOVIE: DUNE})
    details = await lookup_title("Dune 1984", [provider], language="en-US")
    assert details is not None
    assert details.provider_id == "841"
    assert "search:movie:Dune 1984:None:en-US" in provider.calls
    assert "search:movie:Dune:1984:en-US" in provider.calls


async def test_unconfigured_providers_are_skipped() -> None:
    missing = LookupProvider({}, error=ProviderNotConfiguredError("stub", "no key"))
    working = LookupProvider({MediaType.MOVIE: DUNE})
    details = await lookup_title("Dune", [missing, working], language="en-US")
    assert details is not None
    assert details.provider_id == "438631"
    assert await lookup_title("Dune", [missing], language="en-US") is None


async def test_no_close_match_and_short_queries() -> None:
    provider = LookupProvider({MediaType.MOVIE: DUNE})
    assert await lookup_title("Completely Different", [provider], language="en-US") is None
    assert [call for call in provider.calls if call.startswith("details")] == []
    provider.calls.clear()
    assert await lookup_title(" a. ", [provider], language="en-US") is None
    assert await lookup_title("", [provider], language="en-US") is None
    assert provider.calls == []
    assert await lookup_title("Dune", [], language="en-US") is None


async def test_provider_failures_propagate() -> None:
    broken = LookupProvider({}, error=ProviderUnavailableError("stub", "down"))
    with pytest.raises(ProviderUnavailableError):
        await lookup_title("Dune", [broken], language="en-US")
