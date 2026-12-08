"""Profiles: management, PINs and selection (WP-B4, AUTH_REQUIREMENTS AZ-4, PIN, RL-4).

Who may do what:

- Every signed-in account lists its own profiles and selects one of them.
  CHILD accounts select only child profiles. A profile with a PIN needs it,
  unless it is already the active profile.
- Accounts with ``profiles.manage`` (USER, ADMIN, SUPERADMIN) create, rename
  and delete their own profiles and set their PINs; PIN changes need a
  recent password entry.
- Restrictions (``is_child``, ``max_age_rating``) and the profiles of other
  accounts need ``profiles.restrict`` (ADMIN, SUPERADMIN), and for other
  accounts a role that may manage the owner.
- Nothing is managed from a session whose active profile is a child
  profile: a child at a shared account can only switch profiles (checked
  by the permission dependencies and again here).

A profile of another account is reported as not found to callers without
``profiles.restrict``, so profile ids cannot be probed.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.auth.permissions import (
    Permission,
    PermissionDeniedError,
    can_manage,
    ensure_no_child_profile,
    has_permission,
)
from framehall.auth.rate_limit import (
    PIN_FAILURES_PER_PROFILE,
    PIN_FAILURES_PER_SESSION,
    RateLimitedError,
    RateLimiter,
)
from framehall.auth.service import RequestOrigin, require_recent_password
from framehall.db.ids import uuid7
from framehall.events import Audience, Event, publish_after_commit
from framehall.events.types import PROFILE_SELECTED
from framehall.playback.ending import end_for_profile, end_for_profile_switch
from framehall.profiles.hooks import announce_profile_change
from framehall.profiles.models import CHILD_DEFAULT_MAX_AGE_RATING, Profile
from framehall.profiles.pins import hash_pin, verify_pin
from framehall.server.audit import record_audit_event
from framehall.users.models import User, UserRole

log = structlog.get_logger(__name__)

MAX_PROFILES_PER_ACCOUNT = 20
RESTRICTION_FIELDS = ("is_child", "max_age_rating")


class ProfileNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "profile_not_found", "No such profile.")


class OwnerNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "user_not_found", "No such account.")


class CannotManageOwnerError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "cannot_manage_user", "Your role cannot change this account.")


class ProfileNotAllowedError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "profile_not_allowed", "Child accounts select only child profiles.")


class PinRequiredError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "pin_required", "This profile needs its PIN.")


class InvalidPinError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "invalid_pin", "The PIN is not correct.")


class ProfileLockedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            423,
            "profile_locked",
            "Too many wrong PINs. Enter the account password to unlock this profile.",
        )


class ProfileNameTakenError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409, "profile_name_taken", "This account already has a profile by that name."
        )


class TooManyProfilesError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409, "too_many_profiles", f"An account has at most {MAX_PROFILES_PER_ACCOUNT} profiles."
        )


class LastProfileError(AppError):
    def __init__(self) -> None:
        super().__init__(409, "last_profile", "An account keeps at least one profile.")


class InvalidRestrictionError(AppError):
    def __init__(self, detail: str) -> None:
        super().__init__(422, "invalid_restriction", detail)


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(
    db: AsyncSession,
    action: str,
    actor: Principal | None,
    profile: Profile,
    origin: RequestOrigin | None,
    details: dict[str, Any] | None = None,
) -> None:
    record_audit_event(
        db,
        action,
        actor_user_id=actor.user_id if actor else profile.user_id,
        target_type="profile",
        target_id=profile.id,
        ip_address=origin.ip_address if origin else None,
        request_id=origin.request_id if origin else None,
        details={"user_id": str(profile.user_id), **(details or {})},
    )


async def list_profiles(db: AsyncSession, user_id: uuid.UUID) -> list[Profile]:
    statement = select(Profile).where(Profile.user_id == user_id).order_by(Profile.id)
    return list(await db.scalars(statement))


async def _owner(db: AsyncSession, user_id: uuid.UUID, *, for_update: bool = False) -> User:
    owner = await db.get(User, user_id, with_for_update=for_update or None)
    if owner is None:
        raise OwnerNotFoundError
    return owner


async def check_access(
    db: AsyncSession, principal: Principal, owner: User, *, restrict: bool = False
) -> None:
    """Raise unless ``principal`` may manage the profiles of ``owner``."""
    if principal.user_id != owner.id:
        if not has_permission(principal.role, Permission.PROFILES_RESTRICT):
            raise ProfileNotFoundError
        if not can_manage(principal.role, owner.role):
            raise CannotManageOwnerError
    elif restrict and not has_permission(principal.role, Permission.PROFILES_RESTRICT):
        raise PermissionDeniedError
    await ensure_no_child_profile(db, principal)


async def readable_owner(db: AsyncSession, principal: Principal, user_id: uuid.UUID) -> User:
    """The account whose profiles an administrator lists (own, or one it may manage)."""
    owner = await _owner(db, user_id)
    if principal.user_id != owner.id and not can_manage(principal.role, owner.role):
        raise CannotManageOwnerError
    return owner


async def _profile(
    db: AsyncSession, principal: Principal, profile_id: uuid.UUID, *, for_update: bool = False
) -> Profile:
    profile = await db.get(
        Profile, profile_id, with_for_update=for_update or None, populate_existing=for_update
    )
    if profile is None:
        raise ProfileNotFoundError
    if profile.user_id != principal.user_id and not has_permission(
        principal.role, Permission.PROFILES_RESTRICT
    ):
        raise ProfileNotFoundError
    return profile


def _check_restriction(owner: User, is_child: bool, max_age_rating: int | None) -> None:
    if owner.role == UserRole.CHILD and not is_child:
        msg = "Profiles of CHILD accounts are child profiles."
        raise InvalidRestrictionError(msg)
    if is_child and max_age_rating is None:
        msg = "A child profile needs a max_age_rating."
        raise InvalidRestrictionError(msg)


async def _flush_named(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if "uq_profiles_user_id_display_name" in str(exc.orig):
            raise ProfileNameTakenError from exc
        raise


async def create_profile(
    db: AsyncSession,
    principal: Principal,
    owner_id: uuid.UUID,
    *,
    display_name: str,
    language: str | None,
    is_child: bool | None,
    max_age_rating: int | None,
    origin: RequestOrigin,
) -> Profile:
    owner = await _owner(db, owner_id, for_update=True)  # serialises the profile count
    restricted = is_child is not None or max_age_rating is not None
    await check_access(db, principal, owner, restrict=restricted)
    if owner.role == UserRole.CHILD:
        is_child = True
        if max_age_rating is None:
            max_age_rating = CHILD_DEFAULT_MAX_AGE_RATING
    _check_restriction(owner, bool(is_child), max_age_rating)
    count = await db.scalar(
        select(func.count()).select_from(Profile).where(Profile.user_id == owner.id)
    )
    if (count or 0) >= MAX_PROFILES_PER_ACCOUNT:
        raise TooManyProfilesError
    profile = Profile(
        id=uuid7(),
        user_id=owner.id,
        display_name=display_name,
        language=language,
        is_child=bool(is_child),
        max_age_rating=max_age_rating,
    )
    db.add(profile)
    await _flush_named(db)
    _audit(
        db,
        "profile.created",
        principal,
        profile,
        origin,
        {"is_child": profile.is_child, "max_age_rating": profile.max_age_rating},
    )
    announce_profile_change(db, owner.id, profile.id, "created")
    await db.commit()
    return profile


async def update_profile(
    db: AsyncSession,
    principal: Principal,
    profile_id: uuid.UUID,
    *,
    changes: dict[str, Any],
    origin: RequestOrigin,
) -> Profile:
    profile = await _profile(db, principal, profile_id, for_update=True)
    owner = await _owner(db, profile.user_id)
    restricted = any(name in changes for name in RESTRICTION_FIELDS)
    await check_access(db, principal, owner, restrict=restricted)
    is_child = changes.get("is_child", profile.is_child)
    max_age_rating = changes.get("max_age_rating", profile.max_age_rating)
    _check_restriction(owner, bool(is_child), max_age_rating)

    renamed = {
        name: changes[name]
        for name in ("display_name", "language")
        if name in changes and changes[name] != getattr(profile, name)
    }
    restriction = {
        name: {"from": getattr(profile, name), "to": value}
        for name, value in (("is_child", is_child), ("max_age_rating", max_age_rating))
        if value != getattr(profile, name)
    }
    tightened = (is_child and not profile.is_child) or (
        max_age_rating is not None
        and (profile.max_age_rating is None or max_age_rating < profile.max_age_rating)
    )
    for name, value in renamed.items():
        setattr(profile, name, value)
    profile.is_child = bool(is_child)
    profile.max_age_rating = max_age_rating
    if tightened:
        # What is playing may be beyond the new limit (ST-5).
        await end_for_profile(db, profile.id)
    await _flush_named(db)
    if renamed:
        _audit(db, "profile.updated", principal, profile, origin, {"changed": sorted(renamed)})
    if restriction:
        _audit(db, "profile.restrictions.changed", principal, profile, origin, restriction)
    if renamed or restriction:
        announce_profile_change(db, owner.id, profile.id, "updated")
    await db.commit()
    return profile


async def delete_profile(
    db: AsyncSession, principal: Principal, profile_id: uuid.UUID, *, origin: RequestOrigin
) -> str | None:
    """Delete a profile; returns its picture's file for the caller to remove."""
    profile = await _profile(db, principal, profile_id)
    owner = await _owner(db, profile.user_id, for_update=True)
    await check_access(db, principal, owner)
    count = await db.scalar(
        select(func.count()).select_from(Profile).where(Profile.user_id == owner.id)
    )
    if (count or 0) <= 1:
        raise LastProfileError
    _audit(
        db, "profile.deleted", principal, profile, origin, {"display_name": profile.display_name}
    )
    announce_profile_change(db, owner.id, profile.id, "deleted")
    await end_for_profile(db, profile.id)
    avatar_file = profile.avatar_file
    await db.delete(profile)  # sessions using it lose their active profile (SET NULL)
    await db.commit()
    return avatar_file


async def readable_profile(
    db: AsyncSession, principal: Principal, profile_id: uuid.UUID
) -> Profile:
    """A profile whose picture ``principal`` may see: its own account's, or
    one of an account it may manage."""
    profile = await _profile(db, principal, profile_id)
    if profile.user_id != principal.user_id:
        await readable_owner(db, principal, profile.user_id)
    return profile


async def check_avatar_change(
    db: AsyncSession, principal: Principal, profile_id: uuid.UUID
) -> None:
    """Raise unless ``principal`` may change the profile's picture."""
    profile = await _profile(db, principal, profile_id)
    await check_access(db, principal, await _owner(db, profile.user_id))


async def set_avatar(
    db: AsyncSession,
    principal: Principal,
    profile_id: uuid.UUID,
    file_name: str | None,
    *,
    origin: RequestOrigin,
) -> tuple[Profile, str | None]:
    """Give a profile a new stored picture (``None`` removes it); returns the
    profile and the file it replaced, for the caller to remove."""
    profile = await _profile(db, principal, profile_id, for_update=True)
    owner = await _owner(db, profile.user_id)
    await check_access(db, principal, owner)
    replaced = profile.avatar_file
    if file_name is None and replaced is None:
        return profile, None
    profile.avatar_file = file_name
    profile.avatar_version += 1
    _audit(
        db,
        "profile.avatar.changed" if file_name else "profile.avatar.removed",
        principal,
        profile,
        origin,
    )
    announce_profile_change(db, owner.id, profile.id, "updated")
    await db.commit()
    return profile, replaced


async def set_pin(
    db: AsyncSession,
    limiter: RateLimiter,
    principal: Principal,
    profile_id: uuid.UUID,
    *,
    pin: str | None,
    pepper: bytes,
    origin: RequestOrigin,
) -> None:
    """Set (or with ``pin=None`` remove) the PIN of a profile; needs a recent password.

    A new PIN also lifts a PIN lock and clears the 24-hour failure count.
    """
    profile = await _profile(db, principal, profile_id)
    await check_access(db, principal, await _owner(db, profile.user_id))
    require_recent_password(principal.session)
    pin_hash = None
    if pin is not None:
        await db.commit()  # no pooled connection is held while Argon2 runs
        pin_hash = await hash_pin(pepper, pin)
    profile = await _profile(db, principal, profile_id, for_update=True)
    profile.pin_hash = pin_hash
    profile.pin_locked_at = None
    _audit(db, "profile.pin.set" if pin else "profile.pin.removed", principal, profile, origin)
    announce_profile_change(db, profile.user_id, profile.id, "pin_set" if pin else "pin_removed")
    await db.commit()
    await limiter.reset(PIN_FAILURES_PER_PROFILE, str(profile.id))


async def select_profile(
    db: AsyncSession,
    limiter: RateLimiter,
    principal: Principal,
    profile_id: uuid.UUID,
    *,
    pin: str | None,
    pepper: bytes,
    origin: RequestOrigin,
) -> Profile:
    """Make a profile of the caller's account the active profile of this session."""
    profile = await db.get(Profile, profile_id)
    if profile is None or profile.user_id != principal.user_id:
        raise ProfileNotFoundError
    if principal.role == UserRole.CHILD and not profile.is_child:
        raise ProfileNotAllowedError
    if profile.pin_hash is not None and principal.session.profile_id != profile.id:
        await _check_pin(db, limiter, principal, profile, pin, pepper, origin)
    if principal.session.profile_id != profile.id:
        # A child profile must not keep a stream opened under another profile (ST-5).
        await end_for_profile_switch(db, principal.session.id, profile.id)
    principal.session.profile_id = profile.id
    publish_after_commit(
        db,
        Event(
            PROFILE_SELECTED,
            {"profile_id": profile.id},
            Audience.for_sessions(principal.session.id),
        ),
    )
    await db.commit()
    return profile


async def _check_pin(
    db: AsyncSession,
    limiter: RateLimiter,
    principal: Principal,
    profile: Profile,
    pin: str | None,
    pepper: bytes,
    origin: RequestOrigin,
) -> None:
    """Verify a PIN under the RL-4 limits.

    Every attempt is counted, in the session and for the profile, *before*
    the PIN is verified, so parallel requests cannot all be verified before
    the first failure is counted. An attempt beyond either limit is refused
    unverified; a correct PIN takes its count back.
    """
    if profile.pin_locked_at is not None:
        raise ProfileLockedError
    if pin is None:
        raise PinRequiredError
    session_subject = f"{principal.session.id}:{profile.id}"
    profile_subject = str(profile.id)
    in_session, retry_after = await limiter.count(PIN_FAILURES_PER_SESSION, session_subject)
    in_day, _ = await limiter.count(PIN_FAILURES_PER_PROFILE, profile_subject)
    if in_day > PIN_FAILURES_PER_PROFILE.attempts:
        await _lock_profile(db, principal, profile, origin)
        await db.commit()
        raise ProfileLockedError
    if in_session > PIN_FAILURES_PER_SESSION.attempts:
        raise RateLimitedError(retry_after)

    stored = profile.pin_hash or ""
    await db.commit()  # no pooled connection is held while Argon2 runs
    if await verify_pin(pepper, stored, pin):
        await limiter.reset(PIN_FAILURES_PER_SESSION, session_subject)
        await limiter.release(PIN_FAILURES_PER_PROFILE, profile_subject)
        return
    if in_session == PIN_FAILURES_PER_SESSION.attempts:
        log.warning("profile_pin_locked", profile_id=str(profile.id), scope="session")
        _audit(db, "profile.pin.locked", principal, profile, origin, {"scope": "session"})
    if in_day >= PIN_FAILURES_PER_PROFILE.attempts:
        await _lock_profile(db, principal, profile, origin)
    await db.commit()
    raise InvalidPinError


async def _lock_profile(
    db: AsyncSession, principal: Principal, profile: Profile, origin: RequestOrigin
) -> None:
    """Lock the profile until the account password is entered (once; the caller commits)."""
    locked = await db.get(Profile, profile.id, with_for_update=True, populate_existing=True)
    if locked is None or locked.pin_locked_at is not None:
        return
    locked.pin_locked_at = _now()
    log.warning("profile_pin_locked", profile_id=str(profile.id), scope="account_password")
    _audit(db, "profile.pin.locked", principal, locked, origin, {"scope": "account_password"})
    announce_profile_change(db, locked.user_id, locked.id, "locked")
