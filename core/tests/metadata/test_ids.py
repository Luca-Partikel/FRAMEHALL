from __future__ import annotations

import pytest

from framehall.metadata import clean_external_ids, normalize_external_id


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("imdb", "tt0133093", "tt0133093"),
        ("imdb", " TT0133093 ", "tt0133093"),
        ("imdb", "tt12345678", "tt12345678"),
        ("imdb", "nm0000206", "nm0000206"),
        ("imdb", "tt123", None),
        ("imdb", "tt0133093/", None),
        ("imdb", "0133093", None),
        ("tmdb", "603", "603"),
        ("tmdb", 603, "603"),
        ("tmdb", "0603", None),
        ("tmdb", "0", None),
        ("tmdb", "-1", None),
        ("tmdb", "603?x=1", None),
        ("tmdb", True, None),
        ("tvdb", "81189", "81189"),
        ("tvdb", "1" * 13, None),
        (
            "musicbrainz",
            "5B11F4CE-A62D-471E-81FC-A69A8278C7DA",
            "5b11f4ce-a62d-471e-81fc-a69a8278c7da",
        ),
        (
            "musicbrainz",
            "5b11f4ce-a62d-471e-81fc-a69a8278c7da",
            "5b11f4ce-a62d-471e-81fc-a69a8278c7da",
        ),
        ("musicbrainz", "5b11f4cea62d471e81fca69a8278c7da", None),
        ("anidb", "123", None),
        ("imdb", None, None),
        ("imdb", "", None),
        ("imdb", "tt\u0661\u0662\u0663\u0664\u0665\u0666\u0667", None),
        ("tmdb", "1\u0663", None),
        ("tvdb", "\uff18\uff11", None),
        ("musicbrainz", "5b11f4ce-a62d-471e-81fc-a69a8278c7d\u0661", None),
    ],
)
def test_normalize_external_id(key: str, value: str | int | None, expected: str | None) -> None:
    assert normalize_external_id(key, value) == expected


def test_clean_external_ids_keeps_known_valid_keys() -> None:
    assert clean_external_ids({"tmdb": "603", "imdb": "bad", "x": "1", "tvdb": None}) == {
        "tmdb": "603"
    }
