"""The Movie Database (TMDB): movies and shows, API version 3.

Terms (https://www.themoviedb.org/api-terms-of-use, FAQ at
https://developer.themoviedb.org/docs/faq): free for non-commercial use with
attribution; every installation uses its administrator's own API key (API
key or API read access token), which FRAMEHALL never ships. Clients show
:attr:`TmdbProvider.attribution` and the TMDB logo in their About/Credits
section (``docs/metadata/PROVIDERS.md``).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, ClassVar, Final, Literal
from urllib.parse import urlencode

from framehall.metadata.genres import TMDB_GENRES, genre_keys
from framehall.metadata.ids import ExternalIdKey, clean_external_ids
from framehall.metadata.models import (
    MAX_KEYWORD_LENGTH,
    MAX_KEYWORDS,
    Attribution,
    Candidate,
    Details,
    EpisodeInfo,
    Image,
    ImageKind,
    MediaType,
    Person,
    Rating,
    SeasonInfo,
)
from framehall.metadata.providers import values as v
from framehall.metadata.providers.base import MetadataProvider, check_language, search_text
from framehall.metadata.providers.errors import ProviderNotConfiguredError, ProviderNotFoundError
from framehall.metadata.providers.http import ProviderHttp, RateLimiter, provider_policy
from framehall.sources import NetworkRules
from framehall.sources.http import SafeHttpClient

API_BASE: Final = "https://api.themoviedb.org/3"
IMAGE_BASE: Final = "https://image.tmdb.org/t/p/"
HOSTS: Final = frozenset({"api.themoviedb.org", "image.tmdb.org"})
# TMDB allows about 40 requests per second; FRAMEHALL stays well below.
RATE: Final = (20, 1.0)
FALLBACK_LANGUAGE: Final = "en-US"
MAX_CAST: Final = 50
MAX_IMAGES_PER_KIND: Final = 20
_CREW_JOBS: Final = frozenset({"Director", "Screenplay", "Writer", "Novel", "Story", "Creator"})
_V3_KEY: Final = re.compile(r"[0-9a-f]{32}")
_V4_TOKEN: Final = re.compile(
    r"eyJ[A-Za-z0-9_-]{10,600}\.[A-Za-z0-9_-]{10,600}\.[A-Za-z0-9_-]{10,600}"
)
_IMAGE_PATH: Final = re.compile(r"/[A-Za-z0-9_-]{1,100}\.(?:jpg|jpeg|png)")
_FIND_SOURCES: Final = {"imdb": "imdb_id", "tvdb": "tvdb_id"}

type KeyKind = Literal["api_key", "read_access_token"]


def check_api_key(value: str) -> KeyKind:
    """Which kind of TMDB credential ``value`` is; refuses anything else."""
    key = value.strip()
    if _V3_KEY.fullmatch(key):
        return "api_key"
    if _V4_TOKEN.fullmatch(key):
        return "read_access_token"
    raise ProviderNotConfiguredError(
        "tmdb", "the TMDB key must be an API key (32 hex characters) or a read access token"
    )


def image_url(path: Any, size: str = "original") -> str | None:
    """Full image URL for a TMDB ``file_path`` such as ``/abc123.jpg``."""
    if not isinstance(path, str) or not _IMAGE_PATH.fullmatch(path):
        return None
    return f"{IMAGE_BASE}{size}{path}"


def tmdb_http(
    client: SafeHttpClient,
    *,
    network: NetworkRules | None = None,
    limiter: RateLimiter | None = None,
) -> ProviderHttp:
    return ProviderHttp(
        "tmdb", client, provider_policy(HOSTS, network), limiter or RateLimiter(*RATE)
    )


def _year(value: date | None) -> int | None:
    return value.year if value is not None else None


def _images(document: dict[str, Any]) -> tuple[Image, ...]:
    images: list[Image] = []
    for key, kind in (
        ("posters", ImageKind.POSTER),
        ("backdrops", ImageKind.BACKDROP),
        ("logos", ImageKind.LOGO),
        ("stills", ImageKind.THUMB),
    ):
        for entry in v.items(v.obj(document.get("images")).get(key))[:MAX_IMAGES_PER_KIND]:
            url = image_url(entry.get("file_path"))
            if url is None:
                continue
            images.append(
                Image(
                    kind=kind,
                    url=url,
                    width=v.integer(entry, "width", minimum=1),
                    height=v.integer(entry, "height", minimum=1),
                    language=v.language_code(entry, "iso_639_1"),
                    score=v.number(entry, "vote_average", maximum=10.0),
                )
            )
    return tuple(images)


def _main_images(document: dict[str, Any]) -> list[Image]:
    """Poster and backdrop named on the entry itself (used when no image list came)."""
    found = []
    for key, kind in (("poster_path", ImageKind.POSTER), ("backdrop_path", ImageKind.BACKDROP)):
        url = image_url(document.get(key))
        if url is not None:
            found.append(Image(kind=kind, url=url))
    return found


def _people(document: dict[str, Any]) -> tuple[Person, ...]:
    credits = v.obj(document.get("credits"))
    people: list[Person] = []
    for entry in v.items(credits.get("cast"))[:MAX_CAST]:
        name = v.text(entry, "name")
        if name is None:
            continue
        people.append(
            Person(
                name=name,
                character=v.text(entry, "character"),
                job="Actor",
                order=v.integer(entry, "order", maximum=10_000),
                image_url=image_url(entry.get("profile_path"), "w185"),
                provider_id=v.identifier(entry, "id"),
            )
        )
    for entry in v.items(credits.get("crew")):
        name, job = v.text(entry, "name"), v.text(entry, "job", 100)
        if name is not None and job in _CREW_JOBS:
            people.append(
                Person(
                    name=name,
                    job=job,
                    image_url=image_url(entry.get("profile_path"), "w185"),
                    provider_id=v.identifier(entry, "id"),
                )
            )
    for entry in v.items(document.get("created_by")):
        name = v.text(entry, "name")
        if name is not None:
            people.append(Person(name=name, job="Creator", provider_id=v.identifier(entry, "id")))
    return tuple(people)


def _genre_keys(document: dict[str, Any]) -> tuple[str, ...]:
    """Keys by TMDB genre id (the same in every language), else by name."""
    found: dict[str, None] = {}
    for entry in v.items(document.get("genres"), 30):
        number = v.integer(entry, "id", maximum=10_000_000)
        name = v.text(entry, "name", 100)
        keys = TMDB_GENRES.get(number, ()) if number is not None else ()
        for key in keys or (genre_keys(name) if name else ()):
            found.setdefault(key)
    return tuple(found)


def _keywords(document: dict[str, Any]) -> tuple[str, ...]:
    """Keywords of a movie (``keywords.keywords``) or show (``keywords.results``)."""
    holder = v.obj(document.get("keywords"))
    entries = holder.get("keywords") if "keywords" in holder else holder.get("results")
    names = v.names(entries, limit=MAX_KEYWORDS * 2)
    return tuple(name for name in names if len(name) <= MAX_KEYWORD_LENGTH)[:MAX_KEYWORDS]


def _ratings(document: dict[str, Any]) -> tuple[Rating, ...]:
    votes = v.integer(document, "vote_count")
    value = v.number(document, "vote_average", maximum=10.0)
    if value is None or not votes:
        return ()
    return (Rating(source="tmdb", value=value, votes=votes),)


def _movie_certifications(document: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    for country in v.items(v.obj(document.get("release_dates")).get("results")):
        code = v.country_code(country.get("iso_3166_1"))
        if code is None:
            continue
        releases = v.items(country.get("release_dates"))
        # Theatrical (3) first, then any release with a certification.
        releases.sort(key=lambda release: release.get("type") != 3)
        for release in releases:
            certification = v.text(release, "certification", 20)
            if certification:
                found[code] = certification
                break
    return found


def _show_certifications(document: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    for entry in v.items(v.obj(document.get("content_ratings")).get("results")):
        code = v.country_code(entry.get("iso_3166_1"))
        rating = v.text(entry, "rating", 20)
        if code is not None and rating:
            found[code] = rating
    return found


def _external_ids(document: dict[str, Any]) -> dict[str, str]:
    ids = v.obj(document.get("external_ids"))
    return clean_external_ids(
        {
            "imdb": ids.get("imdb_id") or document.get("imdb_id"),
            "tvdb": ids.get("tvdb_id"),
        }
    )


def _candidate(entry: dict[str, Any], media_type: MediaType) -> Candidate | None:
    provider_id = v.identifier(entry, "id")
    title_key, original_key, date_key = (
        ("title", "original_title", "release_date")
        if media_type is MediaType.MOVIE
        else ("name", "original_name", "first_air_date")
    )
    title = v.text(entry, title_key)
    if provider_id is None or title is None:
        return None
    return Candidate(
        provider="tmdb",
        provider_id=provider_id,
        media_type=media_type,
        title=title,
        original_title=v.text(entry, original_key),
        year=_year(v.day(entry, date_key)),
        overview=v.long_text(entry, "overview"),
        popularity=v.number(entry, "popularity"),
        poster_url=image_url(entry.get("poster_path"), "w342"),
        external_ids={"tmdb": provider_id},
    )


class TmdbProvider(MetadataProvider):
    name: ClassVar[str] = "tmdb"
    display_name: ClassVar[str] = "The Movie Database (TMDB)"
    attribution: ClassVar[Attribution] = Attribution(
        provider="tmdb",
        text="This product uses the TMDB API but is not endorsed or certified by TMDB.",
        url="https://www.themoviedb.org",
    )
    media_types: ClassVar[frozenset[MediaType]] = frozenset({MediaType.MOVIE, MediaType.SHOW})

    def __init__(self, api_key: str, http: ProviderHttp) -> None:
        self._kind = check_api_key(api_key)
        self._key = api_key.strip()
        self._http = http

    def __repr__(self) -> str:  # never show the key
        return "TmdbProvider()"

    async def _get(self, path: str, **params: str | int) -> dict[str, Any]:
        query = dict(params)
        headers: dict[str, str] = {}
        if self._kind == "api_key":
            query["api_key"] = self._key
        else:
            headers["Authorization"] = f"Bearer {self._key}"
        url = f"{API_BASE}{path}?{urlencode(query)}" if query else f"{API_BASE}{path}"
        document = await self._http.get_json(url, headers=headers)
        if not isinstance(document, dict):
            return {}
        return document

    async def search(
        self, media_type: MediaType, title: str, year: int | None, *, language: str
    ) -> list[Candidate]:
        language = check_language(language)
        path = "/search/movie" if media_type is MediaType.MOVIE else "/search/tv"
        params: dict[str, str | int] = {
            "query": search_text(title),
            "language": language,
            "include_adult": "false",
            "page": 1,
        }
        if year is not None:
            params["year" if media_type is MediaType.MOVIE else "first_air_date_year"] = year
        document = await self._get(path, **params)
        results = v.items(document.get("results"), 40)
        if not results and year is not None:
            # Release years differ between countries; try again without one.
            del params["year" if media_type is MediaType.MOVIE else "first_air_date_year"]
            results = v.items((await self._get(path, **params)).get("results"), 40)
        candidates = [_candidate(entry, media_type) for entry in results]
        return [candidate for candidate in candidates if candidate is not None]

    async def details(self, media_type: MediaType, provider_id: str, *, language: str) -> Details:
        language = check_language(language)
        number = _tmdb_id(provider_id)
        image_languages = ",".join(dict.fromkeys([language[:2], "en", "null"]))
        if media_type is MediaType.MOVIE:
            path = f"/movie/{number}"
            extras = "credits,release_dates,external_ids,images,keywords"
        else:
            path = f"/tv/{number}"
            extras = "credits,content_ratings,external_ids,images,keywords"
        document = await self._get(
            path,
            language=language,
            append_to_response=extras,
            include_image_language=image_languages,
        )
        if v.identifier(document, "id") is None:
            raise ProviderNotFoundError("tmdb", "not found")
        overview = v.long_text(document, "overview")
        tagline = v.text(document, "tagline")
        if overview is None and language != FALLBACK_LANGUAGE:
            fallback = await self._get(path, language=FALLBACK_LANGUAGE)
            overview = v.long_text(fallback, "overview")
            tagline = tagline or v.text(fallback, "tagline")
        images = _images(document) or tuple(_main_images(document))
        if media_type is MediaType.MOVIE:
            return self._movie(document, number, overview, tagline, images)
        return self._show(document, number, overview, tagline, images)

    def _movie(
        self,
        document: dict[str, Any],
        number: int,
        overview: str | None,
        tagline: str | None,
        images: tuple[Image, ...],
    ) -> Details:
        released = v.day(document, "release_date")
        collection = v.obj(document.get("belongs_to_collection"))
        return Details(
            provider="tmdb",
            provider_id=str(number),
            media_type=MediaType.MOVIE,
            title=v.text(document, "title") or v.text(document, "original_title") or "",
            original_title=v.text(document, "original_title"),
            original_language=v.language_code(document, "original_language"),
            overview=overview,
            tagline=tagline,
            year=_year(released),
            release_date=released,
            status=v.text(document, "status", 40),
            runtime_minutes=v.integer(document, "runtime", maximum=10_000) or None,
            genres=v.names(document.get("genres")),
            genre_keys=_genre_keys(document),
            keywords=_keywords(document),
            studios=v.names(document.get("production_companies")),
            countries=tuple(
                code
                for entry in v.items(document.get("production_countries"))
                if (code := v.country_code(entry.get("iso_3166_1"))) is not None
            ),
            certifications=_movie_certifications(document),
            ratings=_ratings(document),
            external_ids={"tmdb": str(number), **_external_ids(document)},
            people=_people(document),
            images=images,
            collection=v.text(collection, "name"),
            collection_id=v.identifier(collection, "id"),
        )

    def _show(
        self,
        document: dict[str, Any],
        number: int,
        overview: str | None,
        tagline: str | None,
        images: tuple[Image, ...],
    ) -> Details:
        first = v.day(document, "first_air_date")
        status = v.text(document, "status", 40)
        runtimes = document.get("episode_run_time")
        runtime = (
            next(
                (value for value in runtimes if isinstance(value, int) and 0 < value < 10_000), None
            )
            if isinstance(runtimes, list)
            else None
        )
        seasons = tuple(
            SeasonInfo(
                season_number=season,
                title=v.text(entry, "name"),
                overview=v.long_text(entry, "overview"),
                air_date=v.day(entry, "air_date"),
                episode_count=v.integer(entry, "episode_count", maximum=100_000),
                images=tuple(_main_images(entry)),
            )
            for entry in v.items(document.get("seasons"))
            if (season := v.integer(entry, "season_number", maximum=10_000)) is not None
        )
        return Details(
            provider="tmdb",
            provider_id=str(number),
            media_type=MediaType.SHOW,
            title=v.text(document, "name") or v.text(document, "original_name") or "",
            original_title=v.text(document, "original_name"),
            original_language=v.language_code(document, "original_language"),
            overview=overview,
            tagline=tagline,
            year=_year(first),
            release_date=first,
            end_date=v.day(document, "last_air_date") if status in ("Ended", "Canceled") else None,
            status=status,
            runtime_minutes=runtime,
            genres=v.names(document.get("genres")),
            genre_keys=_genre_keys(document),
            keywords=_keywords(document),
            studios=v.names(document.get("networks")),
            countries=tuple(
                code
                for value in (document.get("origin_country") or [])[:20]
                if (code := v.country_code(value)) is not None
            )
            if isinstance(document.get("origin_country"), list)
            else (),
            certifications=_show_certifications(document),
            ratings=_ratings(document),
            external_ids={"tmdb": str(number), **_external_ids(document)},
            people=_people(document),
            images=images,
            seasons=seasons,
        )

    async def season(self, show_id: str, season_number: int, *, language: str) -> SeasonInfo:
        language = check_language(language)
        number = _tmdb_id(show_id)
        if not 0 <= season_number <= 10_000:
            raise ProviderNotFoundError("tmdb", "not found")
        document = await self._get(f"/tv/{number}/season/{season_number}", language=language)
        episodes = []
        for entry in v.items(document.get("episodes"), 2000):
            episode = v.integer(entry, "episode_number", maximum=100_000)
            if episode is None:
                continue
            still = image_url(entry.get("still_path"))
            episodes.append(
                EpisodeInfo(
                    season_number=season_number,
                    episode_number=episode,
                    title=v.text(entry, "name"),
                    overview=v.long_text(entry, "overview"),
                    air_date=v.day(entry, "air_date"),
                    runtime_minutes=v.integer(entry, "runtime", maximum=10_000),
                    images=(Image(kind=ImageKind.THUMB, url=still),) if still else (),
                    ratings=_ratings(entry),
                    provider_id=v.identifier(entry, "id"),
                )
            )
        return SeasonInfo(
            season_number=season_number,
            title=v.text(document, "name"),
            overview=v.long_text(document, "overview"),
            air_date=v.day(document, "air_date"),
            episode_count=len(episodes),
            images=tuple(_main_images(document)),
            episodes=tuple(episodes),
        )

    async def find(self, media_type: MediaType, key: ExternalIdKey, value: str) -> list[Candidate]:
        source = _FIND_SOURCES.get(key)
        cleaned = clean_external_ids({key: value}).get(key)
        if source is None or cleaned is None:
            return []
        try:
            document = await self._get(f"/find/{cleaned}", external_source=source)
        except ProviderNotFoundError:
            return []
        results_key = "movie_results" if media_type is MediaType.MOVIE else "tv_results"
        candidates = [_candidate(entry, media_type) for entry in v.items(document.get(results_key))]
        return [candidate for candidate in candidates if candidate is not None]


def _tmdb_id(value: str) -> int:
    cleaned = clean_external_ids({"tmdb": value}).get("tmdb")
    if cleaned is None:
        raise ProviderNotFoundError("tmdb", "not a TMDB id")
    return int(cleaned)
