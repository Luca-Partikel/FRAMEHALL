"""TVmaze: shows, seasons and episodes without an API key.

Terms (https://www.tvmaze.com/api): the data is licensed CC BY-SA 4.0 and
TVmaze must be credited with a link; at least 20 calls per 10 seconds per
IP address are allowed; images may be cached. Descriptions are HTML
fragments and are reduced to plain text here.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, ClassVar, Final
from urllib.parse import urlencode

from framehall.metadata.genres import genre_keys_of
from framehall.metadata.ids import ExternalIdKey, clean_external_ids
from framehall.metadata.models import (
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
    check_image_url,
)
from framehall.metadata.providers import values as v
from framehall.metadata.providers.base import MetadataProvider, search_text
from framehall.metadata.providers.errors import ProviderNotFoundError
from framehall.metadata.providers.http import ProviderHttp, RateLimiter, provider_policy
from framehall.sources import NetworkRules
from framehall.sources.http import SafeHttpClient

API_BASE: Final = "https://api.tvmaze.com"
HOSTS: Final = frozenset({"api.tvmaze.com", "static.tvmaze.com"})
RATE: Final = (18, 10.0)
MAX_CAST: Final = 50
EPISODE_CACHE_SIZE: Final = 32
_IMAGE_KINDS: Final = {
    "poster": ImageKind.POSTER,
    "background": ImageKind.BACKDROP,
    "typography": ImageKind.LOGO,
}
_LOOKUP_KEYS: Final = {"imdb": "imdb", "tvdb": "thetvdb"}


def tvmaze_http(
    client: SafeHttpClient,
    *,
    network: NetworkRules | None = None,
    limiter: RateLimiter | None = None,
) -> ProviderHttp:
    return ProviderHttp(
        "tvmaze", client, provider_policy(HOSTS, network), limiter or RateLimiter(*RATE)
    )


def _image(value: Any, key: str = "original") -> str | None:
    url = v.obj(value).get(key)
    if not isinstance(url, str):
        return None
    try:
        check_image_url(url)
    except ValueError:
        return None
    return url if url.startswith("https://static.tvmaze.com/") else None


def _rating(document: dict[str, Any]) -> tuple[Rating, ...]:
    value = v.number(v.obj(document.get("rating")), "average", maximum=10.0)
    return (Rating(source="tvmaze", value=value),) if value is not None else ()


def _external_ids(document: dict[str, Any], show_id: str) -> dict[str, str]:
    ids = v.obj(document.get("externals"))
    return clean_external_ids(
        {"tvmaze": show_id, "imdb": ids.get("imdb"), "tvdb": ids.get("thetvdb")}
    )


def _year(document: dict[str, Any]) -> int | None:
    premiered = v.day(document, "premiered")
    return premiered.year if premiered is not None else None


def _candidate(show: dict[str, Any]) -> Candidate | None:
    show_id = v.identifier(show, "id")
    title = v.text(show, "name")
    if show_id is None or title is None:
        return None
    return Candidate(
        provider="tvmaze",
        provider_id=show_id,
        media_type=MediaType.SHOW,
        title=title,
        year=_year(show),
        overview=v.html_text(show, "summary"),
        popularity=v.number(show, "weight", maximum=100.0),
        poster_url=_image(show.get("image"), "medium"),
        external_ids=_external_ids(show, show_id),
    )


class TvmazeProvider(MetadataProvider):
    name: ClassVar[str] = "tvmaze"
    display_name: ClassVar[str] = "TVmaze"
    attribution: ClassVar[Attribution] = Attribution(
        provider="tvmaze",
        text="Show data from TVmaze, licensed under CC BY-SA 4.0.",
        url="https://www.tvmaze.com",
        license="CC-BY-SA-4.0",
    )
    media_types: ClassVar[frozenset[MediaType]] = frozenset({MediaType.SHOW})

    def __init__(self, http: ProviderHttp) -> None:
        self._http = http
        self._episodes: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()

    async def _get(self, path: str, **params: str) -> Any:
        url = f"{API_BASE}{path}?{urlencode(params)}" if params else f"{API_BASE}{path}"
        return await self._http.get_json(url)

    async def search(
        self, media_type: MediaType, title: str, year: int | None, *, language: str
    ) -> list[Candidate]:
        if media_type is not MediaType.SHOW:
            return []
        results = await self._get("/search/shows", q=search_text(title))
        candidates = [_candidate(v.obj(entry.get("show"))) for entry in v.items(results, 40)]
        return [candidate for candidate in candidates if candidate is not None]

    async def details(self, media_type: MediaType, provider_id: str, *, language: str) -> Details:
        if media_type is not MediaType.SHOW:
            raise ProviderNotFoundError("tvmaze", "TVmaze has shows only")
        show_id = _tvmaze_id(provider_id)
        document = v.obj(await self._get(f"/shows/{show_id}", embed="cast"))
        if v.identifier(document, "id") is None:
            raise ProviderNotFoundError("tvmaze", "not found")
        seasons = v.items(await self._get(f"/shows/{show_id}/seasons"))
        images = await self._images(show_id, document)
        premiered = v.day(document, "premiered")
        network = v.obj(document.get("network")) or v.obj(document.get("webChannel"))
        country = v.country_code(v.obj(network.get("country")).get("code"))
        return Details(
            provider="tvmaze",
            provider_id=show_id,
            media_type=MediaType.SHOW,
            title=v.text(document, "name") or "",
            overview=v.html_text(document, "summary"),
            year=premiered.year if premiered else None,
            release_date=premiered,
            end_date=v.day(document, "ended"),
            status=v.text(document, "status", 40),
            runtime_minutes=v.integer(document, "runtime", maximum=10_000)
            or v.integer(document, "averageRuntime", maximum=10_000),
            genres=tuple(
                genre[:100]
                for genre in (document.get("genres") or [])[:30]
                if isinstance(genre, str)
            )
            if isinstance(document.get("genres"), list)
            else (),
            genre_keys=genre_keys_of(
                genre for genre in (document.get("genres") or [])[:30] if isinstance(genre, str)
            )
            if isinstance(document.get("genres"), list)
            else (),
            studios=(name,) if (name := v.text(network, "name")) else (),
            countries=(country,) if country else (),
            ratings=_rating(document),
            external_ids=_external_ids(document, show_id),
            people=self._cast(document),
            images=images,
            seasons=tuple(
                SeasonInfo(
                    season_number=number,
                    title=v.text(entry, "name"),
                    overview=v.html_text(entry, "summary"),
                    air_date=v.day(entry, "premiereDate"),
                    episode_count=v.integer(entry, "episodeOrder", maximum=100_000),
                    images=(Image(kind=ImageKind.POSTER, url=url),)
                    if (url := _image(entry.get("image")))
                    else (),
                )
                for entry in seasons
                if (number := v.integer(entry, "number", maximum=10_000)) is not None
            ),
        )

    def _cast(self, document: dict[str, Any]) -> tuple[Person, ...]:
        people: list[Person] = []
        cast = v.items(v.obj(document.get("_embedded")).get("cast"))[:MAX_CAST]
        for order, entry in enumerate(cast):
            person = v.obj(entry.get("person"))
            name = v.text(person, "name")
            if name is None:
                continue
            people.append(
                Person(
                    name=name,
                    character=v.text(v.obj(entry.get("character")), "name"),
                    job="Actor",
                    order=order,
                    image_url=_image(person.get("image"), "medium"),
                    provider_id=v.identifier(person, "id"),
                )
            )
        return tuple(people)

    async def _images(self, show_id: str, document: dict[str, Any]) -> tuple[Image, ...]:
        images: list[Image] = []
        for entry in v.items(await self._get(f"/shows/{show_id}/images"), 100):
            kind = _IMAGE_KINDS.get(str(entry.get("type")))
            original = v.obj(v.obj(entry.get("resolutions")).get("original"))
            url = _image(original, "url")
            if kind is None or url is None:
                continue
            images.append(
                Image(
                    kind=kind,
                    url=url,
                    width=v.integer(original, "width", minimum=1),
                    height=v.integer(original, "height", minimum=1),
                    score=1.0 if entry.get("main") is True else 0.0,
                )
            )
        if not images and (url := _image(document.get("image"))):
            images.append(Image(kind=ImageKind.POSTER, url=url))
        return tuple(images)

    async def _all_episodes(self, show_id: str) -> list[dict[str, Any]]:
        if show_id in self._episodes:
            self._episodes.move_to_end(show_id)
            return self._episodes[show_id]
        episodes = v.items(await self._get(f"/shows/{show_id}/episodes", specials="1"), 5000)
        self._episodes[show_id] = episodes
        if len(self._episodes) > EPISODE_CACHE_SIZE:
            self._episodes.popitem(last=False)
        return episodes

    async def season(self, show_id: str, season_number: int, *, language: str) -> SeasonInfo:
        checked = _tvmaze_id(show_id)
        episodes = []
        for entry in await self._all_episodes(checked):
            number = v.integer(entry, "number", maximum=100_000)
            if v.integer(entry, "season", maximum=10_000) != season_number or number is None:
                continue  # specials without a number are not addressable by S/E
            still = _image(entry.get("image"))
            episodes.append(
                EpisodeInfo(
                    season_number=season_number,
                    episode_number=number,
                    title=v.text(entry, "name"),
                    overview=v.html_text(entry, "summary"),
                    air_date=v.day(entry, "airdate"),
                    runtime_minutes=v.integer(entry, "runtime", maximum=10_000),
                    images=(Image(kind=ImageKind.THUMB, url=still),) if still else (),
                    ratings=_rating(entry),
                    provider_id=v.identifier(entry, "id"),
                )
            )
        if not episodes:
            raise ProviderNotFoundError("tvmaze", "season not found")
        return SeasonInfo(
            season_number=season_number,
            air_date=min((e.air_date for e in episodes if e.air_date), default=None),
            episode_count=len(episodes),
            episodes=tuple(episodes),
        )

    async def find(self, media_type: MediaType, key: ExternalIdKey, value: str) -> list[Candidate]:
        parameter = _LOOKUP_KEYS.get(key)
        cleaned = clean_external_ids({key: value}).get(key)
        if media_type is not MediaType.SHOW or parameter is None or cleaned is None:
            return []
        try:
            document = await self._get("/lookup/shows", **{parameter: cleaned})
        except ProviderNotFoundError:
            return []
        candidate = _candidate(v.obj(document))
        return [candidate] if candidate is not None else []


def _tvmaze_id(value: str) -> str:
    text = value.strip()
    if not text.isascii() or not text.isdigit() or len(text) > 12 or text.startswith("0"):
        raise ProviderNotFoundError("tvmaze", "not a TVmaze id")
    return text
