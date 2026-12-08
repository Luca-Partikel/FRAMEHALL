from __future__ import annotations

import time

import pytest

from framehall.metadata import (
    Candidate,
    MatchQuery,
    MatchState,
    MediaType,
    choose,
    normalize_title,
    title_similarity,
)


def movie(
    provider_id: str,
    title: str,
    year: int | None,
    *,
    original: str | None = None,
    popularity: float | None = None,
    ids: dict[str, str] | None = None,
) -> Candidate:
    return Candidate(
        provider="tmdb",
        provider_id=provider_id,
        media_type=MediaType.MOVIE,
        title=title,
        original_title=original,
        year=year,
        popularity=popularity,
        external_ids=ids or {},
    )


def query(title: str, year: int | None = None, **ids: str) -> MatchQuery:
    return MatchQuery(MediaType.MOVIE, title, year, external_ids=ids)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("The Lord of the Rings: The Two Towers", "lord of the rings the two towers"),
        ("Lord of the Rings - The Two Towers", "lord of the rings the two towers"),
        ("Amélie", "amelie"),
        ("Fast & Furious", "fast and furious"),
        ("Rocky II", "rocky 2"),
        ("Ocean's Eleven", "oceans eleven"),
        ("Ocean\u2019s Eleven", "oceans eleven"),
        ("The Office (US)", "office"),
        ("Dune (2021)", "dune"),
        ("Doctor Who (2005) (UK)", "doctor who"),
        ("Shameless  (us)\n", "shameless"),
        ("Dune (US) (2021)", "dune us"),
        ("Dune (1799)", "dune 1799"),
        ("Die Hard", "hard"),
        ("The", "the"),
        ("Léon: The Professional", "leon the professional"),
        ("", ""),
    ],
)
def test_normalize_title(title: str, expected: str) -> None:
    assert normalize_title(title) == expected


@pytest.mark.parametrize(
    "title",
    [
        "a" + " " * 100_000 + "x",
        "a" + " " * 100_000 + "(US)x",
        "a" + "\t" * 100_000 + "(1999)x",
    ],
)
def test_long_white_space_is_fast(title: str) -> None:
    started = time.perf_counter()
    normalize_title(title)
    assert time.perf_counter() - started < 1.0  # searching for the suffix took 17 s


def test_title_similarity() -> None:
    assert title_similarity("Spider-Man", "Spiderman") == 0.98
    assert title_similarity("Inception", "inception") == 1.0
    assert title_similarity("Inception", "") == 0.0
    assert 0.5 < title_similarity("Star Wars", "Star Wars: A New Hope") < 0.9


def test_exact_title_and_year_matches() -> None:
    result = choose(
        query("Inception", 2010),
        [movie("27205", "Inception", 2010), movie("1", "Inception: The Cobol Job", 2010)],
    )
    assert result.state is MatchState.MATCHED
    assert result.best is not None
    assert result.best.candidate.provider_id == "27205"


def test_original_title_counts() -> None:
    result = choose(
        query("Die Hard", 1988), [movie("562", "Stirb langsam", 1988, original="Die Hard")]
    )
    assert result.state is MatchState.MATCHED


def test_remakes_in_other_years_are_told_apart() -> None:
    result = choose(
        query("Dune", 2021), [movie("841", "Dune", 1984), movie("438631", "Dune", 2021)]
    )
    assert result.state is MatchState.MATCHED
    assert result.best is not None
    assert result.best.candidate.provider_id == "438631"


def test_same_title_same_year_needs_confirmation() -> None:
    result = choose(query("Twins", 2005), [movie("1", "Twins", 2005), movie("2", "Twins", 2005)])
    assert result.state is MatchState.NEEDS_CONFIRMATION
    assert len(result.ranked) == 2


def test_without_year_two_equal_titles_need_confirmation() -> None:
    result = choose(query("Dune"), [movie("841", "Dune", 1984), movie("438631", "Dune", 2021)])
    assert result.state is MatchState.NEEDS_CONFIRMATION


def test_popularity_breaks_ties_in_the_ranking() -> None:
    result = choose(
        query("Dune"),
        [
            movie("841", "Dune", 1984, popularity=20.0),
            movie("438631", "Dune", 2021, popularity=90.0),
        ],
    )
    assert [item.candidate.provider_id for item in result.ranked] == ["438631", "841"]


def test_year_off_by_one_still_matches() -> None:
    result = choose(query("Parasite", 2020), [movie("496243", "Parasite", 2019)])
    assert result.state is MatchState.MATCHED


def test_wrong_year_needs_confirmation() -> None:
    result = choose(query("Solaris", 2002), [movie("593", "Solaris", 1972)])
    assert result.state is MatchState.NEEDS_CONFIRMATION


def test_different_title_is_unmatched() -> None:
    result = choose(query("Inception", 2010), [movie("1", "Paddington", 2014)])
    assert result.state is MatchState.UNMATCHED
    assert result.best is None


def test_no_candidates() -> None:
    result = choose(query("Inception", 2010), [])
    assert result.state is MatchState.UNMATCHED
    assert result.ranked == ()


def test_external_id_wins_over_titles() -> None:
    result = choose(
        query("Some File Name", 1999, imdb="tt0133093"),
        [
            movie("1", "Some File Name", 1999),
            movie("603", "The Matrix", 1999, ids={"imdb": "tt0133093"}),
        ],
    )
    assert result.state is MatchState.MATCHED
    assert result.best is not None
    assert result.best.by_external_id
    assert result.best.candidate.provider_id == "603"


def test_own_provider_id_in_query() -> None:
    result = choose(query("x", None, tmdb="603"), [movie("603", "The Matrix", 1999)])
    assert result.state is MatchState.MATCHED


def test_other_media_type_scores_zero() -> None:
    show = Candidate(
        provider="tmdb", provider_id="1", media_type=MediaType.SHOW, title="Dune", year=2021
    )
    result = choose(query("Dune", 2021), [show])
    assert result.state is MatchState.UNMATCHED


def test_ranking_is_capped() -> None:
    candidates = [movie(str(index), f"Alien {index}", 1979) for index in range(1, 30)]
    assert len(choose(query("Alien", 1979), candidates).ranked) == 10
