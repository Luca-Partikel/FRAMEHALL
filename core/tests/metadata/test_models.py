from __future__ import annotations

import pytest
from pydantic import ValidationError

from framehall.metadata import Details, Image, ImageKind, MediaType


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "http://image.tmdb.org/t/p/original/a.jpg",
        "https://user:pw@image.tmdb.org/a.jpg",
        "https://image.tmdb.org/a b.jpg",
        "https://image.tmdb.org/‮a.jpg",
        "data:image/png;base64,AAAA",
        "https:///a.jpg",
        "https://image.tmdb.org/" + "a" * 3000,
    ],
)
def test_image_urls_are_checked(url: str) -> None:
    with pytest.raises(ValidationError):
        Image(kind=ImageKind.POSTER, url=url)


def details(**values: object) -> Details:
    base: dict[str, object] = {
        "provider": "tmdb",
        "provider_id": "1",
        "media_type": MediaType.MOVIE,
        "title": "T",
    }
    return Details.model_validate(base | values)


def test_age_rating_prefers_country_then_fallback_then_highest() -> None:
    assert details(certifications={"DE": "12", "US": "R"}).age_rating("de") == 12
    assert details(certifications={"US": "PG-13", "FR": "16"}).age_rating("DE") == 13
    assert details(certifications={"FR": "16", "NL": "12"}).age_rating("DE") == 16
    assert details(certifications={"DE": "", "GB": "15"}).age_rating("DE") == 15
    assert details().age_rating("DE") is None


def test_best_image() -> None:
    images = [
        Image(kind=ImageKind.POSTER, url="https://i.example/en.jpg", language="en", score=9.0),
        Image(kind=ImageKind.POSTER, url="https://i.example/de.jpg", language="de", score=5.0),
        Image(kind=ImageKind.POSTER, url="https://i.example/none.jpg", score=7.0),
        Image(kind=ImageKind.BACKDROP, url="https://i.example/bd-de.jpg", language="de", score=9.0),
        Image(kind=ImageKind.BACKDROP, url="https://i.example/bd.jpg", score=1.0),
    ]
    item = details(images=images)
    poster = item.best_image(ImageKind.POSTER, "de")
    backdrop = item.best_image(ImageKind.BACKDROP, "de")
    assert poster is not None
    assert poster.url.endswith("/de.jpg")
    assert backdrop is not None
    assert backdrop.url.endswith("/bd.jpg")
    no_language = item.best_image(ImageKind.POSTER)
    assert no_language is not None
    assert no_language.url.endswith("/none.jpg")
    assert item.best_image(ImageKind.LOGO) is None


def test_models_are_frozen_and_strict() -> None:
    item = details()
    with pytest.raises(ValidationError):
        item.title = "x"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        details(unknown_field=1)
