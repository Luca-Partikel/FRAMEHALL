"""Search and people pages (``/api/v1/search``, ``/api/v1/people/{id}``).

Both show only what the active profile may see, like ``GET /items``.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError, ProblemDetails
from framehall.auth.dependencies import CurrentPrincipal, get_rate_limiter, get_settings
from framehall.auth.rate_limit import RateLimiter
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.library import search as service
from framehall.library.search_schemas import PersonPage, SearchResults
from framehall.profiles.restrictions import restriction_for

router = APIRouter(tags=["search"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]
Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


@router.get(
    "/search",
    summary="Search titles, people, years and genres",
    description="Sections for titles, people, a year or decade and a genre. With fewer than 3 "
    "titles, `suggestions`: with `suggest=true` (send it when the user submits or pauses, not "
    "per keystroke) the server may look the query up at its metadata provider and suggest "
    "similar titles of the library; otherwise titles spelled alike. The query is never logged.",
    responses=_problems(401, 409, 422, 503),
)
async def search(
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
    settings: AppSettings,
    limiter: Limiter,
    q: Annotated[
        str,
        Query(
            min_length=1,
            max_length=service.MAX_QUERY_LENGTH,
            description="What the user typed (1 to 100 characters).",
        ),
    ],
    limit: Annotated[
        int,
        Query(
            ge=1, le=service.MAX_SECTION_LIMIT, description="Items per section (people: up to 5)."
        ),
    ] = service.DEFAULT_SECTION_LIMIT,
    suggest: Annotated[
        bool, Query(description="Allow a lookup at the metadata provider for suggestions.")
    ] = False,
) -> SearchResults:
    text = " ".join(q.split())
    if not text:
        raise AppError(422, "invalid_query", "Type something to search for.")
    restriction = await restriction_for(db, principal)
    lookups = service.TitleLookups(settings, request.app.state.redis, limiter) if suggest else None
    return await service.search(
        db,
        restriction,
        principal.session.profile_id,
        text,
        limit=limit,
        lookups=lookups,
        account=principal.user_id,
        language=settings.metadata_language,
    )


@router.get(
    "/people/{person_id}",
    summary="A person and their items",
    description="Every movie, show and video the active profile may see that the person is "
    "credited in (a show also for its episodes), newest first, with the roles. 404 when the "
    "profile may see none.",
    responses=_problems(401, 404, 409, 422),
)
async def get_person(
    person_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> PersonPage:
    restriction = await restriction_for(db, principal)
    return await service.person_page(db, restriction, principal.session.profile_id, person_id)
