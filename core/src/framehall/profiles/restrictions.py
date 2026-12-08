"""The content restriction helper (AUTH_REQUIREMENTS AZ-5).

Every content query goes through one ``ContentRestriction``: lists, search,
details, artwork, collections, continue watching, playback and streaming,
event audiences and offline downloads. It comes from the session's active
profile:

- a child profile sees content rated up to its ``max_age_rating``; content
  without an age rating is hidden;
- another profile with a ``max_age_rating`` sees content up to that rating
  and unrated content;
- a profile without a limit sees everything;
- a session without an active profile gets ``409 profile_required`` if the
  account has any child profile (a CHILD account always has), so a device
  whose child profile was deleted is not left unrestricted; other accounts
  see everything until they pick a profile.

Usage::

    restriction = await restriction_for(db, principal)
    statement = select(MediaItem).where(restriction.where(MediaItem.age_rating))
    if not restriction.allows(item.age_rating): raise NotFound
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import QueryableAttribute

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.profiles.models import Profile
from framehall.users.models import UserRole


@dataclass(frozen=True)
class ContentRestriction:
    max_age_rating: int | None = None
    hide_unrated: bool = False

    @property
    def unrestricted(self) -> bool:
        return self.max_age_rating is None and not self.hide_unrated

    def allows(self, age_rating: int | None) -> bool:
        """Whether one item with ``age_rating`` (``None``: unrated) may be shown."""
        if age_rating is None:
            return not self.hide_unrated
        return self.max_age_rating is None or age_rating <= self.max_age_rating

    def where(
        self, age_rating: ColumnElement[Any] | QueryableAttribute[Any]
    ) -> ColumnElement[bool]:
        """SQL condition on an age rating column, for ``select(...).where(...)``."""
        conditions: list[ColumnElement[bool]] = []
        if self.max_age_rating is not None:
            within = age_rating <= self.max_age_rating
            conditions.append(within if self.hide_unrated else within | age_rating.is_(None))
        elif self.hide_unrated:
            conditions.append(age_rating.is_not(None))
        return and_(*conditions) if conditions else true()


UNRESTRICTED = ContentRestriction()
STRICTEST = ContentRestriction(max_age_rating=0, hide_unrated=True)


class ProfileRequiredError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409, "profile_required", "Select a profile first (POST /api/v1/profiles/{id}/select)."
        )


def restriction_of(profile: Profile, role: UserRole) -> ContentRestriction:
    if role == UserRole.CHILD and not profile.is_child:
        return STRICTEST  # cannot happen through the API; never lift a CHILD account's limit
    if profile.is_child:
        return ContentRestriction(max_age_rating=profile.max_age_rating, hide_unrated=True)
    return ContentRestriction(max_age_rating=profile.max_age_rating)


async def active_profile(db: AsyncSession, principal: Principal) -> Profile | None:
    profile_id = principal.session.profile_id
    if profile_id is None:
        return None
    profile = await db.get(Profile, profile_id)
    if profile is None or profile.user_id != principal.user_id:
        return None
    return profile


async def restriction_for(db: AsyncSession, principal: Principal) -> ContentRestriction:
    """The restriction of the caller's active profile, read fresh for each request.

    Raises ``ProfileRequiredError`` when no profile is active and the account
    has a child profile (AUTH_REQUIREMENTS AZ-5).
    """
    profile = await active_profile(db, principal)
    if profile is not None:
        return restriction_of(profile, principal.role)
    has_child_profile = await db.scalar(
        select(exists().where(Profile.user_id == principal.user_id, Profile.is_child.is_(True)))
    )
    if principal.role == UserRole.CHILD or has_child_profile:
        raise ProfileRequiredError
    return UNRESTRICTED
