from __future__ import annotations

import pytest

from framehall.metadata import GENRE_KEYS, TMDB_GENRES, genre_keys, genre_keys_of, genre_name


@pytest.mark.parametrize(
    ("name", "keys"),
    [
        ("Crime", ("crime",)),
        ("Krimi", ("crime",)),
        ("Kriminalfilm", ("crime",)),
        ("Policier", ("crime",)),
        ("Science Fiction", ("science_fiction",)),
        ("Science-Fiction", ("science_fiction",)),
        ("Sci-Fi", ("science_fiction",)),
        ("sci fi", ("science_fiction",)),
        ("Komödie", ("comedy",)),
        ("KOMODIE", ("comedy",)),
        ("Comédie", ("comedy",)),
        ("Liebesfilm", ("romance",)),
        ("Dokumentarfilm", ("documentary",)),
        ("Doku", ("documentary",)),
        ("Action & Adventure", ("action", "adventure")),
        ("Sci-Fi & Fantasy", ("science_fiction", "fantasy")),
        ("War & Politics", ("war", "politics")),
        ("Kriegsfilm", ("war",)),
        ("TV-Film", ("tv_movie",)),
        ("Anime", ("anime", "animation")),
        ("Children", ("kids",)),
        ("Legal", ("drama",)),
        ("tv_movie", ("tv_movie",)),
        ("science fiction", ("science_fiction",)),
        ("Heimatfilm", ()),
        ("", ()),
        ("x" * 5000, ()),
    ],
)
def test_genre_keys(name: str, keys: tuple[str, ...]) -> None:
    assert genre_keys(name) == keys


def test_keys_of_several_names_keep_order_without_repeats() -> None:
    assert genre_keys_of(["Krimi", "Crime", "Drama", "Unbekannt", "Action & Adventure"]) == (
        "crime",
        "drama",
        "action",
        "adventure",
    )


@pytest.mark.parametrize(
    ("key", "language", "name"),
    [
        ("crime", "de", "Krimi"),
        ("crime", "de-DE", "Krimi"),
        ("crime", "en", "Crime"),
        ("crime", "fr", "Policier"),
        ("crime", "ja", "Crime"),
        ("science_fiction", "de", "Science Fiction"),
    ],
)
def test_genre_name(key: str, language: str, name: str) -> None:
    assert genre_name(key, language) == name


def test_unknown_key_has_no_name() -> None:
    with pytest.raises(ValueError, match="unknown genre key"):
        genre_name("heimatfilm")


def test_tables_are_consistent() -> None:
    assert all(set(keys) <= GENRE_KEYS for keys in TMDB_GENRES.values())
    for key in GENRE_KEYS:
        for language in ("en", "de", "fr"):
            assert key in genre_keys(genre_name(key, language))
