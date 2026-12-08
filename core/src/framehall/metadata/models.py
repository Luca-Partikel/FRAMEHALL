"""What metadata providers return, in one shape for every provider.

Providers (TMDB, TVmaze, the IMDb ratings import) translate their own
responses into these models, so matching, storage and the API never depend
on a provider's format. All text comes from remote services and is
untrusted: it is plain text (never HTML), trimmed and length-limited, and
every URL is an ``https`` link checked by :func:`check_image_url`. Clients
still escape everything they show.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Final
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from framehall.metadata.genres import GENRE_KEYS
from framehall.metadata.ratings import age_from_certification

MAX_URL_LENGTH: Final = 2048
MAX_TITLE_LENGTH: Final = 500
MAX_OVERVIEW_LENGTH: Final = 20_000
MAX_KEYWORDS: Final = 30
MAX_KEYWORD_LENGTH: Final = 100


def check_image_url(value: str) -> str:
    """Accept only plain ``https`` links without credentials or odd characters."""
    if len(value) > MAX_URL_LENGTH or any(
        char.isspace() or not char.isprintable() for char in value
    ):
        msg = "invalid image URL"
        raise ValueError(msg)
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
        msg = "image URLs must be https links without credentials"
        raise ValueError(msg)
    return value


type HttpsUrl = Annotated[str, AfterValidator(check_image_url)]


class MediaType(StrEnum):
    MOVIE = "movie"
    SHOW = "show"


class ImageKind(StrEnum):
    POSTER = "poster"
    BACKDROP = "backdrop"
    LOGO = "logo"
    THUMB = "thumb"  # episode stills
    PROFILE = "profile"  # people


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Image(_Model):
    kind: ImageKind
    url: HttpsUrl
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    language: str | None = Field(default=None, description="ISO 639-1, None = no text")
    score: float | None = Field(default=None, description="Provider vote, higher is better")


class Person(_Model):
    name: str = Field(max_length=MAX_TITLE_LENGTH)
    character: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    job: str | None = Field(default=None, max_length=100, description="Director, Writer, ...")
    order: int | None = Field(default=None, ge=0)
    image_url: HttpsUrl | None = None
    provider_id: str | None = Field(default=None, max_length=40)


class Rating(_Model):
    source: str = Field(description="tmdb, tvmaze, imdb")
    value: float = Field(ge=0, le=10)
    votes: int | None = Field(default=None, ge=0)


class Attribution(_Model):
    """The credit a provider's terms require next to its data."""

    provider: str
    text: str
    url: HttpsUrl
    license: str | None = None


class Candidate(_Model):
    """One search result, enough to pick or confirm a match."""

    provider: str
    provider_id: str = Field(max_length=40)
    media_type: MediaType
    title: str = Field(max_length=MAX_TITLE_LENGTH)
    original_title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    year: int | None = None
    overview: str | None = Field(default=None, max_length=MAX_OVERVIEW_LENGTH)
    popularity: float | None = None
    poster_url: HttpsUrl | None = None
    external_ids: dict[str, str] = Field(default_factory=dict)


class EpisodeInfo(_Model):
    season_number: int = Field(ge=0)
    episode_number: int = Field(ge=0)
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    overview: str | None = Field(default=None, max_length=MAX_OVERVIEW_LENGTH)
    air_date: date | None = None
    runtime_minutes: int | None = Field(default=None, ge=0)
    images: tuple[Image, ...] = ()
    ratings: tuple[Rating, ...] = ()
    provider_id: str | None = Field(default=None, max_length=40)
    external_ids: dict[str, str] = Field(default_factory=dict)


class SeasonInfo(_Model):
    season_number: int = Field(ge=0)
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    overview: str | None = Field(default=None, max_length=MAX_OVERVIEW_LENGTH)
    air_date: date | None = None
    episode_count: int | None = Field(default=None, ge=0)
    images: tuple[Image, ...] = ()
    episodes: tuple[EpisodeInfo, ...] = Field(
        default=(), description="Filled by season(); empty in a show's season list"
    )

    def episode(self, number: int) -> EpisodeInfo | None:
        return next((e for e in self.episodes if e.episode_number == number), None)

    def episode_on(self, aired: date) -> EpisodeInfo | None:
        """The only episode aired on ``aired``, for daily shows."""
        found = [e for e in self.episodes if e.air_date == aired]
        return found[0] if len(found) == 1 else None


class Details(_Model):
    """Everything a provider knows about a movie or a show."""

    provider: str
    provider_id: str = Field(max_length=40)
    media_type: MediaType
    title: str = Field(max_length=MAX_TITLE_LENGTH)
    original_title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    original_language: str | None = None
    overview: str | None = Field(default=None, max_length=MAX_OVERVIEW_LENGTH)
    tagline: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    year: int | None = None
    release_date: date | None = Field(default=None, description="Movie release / first air date")
    end_date: date | None = Field(default=None, description="Shows: last air date when ended")
    status: str | None = Field(default=None, max_length=40)
    runtime_minutes: int | None = Field(default=None, ge=0)
    genres: tuple[str, ...] = Field(default=(), description="Names as the provider gives them")
    genre_keys: tuple[str, ...] = Field(
        default=(), description="Stable keys from framehall.metadata.genres"
    )
    keywords: tuple[str, ...] = Field(default=(), max_length=MAX_KEYWORDS)
    studios: tuple[str, ...] = Field(default=(), description="Studios or networks")
    countries: tuple[str, ...] = Field(default=(), description="ISO 3166-1 alpha-2")
    certifications: dict[str, str] = Field(
        default_factory=dict, description="Country (ISO 3166-1 alpha-2) to certification"
    )
    ratings: tuple[Rating, ...] = ()
    external_ids: dict[str, str] = Field(default_factory=dict)
    people: tuple[Person, ...] = ()
    images: tuple[Image, ...] = ()
    collection: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    collection_id: str | None = Field(default=None, max_length=40)
    seasons: tuple[SeasonInfo, ...] = ()

    @field_validator("genre_keys")
    @classmethod
    def _known_genres(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = set(value) - GENRE_KEYS
        if unknown:
            msg = f"unknown genre keys: {sorted(unknown)}"
            raise ValueError(msg)
        return value

    @field_validator("keywords")
    @classmethod
    def _short_keywords(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not keyword or len(keyword) > MAX_KEYWORD_LENGTH for keyword in value):
            msg = f"keywords must be 1 to {MAX_KEYWORD_LENGTH} characters"
            raise ValueError(msg)
        return value

    def age_rating(self, country: str, *, fallback: tuple[str, ...] = ("US",)) -> int | None:
        """Age for ``country``'s certification, else the first fallback that has one.

        When neither is certified, the highest age of any country is used, so
        a title certified only elsewhere is still restricted.
        """
        for code in (country.upper(), *fallback):
            if code in self.certifications:
                age = age_from_certification(self.certifications[code], code)
                if age is not None:
                    return age
        ages = [
            age
            for code, value in self.certifications.items()
            if (age := age_from_certification(value, code)) is not None
        ]
        return max(ages) if ages else None

    def best_image(self, kind: ImageKind, language: str | None = None) -> Image | None:
        """The image to use, best score first within each preference.

        Posters and logos: the wanted language, then no text, then any.
        Backdrops and thumbnails: no text first, then the wanted language.
        """
        images = [image for image in self.images if image.kind is kind]
        if not images:
            return None
        textless_first = kind in (ImageKind.BACKDROP, ImageKind.THUMB)

        def rank(image: Image) -> tuple[int, float]:
            wanted = language is not None and image.language == language
            if image.language is None:
                preference = 0 if textless_first else 1
            elif wanted:
                preference = 1 if textless_first else 0
            else:
                preference = 2
            return preference, -(image.score or 0.0)

        return min(images, key=rank)
