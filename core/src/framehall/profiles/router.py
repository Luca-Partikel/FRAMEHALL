"""Profile endpoints (``/api/v1/profiles``), WP-B4.

Every signed-in account lists and selects its own profiles. Managing them
needs ``profiles.manage``; restrictions and the profiles of other accounts
need ``profiles.restrict`` (see ``profiles.service``).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import ProblemDetails
from framehall.api.pagination import Page
from framehall.auth.dependencies import (
    CurrentPrincipal,
    client_ip,
    get_rate_limiter,
    get_settings,
    request_id,
)
from framehall.auth.permissions import ProfilesManager, ProfilesRestrictor
from framehall.auth.rate_limit import RateLimiter
from framehall.auth.service import RequestOrigin
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.profiles import service
from framehall.profiles.pins import load_pepper
from framehall.profiles.schemas import PinBody, ProfileCreate, ProfileOut, ProfileUpdate, SelectBody

router = APIRouter(tags=["profiles"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]


def get_pepper(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> bytes:
    """The PIN pepper, read (or created) once per process; a sync dependency runs in a thread."""
    pepper: bytes | None = getattr(request.app.state, "pin_pepper", None)
    if pepper is None:
        pepper = load_pepper(settings)
        request.app.state.pin_pepper = pepper
    return pepper


Pepper = Annotated[bytes, Depends(get_pepper)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


def _origin(request: Request) -> RequestOrigin:
    return RequestOrigin(ip_address=client_ip(request), request_id=request_id(request))


def _page(profiles: list[Any], active_id: uuid.UUID | None) -> Page[ProfileOut]:
    return Page[ProfileOut](
        items=[ProfileOut.of(profile, active_id=active_id) for profile in profiles],
        next_cursor=None,
    )


@router.get(
    "/profiles",
    summary="Profiles of the signed-in account",
    description=f"At most {service.MAX_PROFILES_PER_ACCOUNT} profiles; always one page.",
    responses=_problems(401),
)
async def list_own_profiles(principal: CurrentPrincipal, db: DbSession) -> Page[ProfileOut]:
    profiles = await service.list_profiles(db, principal.user_id)
    return _page(profiles, principal.session.profile_id)


@router.post(
    "/profiles",
    status_code=status.HTTP_201_CREATED,
    summary="Create a profile for the signed-in account",
    description="Setting `is_child` or `max_age_rating` needs an administrator.",
    responses=_problems(401, 403, 409, 422),
)
async def create_own_profile(
    body: ProfileCreate, principal: ProfilesManager, request: Request, db: DbSession
) -> ProfileOut:
    profile = await service.create_profile(
        db,
        principal,
        principal.user_id,
        display_name=body.display_name,
        language=body.language,
        is_child=body.is_child,
        max_age_rating=body.max_age_rating,
        origin=_origin(request),
    )
    return ProfileOut.of(profile, active_id=principal.session.profile_id)


@router.patch(
    "/profiles/{profile_id}",
    summary="Rename a profile or change its language or restrictions",
    description=(
        "Changing `is_child` or `max_age_rating` needs an administrator "
        "and is recorded in the audit log."
    ),
    responses=_problems(401, 403, 404, 409, 422),
)
async def update_profile(
    profile_id: uuid.UUID,
    body: ProfileUpdate,
    principal: ProfilesManager,
    request: Request,
    db: DbSession,
) -> ProfileOut:
    changes = body.model_dump(include=body.model_fields_set)
    profile = await service.update_profile(
        db, principal, profile_id, changes=changes, origin=_origin(request)
    )
    return ProfileOut.of(profile, active_id=principal.session.profile_id)


@router.delete(
    "/profiles/{profile_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a profile",
    description="An account keeps at least one profile (`409 last_profile`).",
    responses=_problems(401, 403, 404, 409, 422),
)
async def delete_profile(
    profile_id: uuid.UUID, principal: ProfilesManager, request: Request, db: DbSession
) -> None:
    await service.delete_profile(db, principal, profile_id, origin=_origin(request))


@router.put(
    "/profiles/{profile_id}/pin",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Set the PIN of a profile",
    description=(
        "Needs the password entered within the last 10 minutes "
        "(`POST /auth/reauthenticate`). Lifts a PIN lock."
    ),
    responses=_problems(401, 403, 404, 422),
)
async def set_pin(
    profile_id: uuid.UUID,
    body: PinBody,
    principal: ProfilesManager,
    request: Request,
    db: DbSession,
    limiter: Limiter,
    pepper: Pepper,
) -> None:
    await service.set_pin(
        db, limiter, principal, profile_id, pin=body.pin, pepper=pepper, origin=_origin(request)
    )


@router.delete(
    "/profiles/{profile_id}/pin",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove the PIN of a profile",
    description="Needs the password entered within the last 10 minutes.",
    responses=_problems(401, 403, 404, 422),
)
async def remove_pin(
    profile_id: uuid.UUID,
    principal: ProfilesManager,
    request: Request,
    db: DbSession,
    limiter: Limiter,
) -> None:
    await service.set_pin(
        db, limiter, principal, profile_id, pin=None, pepper=b"", origin=_origin(request)
    )


@router.post(
    "/profiles/{profile_id}/select",
    summary="Make a profile the active profile of this session",
    description=(
        "A profile with a PIN needs it unless it is already active. Five wrong PINs lock the "
        "profile in this session for 15 minutes (`429`); ten within 24 hours lock it until the "
        "account password is entered again (`423 profile_locked`). CHILD accounts select only "
        "child profiles."
    ),
    responses=_problems(401, 403, 404, 422, 423, 429),
)
async def select_profile(
    profile_id: uuid.UUID,
    body: SelectBody,
    principal: CurrentPrincipal,
    request: Request,
    db: DbSession,
    limiter: Limiter,
    pepper: Pepper,
) -> ProfileOut:
    profile = await service.select_profile(
        db,
        limiter,
        principal,
        profile_id,
        pin=body.pin,
        pepper=pepper,
        origin=_origin(request),
    )
    return ProfileOut.of(profile, active_id=profile.id)


@router.get(
    "/users/{user_id}/profiles",
    summary="Profiles of an account (administrators)",
    responses=_problems(401, 403, 404, 422),
)
async def list_user_profiles(
    user_id: uuid.UUID, principal: ProfilesRestrictor, db: DbSession
) -> Page[ProfileOut]:
    owner = await service.readable_owner(db, principal, user_id)
    profiles = await service.list_profiles(db, owner.id)
    active = principal.session.profile_id if owner.id == principal.user_id else None
    return _page(profiles, active)


@router.post(
    "/users/{user_id}/profiles",
    status_code=status.HTTP_201_CREATED,
    summary="Create a profile for an account (administrators)",
    responses=_problems(401, 403, 404, 409, 422),
)
async def create_user_profile(
    user_id: uuid.UUID,
    body: ProfileCreate,
    principal: ProfilesRestrictor,
    request: Request,
    db: DbSession,
) -> ProfileOut:
    profile = await service.create_profile(
        db,
        principal,
        user_id,
        display_name=body.display_name,
        language=body.language,
        is_child=body.is_child,
        max_age_rating=body.max_age_rating,
        origin=_origin(request),
    )
    active = principal.session.profile_id if user_id == principal.user_id else None
    return ProfileOut.of(profile, active_id=active)
