from __future__ import annotations

import pytest

from framehall.metadata import split_title_year, year_range


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("1999", (1999, 1999)),
        (" 2024 ", (2024, 2024)),
        ("1990-1995", (1990, 1995)),
        ("1990 \u2013 1995", (1990, 1995)),
        ("1990 bis 1995", (1990, 1995)),
        ("1990s", (1990, 1999)),
        ("1990's", (1990, 1999)),
        ("1990er", (1990, 1999)),
        ("1990er Jahre", (1990, 1999)),
        ("90s", (1990, 1999)),
        ("'90s", (1990, 1999)),
        ("90er", (1990, 1999)),
        ("90er jahre", (1990, 1999)),
        ("années 80", (1980, 1989)),
        ("00s", (2000, 2009)),
        ("10er", (2010, 2019)),
        ("20s", (2020, 2029)),
        ("1960S", (1960, 1969)),
    ],
)
def test_year_queries(query: str, expected: tuple[int, int]) -> None:
    assert year_range(query) == expected


@pytest.mark.parametrize(
    "query",
    ["", "90", "1995s", "95er", "1800", "3000", "1999-1990", "Inception", "1999 Matrix", "12345"],
)
def test_not_year_queries(query: str) -> None:
    assert year_range(query) is None


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Inception 2010", ("Inception", 2010)),
        ("Dune (1984)", ("Dune", 1984)),
        ("Dune [2021]", ("Dune", 2021)),
        ("Dune - (1984)", ("Dune", 1984)),
        ("Dune.1984", ("Dune", 1984)),
        ("Dune\t(1984)", ("Dune", 1984)),
        ("Dune 2021)", ("Dune", 2021)),
        ("(2010)", ("(2010)", None)),
        (". 2010", (". 2010", None)),
        ("Blade  Runner 2049", ("Blade Runner", 2049)),
        ("2012", ("2012", None)),
        ("Inception", ("Inception", None)),
        ("Inception 3000", ("Inception 3000", None)),
        ("", ("", None)),
    ],
)
def test_split_title_year(query: str, expected: tuple[str, int | None]) -> None:
    assert split_title_year(query) == expected
