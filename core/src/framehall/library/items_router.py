"""Item, home and watch progress endpoints (``/api/v1/items``, ``/api/v1/home``), WP-B10.

Every signed-in account browses what its active profile may see; editing
metadata needs ``libraries.manage``. Watch progress belongs to the active
profile.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import ProblemDetails
from framehall.api.pagination import DEFAULT_LIMIT, MAX_LIMIT
from framehall.auth.dependencies import CurrentPrincipal, client_ip, request_id
from framehall.auth.permissions import LibrariesManager, Permission, has_permission
from framehall.auth.service import RequestOrigin
from framehall.db.session import get_session
from framehall.library import items as service
from framehall.library import watchlist
from framehall.library.featured import featured
from framehall.library.item_schemas import (
    FeaturedItem,
    HomeOut,
    ItemDetail,
    ItemPage,
    ItemSummary,
    ItemUpdate,
    ProgressOut,
    ProgressUpdate,
)
from framehall.library.models import ItemKind, MetadataState, PersonRole
from framehall.library.service import list_libraries
from framehall.profiles.restrictions import restriction_for

router = APIRouter(tags=["items"])

DbSession = Annotated[AsyncSession, Depends(get_session)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


@router.get(
    "/items",
    summary="Browse and search items",
    description="Only what the active profile may see. Without filters: every item of every "
    "library; use `kind` and `parent_id` to walk the tree.",
    responses=_problems(400, 401, 409, 422),
)
async def list_items(
    principal: CurrentPrincipal,
    db: DbSession,
    library_id: uuid.UUID | None = None,
    kind: Annotated[list[ItemKind] | None, Query()] = None,
    parent_id: uuid.UUID | None = None,
    genre: Annotated[str | None, Query(max_length=100)] = None,
    year: Annotated[int | None, Query(ge=1800, le=2200)] = None,
    year_from: Annotated[
        int | None, Query(ge=1800, le=2200, description="Released in or after this year.")
    ] = None,
    year_to: Annotated[
        int | None, Query(ge=1800, le=2200, description="Released in or before this year.")
    ] = None,
    person_id: Annotated[
        uuid.UUID | None,
        Query(description="Items the person is credited in; a show also for its episodes."),
    ] = None,
    role: Annotated[
        PersonRole | None, Query(description="With `person_id`: only credits in this role.")
    ] = None,
    unwatched: bool = False,
    q: Annotated[
        str | None, Query(min_length=1, max_length=200, description="Title search.")
    ] = None,
    metadata_state: Annotated[
        list[MetadataState] | None,
        Query(
            description="Only items in these match states, e.g. `needs_confirmation` and "
            "`unmatched` for the movies and shows an administrator should check."
        ),
    ] = None,
    sort: service.SortKey = "title",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
) -> ItemPage:
    restriction = await restriction_for(db, principal)
    profile_id = principal.session.profile_id
    query = service.ItemQuery(
        library_id=library_id,
        kinds=kind or (),
        parent_id=parent_id,
        genre=genre,
        year=year,
        year_from=year_from,
        year_to=year_to,
        person_id=person_id,
        role=role if person_id is not None else None,
        unwatched=unwatched,
        q=q,
        metadata_states=metadata_state or (),
        sort=sort,
        limit=limit,
        offset=service.decode_offset(cursor),
    )
    items, next_offset = await service.list_items(db, restriction, profile_id, query)
    return ItemPage(
        items=await service.summaries(db, restriction, profile_id, items),
        next_cursor=service.encode_offset(next_offset) if next_offset is not None else None,
    )


@router.get(
    "/items/{item_id}",
    summary="One item with its versions",
    description="Versions list streams and subtitles; `path` only for `libraries.manage`.",
    responses=_problems(401, 404, 409, 422),
)
async def get_item(item_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> ItemDetail:
    restriction = await restriction_for(db, principal)
    item = await service.visible_item(db, restriction, item_id)
    return await service.detail(
        db,
        restriction,
        principal.session.profile_id,
        item,
        with_paths=has_permission(principal.role, Permission.LIBRARIES_MANAGE),
    )


@router.get(
    "/items/{item_id}/children",
    summary="Seasons, episodes, albums or tracks of an item",
    description="In order (season, disc, episode or track number); always one page.",
    responses=_problems(401, 404, 409, 422),
)
async def list_children(
    item_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> list[ItemSummary]:
    restriction = await restriction_for(db, principal)
    item = await service.visible_item(db, restriction, item_id)
    found = await service.children(db, restriction, item)
    return await service.summaries(db, restriction, principal.session.profile_id, found)


@router.patch(
    "/items/{item_id}",
    summary="Edit an item's metadata",
    description="Sets `metadata_state` to `manual`: later scans keep these values. An age "
    "rating on a show applies to its seasons and episodes, on an album to its tracks.",
    responses=_problems(401, 403, 404, 422),
)
async def update_item(
    item_id: uuid.UUID,
    body: ItemUpdate,
    principal: LibrariesManager,
    request: Request,
    db: DbSession,
) -> ItemDetail:
    origin = RequestOrigin(ip_address=client_ip(request), request_id=request_id(request))
    item = await service.update_item(
        db, principal, origin, item_id, body.model_dump(exclude_unset=True)
    )
    restriction = await restriction_for(db, principal)
    return await service.detail(
        db, restriction, principal.session.profile_id, item, with_paths=True
    )


@router.put(
    "/items/{item_id}/progress",
    summary="Save the active profile's position",
    description="For movies, episodes, tracks and videos. The newest `played_at` wins, so "
    "offline clients can sync later.",
    responses=_problems(401, 404, 409, 422),
)
async def put_progress(
    item_id: uuid.UUID, body: ProgressUpdate, principal: CurrentPrincipal, db: DbSession
) -> ProgressOut:
    restriction = await restriction_for(db, principal)
    stored = await service.set_progress(db, principal, restriction, item_id, body)
    return ProgressOut(
        position_seconds=stored.position_seconds,
        completed=stored.completed,
        play_count=stored.play_count,
        last_played_at=stored.last_played_at,
    )


@router.delete(
    "/items/{item_id}/progress",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Mark unwatched",
    description="On a show, season, artist or album: every episode or track in it.",
    responses=_problems(401, 404, 409, 422),
)
async def delete_progress(
    item_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    restriction = await restriction_for(db, principal)
    await service.clear_progress(db, principal, restriction, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/items/{item_id}/watched",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Mark watched",
    description="On a show, season, artist or album: every episode or track in it.",
    responses=_problems(401, 404, 409, 422),
)
async def post_watched(item_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> Response:
    restriction = await restriction_for(db, principal)
    await service.mark_watched(db, principal, restriction, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/home",
    summary="Home rows of the active profile",
    description="Continue watching and next up need an active profile (empty without one); "
    "`featured` then comes from new items and picks only.",
    responses=_problems(401, 409),
)
async def get_home(principal: CurrentPrincipal, db: DbSession) -> HomeOut:
    restriction = await restriction_for(db, principal)
    profile_id = principal.session.profile_id
    libraries = await list_libraries(db)
    continuing, next_up, recent = await service.home(
        db, restriction, profile_id, [library.id for library in libraries]
    )
    chosen = await featured(
        db, restriction, profile_id, continue_watching=continuing, next_up=next_up
    )
    featured_summaries = await service.summaries(
        db, restriction, profile_id, [item for item, _ in chosen]
    )
    return HomeOut(
        featured=[
            FeaturedItem(
                **summary.model_dump(),
                overview=item.overview,
                genres=list(item.genres)[:3],
                reason=reason,
            )
            for summary, (item, reason) in zip(featured_summaries, chosen, strict=True)
        ],
        continue_watching=await service.summaries(db, restriction, profile_id, continuing),
        next_up=await service.summaries(db, restriction, profile_id, next_up),
        recently_added={
            str(library_id): await service.summaries(db, restriction, profile_id, rows)
            for library_id, rows in recent.items()
        },
    )


@router.get(
    "/watchlist",
    summary="The active profile's watchlist",
    description="Newest first; only what the profile may see. Empty without an active profile.",
    responses=_problems(400, 401, 409),
)
async def list_watchlist(
    principal: CurrentPrincipal,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
) -> ItemPage:
    restriction = await restriction_for(db, principal)
    profile_id = principal.session.profile_id
    offset = service.decode_offset(cursor)
    if profile_id is None:
        return ItemPage(items=[], next_cursor=None)
    items, next_offset = await watchlist.page(
        db, restriction, profile_id, limit=limit, offset=offset
    )
    return ItemPage(
        items=await service.summaries(db, restriction, profile_id, items),
        next_cursor=service.encode_offset(next_offset) if next_offset is not None else None,
    )


@router.put(
    "/watchlist/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Put an item on the watchlist",
    description="Movies, shows and videos. Adding it again keeps its place.",
    responses=_problems(401, 404, 409, 422),
)
async def put_watchlist_item(
    item_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    restriction = await restriction_for(db, principal)
    await watchlist.add(db, principal, restriction, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/watchlist/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Take an item off the watchlist",
    description="Also `204` when it was not on it.",
    responses=_problems(401, 404, 409, 422),
)
async def delete_watchlist_item(
    item_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    restriction = await restriction_for(db, principal)
    await watchlist.remove(db, principal, restriction, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
