"""Response and request bodies of the item, home and progress endpoints."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from framehall.library.featured import FeaturedReason
from framehall.library.models import (
    GENRE_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    AnalysisState,
    ItemKind,
    MediaItem,
    MediaVersion,
    MetadataState,
    PersonRole,
    WatchProgress,
)
from framehall.profiles.models import MAX_AGE_RATING_LIMIT

MAX_GENRES = 50

Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH)
]
Genre = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=GENRE_MAX_LENGTH)
]


class ArtworkOut(BaseModel):
    """Image URLs on this server (send the same Authorization as for the API).

    The ``v`` in a URL changes when the image does: cache by URL for good.
    Seasons and episodes without their own poster or backdrop show their
    season's or show's.
    """

    poster: str | None = None
    backdrop: str | None = None
    logo: str | None = None
    thumb: str | None = Field(default=None, description="Episode still.")


class ProgressOut(BaseModel):
    position_seconds: float
    completed: bool
    play_count: int
    last_played_at: datetime

    @classmethod
    def of(cls, progress: WatchProgress | None) -> ProgressOut | None:
        if progress is None:
            return None
        return cls(
            position_seconds=progress.position_seconds,
            completed=progress.completed,
            play_count=progress.play_count,
            last_played_at=progress.last_played_at,
        )


class ItemSummary(BaseModel):
    id: uuid.UUID
    library_id: uuid.UUID
    kind: ItemKind
    title: str
    sort_title: str
    year: int | None
    parent_id: uuid.UUID | None
    show_id: uuid.UUID | None
    season_number: int | None
    episode_number: int | None
    episode_number_end: int | None = Field(description="Last episode of a multi-episode file.")
    disc_number: int | None
    track_number: int | None
    age_rating: int | None
    duration_seconds: float | None
    metadata_state: MetadataState = Field(
        description="Where title, overview and artwork come from: `matched` to a provider "
        "entry, `needs_confirmation` (an administrator picks among candidates), `unmatched`, "
        "or `manual` (edited by an administrator)."
    )
    artwork: ArtworkOut = Field(
        description="Image URLs; each null until the metadata providers have one."
    )
    progress: ProgressOut | None = Field(description="The active profile's progress.")
    on_watchlist: bool = Field(
        default=False, description="On the active profile's watchlist (false without one)."
    )
    child_count: int | None = Field(
        description="Seasons of a show, episodes of a season, albums of an artist, tracks of an "
        "album, as the active profile may see them; null for playable items."
    )
    unwatched_count: int | None = Field(
        description="Episodes of a show or season, tracks of an album, not completed by the "
        "active profile; null otherwise."
    )
    added_at: datetime

    @classmethod
    def of(
        cls,
        item: MediaItem,
        *,
        progress: WatchProgress | None = None,
        child_count: int | None = None,
        unwatched_count: int | None = None,
        on_watchlist: bool = False,
        artwork: ArtworkOut | None = None,
    ) -> ItemSummary:
        return cls(
            **_summary_fields(item, progress, child_count, unwatched_count, on_watchlist, artwork)
        )


def _summary_fields(
    item: MediaItem,
    progress: WatchProgress | None,
    child_count: int | None,
    unwatched_count: int | None,
    on_watchlist: bool,
    artwork: ArtworkOut | None = None,
) -> dict[str, Any]:
    return {
        "id": item.id,
        "library_id": item.library_id,
        "kind": item.kind,
        "title": item.title,
        "sort_title": item.sort_title,
        "year": item.year,
        "parent_id": item.parent_id,
        "show_id": item.show_id,
        "season_number": item.season_number,
        "episode_number": item.episode_number,
        "episode_number_end": item.episode_number_end,
        "disc_number": item.disc_number,
        "track_number": item.track_number,
        "age_rating": item.age_rating,
        "duration_seconds": item.duration_seconds,
        "metadata_state": item.metadata_state,
        "artwork": artwork or ArtworkOut(),
        "progress": ProgressOut.of(progress),
        "child_count": child_count,
        "unwatched_count": unwatched_count,
        "on_watchlist": on_watchlist,
        "added_at": item.created_at,
    }


class VideoOut(BaseModel):
    codec: str
    width: int | None
    height: int | None
    hdr: str
    frame_rate: float | None
    bit_depth: int | None


class AudioOut(BaseModel):
    index: int
    codec: str
    channels: int | None
    language: str | None
    title: str | None
    default: bool


class SubtitleOut(BaseModel):
    index: int | None = Field(description="Stream index in the file; null for a sidecar file.")
    codec: str
    language: str | None
    title: str | None
    forced: bool
    hearing_impaired: bool
    text: bool = Field(description="Text subtitles become WebVTT; picture subtitles are burned in.")
    external: bool


class VersionOut(BaseModel):
    id: uuid.UUID
    file_name: str
    edition: str | None
    part: int | None
    size_bytes: int
    container: str | None
    duration_seconds: float | None
    bitrate: int | None
    video: VideoOut | None
    audio: list[AudioOut]
    subtitles: list[SubtitleOut]
    analysis_state: AnalysisState
    analysis_error: str | None
    path: str | None = Field(
        description="Server path of the file; only for holders of `libraries.manage`."
    )

    @classmethod
    def of(cls, version: MediaVersion, *, path: str | None) -> VersionOut:
        analysis = version.analysis or {}
        videos = analysis.get("video_streams") or []
        video = None
        if videos:
            first = videos[0]
            rate = first.get("frame_rate")
            video = VideoOut(
                codec=first["codec"],
                width=first.get("width"),
                height=first.get("height"),
                hdr=first.get("hdr_format", "sdr"),
                frame_rate=round(rate["numerator"] / rate["denominator"], 3) if rate else None,
                bit_depth=first.get("bit_depth"),
            )
        audio = [
            AudioOut(
                index=stream["index"],
                codec=stream["codec"],
                channels=stream.get("channels"),
                language=stream.get("language"),
                title=stream.get("title"),
                default=bool((stream.get("disposition") or {}).get("default")),
            )
            for stream in analysis.get("audio_streams") or []
        ]
        subtitles = [
            SubtitleOut(
                index=stream["index"],
                codec=stream["codec"],
                language=stream.get("language"),
                title=stream.get("title"),
                forced=bool((stream.get("disposition") or {}).get("forced")),
                hearing_impaired=bool((stream.get("disposition") or {}).get("hearing_impaired")),
                text=bool(stream.get("text_based")),
                external=False,
            )
            for stream in analysis.get("subtitle_streams") or []
        ]
        subtitles.extend(
            SubtitleOut(
                index=None,
                codec=sidecar["format"],
                language=sidecar.get("language"),
                title=sidecar.get("label"),
                forced=bool(sidecar.get("forced")),
                hearing_impaired=bool(sidecar.get("sdh")),
                text=sidecar["format"] not in {"hdmv_pgs_subtitle", "dvd_subtitle"},
                external=True,
            )
            for sidecar in version.external_subtitles
        )
        return cls(
            id=version.id,
            file_name=version.file_name,
            edition=version.edition,
            part=version.part,
            size_bytes=version.size_bytes,
            container=version.container,
            duration_seconds=version.duration_seconds,
            bitrate=version.bitrate,
            video=video,
            audio=audio,
            subtitles=subtitles,
            analysis_state=version.analysis_state,
            analysis_error=version.analysis_error,
            path=path,
        )


class PersonCredit(BaseModel):
    id: uuid.UUID
    name: str = Field(description="Plain text.")
    role: PersonRole
    character: str | None = Field(description="Cast only. Plain text.")
    image: str | None = Field(description="Photo URL on this server, or null.")


class RatingOut(BaseModel):
    source: str = Field(description="tmdb, tvmaze or imdb.")
    value: float = Field(ge=0, le=10)
    votes: int | None


class LinkOut(BaseModel):
    source: str
    url: str


class ItemDetail(ItemSummary):
    original_title: str | None
    overview: str | None = Field(description="Plain text.")
    tagline: str | None = Field(description="Plain text.")
    runtime_minutes: int | None = Field(description="As the metadata provider gives it.")
    certification: str | None = Field(
        description="Certification in the server's metadata country, as the provider spells "
        'it (FSK 12 is "12"); `age_rating` is what restrictions use.'
    )
    genres: list[str]
    studios: list[str]
    release_date: date | None
    external_ids: dict[str, str]
    people: list[PersonCredit] = Field(
        description="Cast in billing order, then directors, creators and writers. Movies and "
        "shows only."
    )
    ratings: list[RatingOut]
    links: list[LinkOut] = Field(description="The item's pages at the metadata providers.")
    versions: list[VersionOut]

    @classmethod
    def of_detail(
        cls,
        item: MediaItem,
        *,
        versions: list[VersionOut],
        progress: WatchProgress | None,
        child_count: int | None,
        unwatched_count: int | None,
        on_watchlist: bool,
        artwork: ArtworkOut | None = None,
        people: list[PersonCredit] | None = None,
        ratings: list[RatingOut] | None = None,
    ) -> ItemDetail:
        return cls(
            **_summary_fields(item, progress, child_count, unwatched_count, on_watchlist, artwork),
            original_title=item.original_title,
            overview=item.overview,
            tagline=item.tagline,
            runtime_minutes=item.runtime_minutes,
            certification=item.certification,
            genres=list(item.genres),
            studios=list(item.studios),
            release_date=item.release_date,
            external_ids={str(key): str(value) for key, value in item.external_ids.items()},
            people=people or [],
            ratings=ratings or [],
            links=links_of(item),
            versions=versions,
        )


def links_of(item: MediaItem) -> list[LinkOut]:
    """Provider pages of a movie or show, from ids that passed validation."""
    if item.kind not in (ItemKind.MOVIE, ItemKind.SHOW):
        return []
    ids = {str(key): str(value) for key, value in item.external_ids.items()}
    links: list[LinkOut] = []
    imdb = ids.get("imdb", "")
    if re.fullmatch(r"tt[0-9]{5,10}", imdb):
        links.append(LinkOut(source="imdb", url=f"https://www.imdb.com/title/{imdb}/"))
    tmdb = ids.get("tmdb", "")
    if re.fullmatch(r"[0-9]{1,12}", tmdb):
        path = "movie" if item.kind == ItemKind.MOVIE else "tv"
        links.append(LinkOut(source="tmdb", url=f"https://www.themoviedb.org/{path}/{tmdb}"))
    tvmaze = ids.get("tvmaze", "")
    if item.kind == ItemKind.SHOW and re.fullmatch(r"[0-9]{1,12}", tvmaze):
        links.append(LinkOut(source="tvmaze", url=f"https://www.tvmaze.com/shows/{tvmaze}"))
    return links


class MatchCandidateOut(BaseModel):
    provider: str
    provider_id: str
    media_type: str
    title: str = Field(description="Plain text.")
    original_title: str | None
    year: int | None
    overview: str | None = Field(description="Plain text, shortened.")
    score: float


class MatchCandidatesOut(BaseModel):
    metadata_state: MetadataState
    provider: str | None = Field(description="The matched entry's provider, if matched.")
    provider_id: str | None
    candidates: list[MatchCandidateOut] = Field(
        description="`match-candidates`: what the last automatic search found when no "
        "candidate was certain enough. `match-search`: what the providers list for the "
        "administrator's query."
    )


class MatchRequest(BaseModel):
    provider: Literal["tmdb", "tvmaze"]
    provider_id: str = Field(pattern=r"^[0-9]{1,12}$")


class MetadataAccepted(BaseModel):
    job_id: uuid.UUID


class AttributionOut(BaseModel):
    provider: str
    text: str
    url: str
    license: str | None


class ItemPage(BaseModel):
    items: list[ItemSummary]
    next_cursor: str | None


class FeaturedItem(ItemSummary):
    overview: str | None = Field(description="Plain text.")
    genres: list[str] = Field(description="At most three.")
    reason: FeaturedReason = Field(
        description="Why it was picked: added recently, on the watchlist, being watched "
        "(resume), the show's next episode is waiting (next_up), or a pick from the catalogue."
    )


class HomeOut(BaseModel):
    featured: list[FeaturedItem] = Field(
        description="Up to six movies and shows for the top of Home, stable for a profile "
        "for a UTC day."
    )
    continue_watching: list[ItemSummary]
    next_up: list[ItemSummary]
    recently_added: dict[str, list[ItemSummary]] = Field(
        description="Per library id, the newest movies, episodes, albums and videos."
    )


class ItemUpdate(BaseModel):
    """Manual metadata. Any change sets ``metadata_state`` to ``manual``."""

    model_config = {"extra": "forbid"}

    title: Title | None = None
    sort_title: Title | None = None
    original_title: Title | None = None
    year: int | None = Field(default=None, ge=1800, le=2200)
    overview: str | None = Field(default=None, max_length=20_000)
    age_rating: int | None = Field(
        default=None,
        ge=0,
        le=MAX_AGE_RATING_LIMIT,
        description="Minimum viewer age; null for unrated (hidden from child profiles). On a "
        "show it applies to its seasons and episodes, on an album to its tracks.",
    )
    genres: list[Genre] | None = Field(default=None, max_length=MAX_GENRES)

    @field_validator("title", "sort_title", "original_title", "overview")
    @classmethod
    def _no_control_characters(cls, value: str | None) -> str | None:
        if value is not None and any(
            (ord(char) < 0x20 and char not in "\n\t") or ord(char) == 0x7F for char in value
        ):
            msg = "must not contain control characters"
            raise ValueError(msg)
        return value


class ProgressUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    position_seconds: float = Field(ge=0, le=1_000_000)
    completed: bool | None = Field(
        default=None,
        description="Omit to let the server decide: the last 5 % or 3 minutes count as watched.",
    )
    played_at: datetime | None = Field(
        default=None,
        description="When this was played (offline clients syncing later); the newest wins. "
        "Defaults to now; times in the future count as now.",
    )

    @field_validator("played_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            msg = "played_at needs a time zone (RFC 3339)"
            raise ValueError(msg)
        return value
