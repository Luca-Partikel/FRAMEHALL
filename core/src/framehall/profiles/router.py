"""Profile endpoints (``/api/v1/profiles``), WP-B4.

Every signed-in account lists and selects its own profiles. Managing them
needs ``profiles.manage``; restrictions and the profiles of other accounts
need ``profiles.restrict`` (see ``profiles.service``).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Annotated, Any

import anyio
import anyio.to_thread
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse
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
from framehall.library.artwork import open_artwork, remove_artwork, write_artwork
from framehall.media import MediaFileResponse, plan_file_reply
from framehall.profiles import service
from framehall.profiles.avatars import (
    AVATAR_CONTENT_TYPE,
    AVATAR_SIZE,
    AVATAR_UPLOADS_PER_ACCOUNT,
    AVATARS,
    MAX_AVATAR_SIDE,
    MAX_AVATAR_UPLOAD_BYTES,
    MAX_PIXELS,
    AvatarNotFoundError,
    AvatarTooLargeError,
    AvatarTypeError,
    decode_slots,
    render_avatar,
)
from framehall.profiles.pins import load_pepper
from framehall.profiles.schemas import PinBody, ProfileCreate, ProfileOut, ProfileUpdate, SelectBody

router = APIRouter(tags=["profiles"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
AppSettings = Annotated[Settings, Depends(get_settings)]
# Pictures change rarely: cache a URL with the current version for good.
IMMUTABLE = "private, max-age=31536000, immutable"
REVALIDATE = "private, no-cache"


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
    profile_id: uuid.UUID,
    principal: ProfilesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> None:
    avatar = await service.delete_profile(db, principal, profile_id, origin=_origin(request))
    if avatar is not None:
        await anyio.to_thread.run_sync(remove_artwork, settings, [avatar], AVATARS)


_UPLOAD_TYPES = ("image/jpeg", "image/png", "image/webp")


async def _upload(request: Request) -> bytes:
    """The request body: an image of at most MAX_AVATAR_UPLOAD_BYTES."""
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type not in _UPLOAD_TYPES:
        raise AvatarTypeError
    length = request.headers.get("content-length", "")
    if length.isascii() and length.isdigit() and int(length) > MAX_AVATAR_UPLOAD_BYTES:
        raise AvatarTooLargeError
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_AVATAR_UPLOAD_BYTES:
            raise AvatarTooLargeError
    return bytes(data)


def _decode_slots(request: Request) -> anyio.Semaphore:
    slots: anyio.Semaphore | None = getattr(request.app.state, "avatar_decodes", None)
    if slots is None:
        slots = decode_slots()
        request.app.state.avatar_decodes = slots
    return slots


@router.put(
    "/profiles/{profile_id}/avatar",
    summary="Set the picture of a profile",
    description=(
        f"The body is the image itself (`Content-Type` `image/jpeg`, `image/png` or "
        f"`image/webp`, at most {MAX_AVATAR_UPLOAD_BYTES // (1024 * 1024)} MiB, "
        f"{MAX_PIXELS['JPEG'] // 1_000_000} megapixels for JPEG, "
        f"{MAX_PIXELS['PNG'] // 1_000_000} for PNG and WebP, and {MAX_AVATAR_SIDE:,} pixels on "
        f"a side). It is cut to a square and stored as a "
        f"new {AVATAR_SIZE} x {AVATAR_SIZE} JPEG without the upload's metadata. "
        f"{AVATAR_UPLOADS_PER_ACCOUNT.attempts} uploads per account and hour."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                content_type: {"schema": {"type": "string", "format": "binary"}}
                for content_type in _UPLOAD_TYPES
            },
        }
    },
    responses=_problems(401, 403, 404, 413, 415, 422, 429, 503),
)
async def set_avatar(
    profile_id: uuid.UUID,
    principal: ProfilesManager,
    request: Request,
    db: DbSession,
    limiter: Limiter,
    settings: AppSettings,
) -> ProfileOut:
    await service.check_avatar_change(db, principal, profile_id)
    # No connection is held while the upload arrives and is decoded (a commit
    # keeps the loaded rows; this transaction only read).
    await db.commit()
    await limiter.hit(AVATAR_UPLOADS_PER_ACCOUNT, str(principal.user_id))
    picture = await render_avatar(await _upload(request), _decode_slots(request))
    name = await anyio.to_thread.run_sync(
        write_artwork, settings, picture, AVATAR_CONTENT_TYPE, AVATARS
    )
    try:
        profile, replaced = await service.set_avatar(
            db, principal, profile_id, name, origin=_origin(request)
        )
    except BaseException:
        await anyio.to_thread.run_sync(remove_artwork, settings, [name], AVATARS)
        raise
    if replaced is not None:
        await anyio.to_thread.run_sync(remove_artwork, settings, [replaced], AVATARS)
    return ProfileOut.of(profile, active_id=principal.session.profile_id)


@router.delete(
    "/profiles/{profile_id}/avatar",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove the picture of a profile",
    responses=_problems(401, 403, 404, 422),
)
async def remove_avatar(
    profile_id: uuid.UUID,
    principal: ProfilesManager,
    request: Request,
    db: DbSession,
    settings: AppSettings,
) -> None:
    _, replaced = await service.set_avatar(db, principal, profile_id, None, origin=_origin(request))
    if replaced is not None:
        await anyio.to_thread.run_sync(remove_artwork, settings, [replaced], AVATARS)


@router.get(
    "/profiles/{profile_id}/avatar",
    summary="The picture of a profile",
    description=(
        "For the profile's own account and administrators who may manage it. URLs come "
        "from `avatar` in profile responses."
    ),
    response_class=FileResponse,
    responses={
        200: {"content": {"image/jpeg": {}}, "description": "The picture; cache it by URL."},
        **_problems(401, 404, 422),
    },
)
async def get_avatar(
    profile_id: uuid.UUID,
    principal: CurrentPrincipal,
    request: Request,
    db: DbSession,
    settings: AppSettings,
    v: Annotated[int | None, Query(description="The picture's version, from its URL.")] = None,
) -> MediaFileResponse:
    profile = await service.readable_profile(db, principal, profile_id)
    if profile.avatar_file is None:
        raise AvatarNotFoundError
    file = await anyio.to_thread.run_sync(open_artwork, settings, profile.avatar_file, AVATARS)
    if file is None:
        raise AvatarNotFoundError
    reply = plan_file_reply(
        method="GET",
        size=file.size,
        etag=file.etag,
        last_modified=file.last_modified,
        content_type=AVATAR_CONTENT_TYPE,
        if_none_match=request.headers.get("if-none-match"),
    )
    fresh = v == profile.avatar_version
    headers = {**reply.headers, "cache-control": IMMUTABLE if fresh else REVALIDATE}
    return MediaFileResponse(file, replace(reply, headers=headers))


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
