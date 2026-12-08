"""Profile changes that other modules trigger (auth on password entry, users on role change)."""

from __future__ import annotations

import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.auth.rate_limit import PIN_FAILURES_PER_PROFILE, RateLimiter
from framehall.db.base import IPAddress
from framehall.events import Audience, Event, publish_after_commit
from framehall.events.types import PROFILES_CHANGED
from framehall.profiles.models import CHILD_DEFAULT_MAX_AGE_RATING, Profile
from framehall.server.audit import record_audit_event


def announce_profile_change(
    db: AsyncSession, user_id: uuid.UUID, profile_id: uuid.UUID, change: str
) -> None:
    """``profiles.changed`` to the account's sockets once ``db`` commits.

    ``change`` is ``created``, ``updated``, ``deleted``, ``pin_set``,
    ``pin_removed``, ``locked`` or ``unlocked``. Sockets re-read their active
    profile before they deliver it, so a new restriction applies at once.
    """
    publish_after_commit(
        db,
        Event(
            PROFILES_CHANGED,
            {"user_id": user_id, "profile_id": profile_id, "change": change},
            Audience.for_users(user_id),
        ),
    )


async def unlock_profiles(
    db: AsyncSession,
    limiter: RateLimiter,
    user_id: uuid.UUID,
    *,
    ip_address: IPAddress | None = None,
    request_id: str | None = None,
) -> int:
    """Lift the PIN locks of an account once its password was entered (RL-4).

    The caller commits; the 24-hour failure counters are reset right away.
    """
    locked = list(
        await db.scalars(
            select(Profile.id).where(Profile.user_id == user_id, Profile.pin_locked_at.is_not(None))
        )
    )
    if not locked:
        return 0
    await db.execute(
        update(Profile)
        .where(Profile.id.in_(locked))
        .values(pin_locked_at=None)
        .execution_options(synchronize_session="fetch")
    )
    for profile_id in locked:
        await limiter.reset(PIN_FAILURES_PER_PROFILE, str(profile_id))
        record_audit_event(
            db,
            "profile.pin.unlocked",
            actor_user_id=user_id,
            target_type="profile",
            target_id=profile_id,
            ip_address=ip_address,
            request_id=request_id,
            details={"user_id": str(user_id), "via": "account_password"},
        )
        announce_profile_change(db, user_id, profile_id, "unlocked")
    return len(locked)


async def make_child_profiles(db: AsyncSession, user_id: uuid.UUID) -> int:
    """Make every profile of an account a child profile (AZ-4: CHILD accounts).

    Profiles without a limit get the strictest one. Returns how many changed.
    """
    statement = select(Profile).where(Profile.user_id == user_id, Profile.is_child.is_(False))
    changed = list(await db.scalars(statement.with_for_update()))
    for profile in changed:
        profile.is_child = True
        if profile.max_age_rating is None:
            profile.max_age_rating = CHILD_DEFAULT_MAX_AGE_RATING
        announce_profile_change(db, user_id, profile.id, "updated")
    return len(changed)
