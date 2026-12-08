from __future__ import annotations

import pytest

from framehall.metadata import age_from_certification, read_nfo


@pytest.mark.parametrize(
    ("certification", "country", "expected"),
    [
        ("FSK 12", None, 12),
        ("FSK12", None, 12),
        ("fsk 16", None, 16),
        ("ab 12 Jahren", None, 12),
        ("16+", None, 16),
        ("DE:12", None, 12),
        ("DE:FSK 18", None, 18),
        ("Germany:FSK 6", None, 6),
        ("12", "DE", 12),
        ("0", "DE", 0),
        ("Rated PG-13", None, 13),
        ("PG-13", None, 13),
        ("US:R", None, 17),
        ("NC-17", "US", 18),
        ("TV-MA", None, 17),
        ("TV-Y7", None, 7),
        ("PG", None, 10),
        ("PG", "GB", 8),
        ("UK:12A", None, 12),
        ("15", "GB", 15),
        ("U", "FR", 0),
        ("FR:10", None, 10),
        ("AL", "NL", 0),
        ("9", "NL", 9),
        ("12", "US", None),
        ("NR", None, None),
        ("Not Rated", None, None),
        ("Unrated", "US", None),
        ("", None, None),
        (None, None, None),
        ("99", None, None),
        ("X" * 50, None, None),
        ("Mars:12", None, None),
        ("1\u00b2", "DE", None),
        ("DE:1\u00b2", None, None),
        ("\u0663", None, None),
        ("\uff11\uff12", None, None),
    ],
)
def test_age_from_certification(
    certification: str | None, country: str | None, expected: int | None
) -> None:
    assert age_from_certification(certification, country) == expected


def test_nfo_with_non_ascii_digits_in_the_rating() -> None:
    parsed = read_nfo("<movie><mpaa>DE:1\u00b2</mpaa></movie>".encode())
    assert parsed is not None
    assert parsed.age_rating is None
