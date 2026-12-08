"""The content restriction helper (AZ-5) and how profiles map to it."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from sqlalchemy import SmallInteger, column, select, values
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.auth.dependencies import Principal
from framehall.auth.models import AuthSession
from framehall.db.ids import uuid7
from framehall.profiles.models import Profile
from framehall.profiles.restrictions import (
    CHILD_WITHOUT_PROFILE,
    UNRESTRICTED,
    ContentRestriction,
    restriction_for,
    restriction_of,
)
from framehall.users.models import User, UserRole

RATINGS: list[int | None] = [0, 6, 12, 16, 18, None]
CASES = [
    (UNRESTRICTED, {0, 6, 12, 16, 18, None}),
    (ContentRestriction(max_age_rating=12), {0, 6, 12, None}),
    (ContentRestriction(max_age_rating=12, hide_unrated=True), {0, 6, 12}),
    (ContentRestriction(hide_unrated=True), {0, 6, 12, 16, 18}),
    (CHILD_WITHOUT_PROFILE, {0}),
]


@pytest.mark.parametrize(("restriction", "visible"), CASES)
def test_allows(restriction: ContentRestriction, visible: set[int | None]) -> None:
    assert {rating for rating in RATINGS if restriction.allows(rating)} == visible
    assert restriction.unrestricted == (restriction == UNRESTRICTED)


@pytest.mark.parametrize(("restriction", "visible"), CASES)
async def test_the_sql_condition_matches_allows(
    db_session: AsyncSession, restriction: ContentRestriction, visible: set[int | None]
) -> None:
    ratings = values(column("rating", SmallInteger), name="ratings").data(
        [(rating,) for rating in RATINGS]
    )
    rows = await db_session.scalars(
        select(ratings.c.rating).where(restriction.where(ratings.c.rating))
    )
    assert set(rows) == visible


def _profile(*, is_child: bool = False, max_age_rating: int | None = None) -> Profile:
    return Profile(
        id=uuid7(),
        user_id=uuid7(),
        display_name="P",
        is_child=is_child,
        max_age_rating=max_age_rating,
    )


@pytest.mark.parametrize(
    ("profile", "role", "expected"),
    [
        (None, UserRole.USER, UNRESTRICTED),
        (None, UserRole.SUPERADMIN, UNRESTRICTED),
        (None, UserRole.CHILD, CHILD_WITHOUT_PROFILE),
        (_profile(), UserRole.USER, UNRESTRICTED),
        (_profile(max_age_rating=16), UserRole.USER, ContentRestriction(max_age_rating=16)),
        (
            _profile(is_child=True, max_age_rating=6),
            UserRole.USER,
            ContentRestriction(max_age_rating=6, hide_unrated=True),
        ),
        (
            _profile(is_child=True, max_age_rating=12),
            UserRole.CHILD,
            ContentRestriction(max_age_rating=12, hide_unrated=True),
        ),
    ],
)
def test_restriction_of_a_profile(
    profile: Profile | None, role: UserRole, expected: ContentRestriction
) -> None:
    assert restriction_of(profile, role) == expected


async def test_the_restriction_comes_from_the_sessions_own_profile(
    db_session: AsyncSession,
) -> None:
    anna = User(id=uuid7(), username="anna", role=UserRole.USER, password_hash="$argon2id$x")
    tom = User(id=uuid7(), username="tom", role=UserRole.CHILD, password_hash="$argon2id$x")
    db_session.add_all([anna, tom])
    await db_session.flush()
    kids = Profile(
        id=uuid7(), user_id=anna.id, display_name="Kids", is_child=True, max_age_rating=6
    )
    toms = Profile(id=uuid7(), user_id=tom.id, display_name="Tom", is_child=True, max_age_rating=0)
    db_session.add_all([kids, toms])
    await db_session.flush()

    def principal(user: User, profile_id: uuid.UUID | None) -> Principal:
        session = cast(Any, AuthSession(id=uuid7(), user_id=user.id, profile_id=profile_id))
        return Principal(user=user, session=session, via_cookie=False)

    assert await restriction_for(db_session, principal(anna, None)) == UNRESTRICTED
    assert await restriction_for(db_session, principal(anna, kids.id)) == ContentRestriction(
        max_age_rating=6, hide_unrated=True
    )
    # A profile id of another account never applies (nor lifts) a restriction.
    assert await restriction_for(db_session, principal(anna, toms.id)) == UNRESTRICTED
    assert await restriction_for(db_session, principal(tom, kids.id)) == CHILD_WITHOUT_PROFILE
    assert await restriction_for(db_session, principal(tom, uuid.uuid4())) == CHILD_WITHOUT_PROFILE
