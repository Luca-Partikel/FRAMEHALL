"""Artwork, photos of people, metadata matching and provider credits (WP-B11).

- ``GET /items/{id}/artwork/{kind}`` and ``GET /people/{id}/image`` serve the
  images the metadata job downloaded, to whoever may see the item (or one
  item the person appears in). Clients never load provider URLs.
- Administrators (``libraries.manage``) see the candidates of an uncertain
  match, pick an entry, and ask for metadata to be fetched again.
- ``GET /about/attributions`` lists the credits the active providers' terms
  require.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from typing import Annotated, Any, Final

import anyio.to_thread
import structlog
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse
from redis.asyncio import Redis
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError, ProblemDetails
from framehall.auth.dependencies import (
    CurrentPrincipal,
    client_ip,
    get_rate_limiter,
    get_settings,
    request_id,
)
from framehall.auth.permissions import LibrariesManager
from framehall.auth.rate_limit import Limit, RateLimiter
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.jobs.models import Job, JobState
from framehall.jobs.service import enqueue, wake_workers
from framehall.library.artwork import open_artwork
from framehall.library.item_schemas import (
    AttributionOut,
    MatchCandidateOut,
    MatchCandidatesOut,
    MatchRequest,
    MetadataAccepted,
)
from framehall.library.items import ItemNotFoundError, visible_item
from framehall.library.jobs import (
    METADATA,
    ManualMatch,
    MetadataPayload,
    metadata_idempotency_key,
)
from framehall.library.matching import search_entries
from framehall.library.models import (
    ArtworkKind,
    ItemArtwork,
    ItemKind,
    ItemPerson,
    LibraryKind,
    MediaItem,
)
from framehall.library.models import Person as PersonRow
from framehall.library.service import get_library
from framehall.media import MediaFileResponse, plan_file_reply
from framehall.metadata import MediaType
from framehall.metadata.providers import TmdbProvider, TvmazeProvider
from framehall.metadata.providers.base import MAX_QUERY_LENGTH, search_text
from framehall.profiles.restrictions import restriction_for
from framehall.server.audit import record_audit_event

log = structlog.get_logger(__name__)
router = APIRouter(tags=["metadata"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]
Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
PROVIDERS: dict[str, type[TmdbProvider | TvmazeProvider]] = {
    "tmdb": TmdbProvider,
    "tvmaze": TvmazeProvider,
}
IMMUTABLE = "private, max-age=31536000, immutable"
# Served under an outdated version: the image changed, so do not keep this answer.
REVALIDATE = "private, no-cache"
MATCHABLE_KINDS = (ItemKind.MOVIE, ItemKind.SHOW)
# An administrator's searches at the providers (match-search): every search
# reaches the providers, so they are limited per account and for the server.
MATCH_SEARCHES_PER_ACCOUNT: Final = Limit("match-search-account", attempts=20, window_seconds=60)
MATCH_SEARCHES_PER_SERVER: Final = Limit("match-search-server", attempts=30, window_seconds=60)
MATCH_SEARCH_TIMEOUT_SECONDS: Final = 10.0


class BlankQueryError(AppError):
    def __init__(self) -> None:
        super().__init__(422, "query_blank", "Enter a title to search for.")


class ArtworkNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "artwork_not_found", "There is no such image.")


class NotMatchableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "item_not_matchable",
            "Only movies and shows are matched; seasons and episodes follow their show.",
        )


class ProviderUnsupportedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "metadata_provider_unsupported",
            "This provider is not set up here, or has no entries of this kind "
            "(TVmaze lists shows only).",
        )


class MatchInProgressError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "metadata_match_in_progress",
            "Another match for this item is still running. Try again when it has finished.",
        )


class MetadataProviderUnavailableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "metadata_provider_unavailable",
            "The metadata providers did not answer. Try again in a moment.",
        )


class MetadataDisabledError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "metadata_providers_disabled",
            "No metadata provider is set up on this server (FRAMEHALL_METADATA_PROVIDERS).",
        )


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


async def _image(
    request: Request, settings: Settings, file_name: str, content_type: str, fresh: bool
) -> MediaFileResponse:
    file = await anyio.to_thread.run_sync(open_artwork, settings, file_name)
    if file is None:
        raise ArtworkNotFoundError
    reply = plan_file_reply(
        method="GET",
        size=file.size,
        etag=file.etag,
        last_modified=file.last_modified,
        content_type=content_type,
        if_none_match=request.headers.get("if-none-match"),
    )
    headers = {**reply.headers, "cache-control": IMMUTABLE if fresh else REVALIDATE}
    return MediaFileResponse(file, replace(reply, headers=headers))


_IMAGE_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}},
        "description": "The image; cache it by URL.",
    },
    **_problems(401, 404, 409, 422),
}


@router.get(
    "/items/{item_id}/artwork/{kind}",
    summary="An item's image",
    description="JPEG, PNG or WebP as downloaded from the metadata provider. URLs come from "
    "`artwork` in item responses; their `v` changes with the image.",
    response_class=FileResponse,
    responses=_IMAGE_RESPONSE,
)
async def get_artwork(
    item_id: uuid.UUID,
    kind: ArtworkKind,
    principal: CurrentPrincipal,
    db: DbSession,
    settings: AppSettings,
    request: Request,
    v: Annotated[int | None, Query(ge=1, description="Version from the URL.")] = None,
) -> MediaFileResponse:
    restriction = await restriction_for(db, principal)
    await visible_item(db, restriction, item_id)
    row = await db.get(ItemArtwork, (item_id, kind))
    if row is None:
        raise ArtworkNotFoundError
    return await _image(request, settings, row.file_name, row.content_type, v == row.version)


@router.get(
    "/people/{person_id}/image",
    summary="A person's photo",
    description="Shown to profiles that may see at least one item the person is credited in.",
    response_class=FileResponse,
    responses=_IMAGE_RESPONSE,
)
async def get_person_image(
    person_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    settings: AppSettings,
    request: Request,
    v: Annotated[int | None, Query(ge=1, description="Version from the URL.")] = None,
) -> MediaFileResponse:
    restriction = await restriction_for(db, principal)
    person = await db.get(PersonRow, person_id)
    credited = await db.scalar(
        select(
            exists().where(
                ItemPerson.person_id == person_id,
                ItemPerson.item_id == MediaItem.id,
                restriction.where(MediaItem.age_rating),
            )
        )
    )
    if (
        person is None
        or not credited
        or person.image_file is None
        or person.image_content_type is None
    ):
        raise ArtworkNotFoundError
    return await _image(
        request, settings, person.image_file, person.image_content_type, v == person.image_version
    )


async def _matchable(db: AsyncSession, item_id: uuid.UUID) -> MediaItem:
    item = await db.get(MediaItem, item_id)
    if item is None:
        raise ItemNotFoundError
    if item.kind not in MATCHABLE_KINDS:
        raise NotMatchableError
    return item


@router.get(
    "/items/{item_id}/match-candidates",
    summary="Candidates of an uncertain match",
    description="What the last search found for a movie or show when no candidate was certain "
    "enough (`metadata_state` `needs_confirmation`). Needs `libraries.manage`.",
    responses=_problems(401, 403, 404, 422),
)
async def get_match_candidates(
    item_id: uuid.UUID, principal: LibrariesManager, db: DbSession
) -> MatchCandidatesOut:
    item = await _matchable(db, item_id)
    candidates = [
        MatchCandidateOut.model_validate(candidate) for candidate in item.match_candidates or []
    ]
    return MatchCandidatesOut(
        metadata_state=item.metadata_state,
        provider=item.metadata_provider,
        provider_id=item.metadata_provider_id,
        candidates=candidates,
    )


@router.get(
    "/items/{item_id}/match-search",
    summary="Search the metadata providers for a movie or show",
    description="Entries the configured providers list for a title, to pick one with "
    "`POST /items/{id}/match`: TMDB first, TVmaze for shows, each provider's best first. Only "
    "`q` and `year` are sent to the providers, live; 20 searches a minute per account and 30 "
    "for the server. Needs `libraries.manage`.",
    responses=_problems(401, 403, 404, 409, 422, 429, 503),
)
async def get_match_search(
    item_id: uuid.UUID,
    principal: LibrariesManager,
    db: DbSession,
    settings: AppSettings,
    limiter: Limiter,
    q: Annotated[
        str,
        Query(min_length=1, max_length=MAX_QUERY_LENGTH, description="The title to look for."),
    ],
    year: Annotated[int | None, Query(ge=1800, le=2200)] = None,
) -> MatchCandidatesOut:
    item = await _matchable(db, item_id)
    title = search_text(q)
    if not title:
        raise BlankQueryError
    media_type = MediaType.MOVIE if item.kind == ItemKind.MOVIE else MediaType.SHOW
    current = MatchCandidatesOut(
        metadata_state=item.metadata_state,
        provider=item.metadata_provider,
        provider_id=item.metadata_provider_id,
        candidates=[],
    )
    if not settings.active_metadata_providers:
        raise MetadataDisabledError
    account = str(principal.user_id)
    # The connection goes back to the pool while the providers answer (rolling
    # back expires every loaded row: read nothing from them afterwards).
    await db.rollback()
    await limiter.hit(MATCH_SEARCHES_PER_ACCOUNT, account)
    await limiter.hit(MATCH_SEARCHES_PER_SERVER, "server")
    try:
        async with asyncio.timeout(MATCH_SEARCH_TIMEOUT_SECONDS):
            found = await search_entries(settings, media_type, title, year)
    except TimeoutError:
        log.warning("metadata_entry_search_timed_out")
        raise MetadataProviderUnavailableError from None
    if found.asked == 0:
        raise ProviderUnsupportedError
    if found.answered == 0:
        raise MetadataProviderUnavailableError
    return current.model_copy(
        update={
            "candidates": [MatchCandidateOut.model_validate(entry) for entry in found.candidates]
        }
    )


async def _queue(
    db: AsyncSession,
    request: Request,
    settings: Settings,
    payload: MetadataPayload,
    *,
    action: str,
    target_type: str,
    target_id: uuid.UUID,
    actor: uuid.UUID,
    details: dict[str, Any],
) -> Job:
    if not settings.active_metadata_providers:
        raise MetadataDisabledError
    job = await enqueue(
        db,
        METADATA,
        payload,
        idempotency_key=metadata_idempotency_key(payload),
        created_by=actor,
    )
    wanted = payload.model_dump(mode="json")
    if job.payload != wanted:
        # An unfinished request of the same kind: a waiting match takes the
        # newest pick; one a worker has started cannot change any more. The
        # lock keeps workers from claiming the job meanwhile.
        locked = await db.get(Job, job.id, with_for_update=True, populate_existing=True)
        if locked is None or locked.state != JobState.QUEUED:
            raise MatchInProgressError
        locked.payload = wanted
    record_audit_event(
        db,
        action,
        actor_user_id=actor,
        target_type=target_type,
        target_id=target_id,
        ip_address=client_ip(request),
        request_id=request_id(request),
        details={**details, "job_id": str(job.id)},
    )
    await db.commit()
    redis: Redis = request.app.state.redis
    await wake_workers(db, redis)
    return job


@router.post(
    "/items/{item_id}/match",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Match a movie or show to a provider entry",
    description="Queues a job that applies the entry's details and artwork, also to an item "
    "an administrator edited. Needs `libraries.manage`.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def post_match(
    item_id: uuid.UUID,
    body: MatchRequest,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> MetadataAccepted:
    item = await _matchable(db, item_id)
    media_type = MediaType.MOVIE if item.kind == ItemKind.MOVIE else MediaType.SHOW
    active = settings.active_metadata_providers
    if not active:
        raise MetadataDisabledError
    if body.provider not in active or media_type not in PROVIDERS[body.provider].media_types:
        raise ProviderUnsupportedError
    job = await _queue(
        db,
        request,
        settings,
        MetadataPayload(
            library_id=item.library_id,
            item_id=item.id,
            match=ManualMatch(provider=body.provider, provider_id=body.provider_id),
        ),
        action="item.match_requested",
        target_type="media_item",
        target_id=item.id,
        actor=principal.user_id,
        details={"provider": body.provider, "provider_id": body.provider_id},
    )
    return MetadataAccepted(job_id=job.id)


@router.post(
    "/items/{item_id}/metadata/refresh",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Fetch a movie's or show's metadata again",
    description="Identifies it again when it is not matched. Items an administrator edited "
    "are left alone. Needs `libraries.manage`.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def post_item_refresh(
    item_id: uuid.UUID,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> MetadataAccepted:
    item = await _matchable(db, item_id)
    job = await _queue(
        db,
        request,
        settings,
        MetadataPayload(library_id=item.library_id, item_id=item.id, refresh=True),
        action="item.metadata_refresh_requested",
        target_type="media_item",
        target_id=item.id,
        actor=principal.user_id,
        details={},
    )
    return MetadataAccepted(job_id=job.id)


@router.post(
    "/libraries/{library_id}/metadata/refresh",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Fetch the metadata of a library's movies and shows again",
    description="Also searches again for every unmatched item. Needs `libraries.manage`.",
    responses=_problems(401, 403, 404, 409, 422),
)
async def post_library_refresh(
    library_id: uuid.UUID,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> MetadataAccepted:
    library = await get_library(db, library_id)
    if library.kind == LibraryKind.MUSIC:
        raise NotMatchableError
    job = await _queue(
        db,
        request,
        settings,
        MetadataPayload(library_id=library.id, refresh=True),
        action="library.metadata_refresh_requested",
        target_type="library",
        target_id=library.id,
        actor=principal.user_id,
        details={},
    )
    return MetadataAccepted(job_id=job.id)


@router.get(
    "/about/attributions",
    summary="Credits of the metadata providers in use",
    description="Show them on About screens: the providers' terms require it. Plain text.",
    responses=_problems(401),
)
async def get_attributions(
    principal: CurrentPrincipal, settings: AppSettings
) -> list[AttributionOut]:
    del principal  # any signed-in account
    return [
        AttributionOut.model_validate(PROVIDERS[name].attribution.model_dump())
        for name in settings.active_metadata_providers
    ]
