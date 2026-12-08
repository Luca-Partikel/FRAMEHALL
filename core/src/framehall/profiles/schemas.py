"""Request and response bodies of the profile endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from framehall.profiles.models import (
    DISPLAY_NAME_MAX_LENGTH,
    LANGUAGE_MAX_LENGTH,
    LANGUAGE_PATTERN,
    MAX_AGE_RATING_LIMIT,
    Profile,
)
from framehall.profiles.pins import PIN_ENTRY_PATTERN, PIN_PATTERN

_DISPLAY_NAME = Field(min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)
_LANGUAGE = Field(
    default=None,
    max_length=LANGUAGE_MAX_LENGTH,
    pattern=LANGUAGE_PATTERN,
    description="BCP 47 language tag, for example `de` or `en-US`.",
)
_MAX_AGE_RATING = Field(
    default=None,
    ge=0,
    le=MAX_AGE_RATING_LIMIT,
    description=(
        "Highest minimum age (in years) of content the profile may see; null for no limit. "
        "Child profiles need one. Only administrators set it."
    ),
)
_IS_CHILD = Field(
    default=None,
    description=(
        "Child profiles see only rated content up to `max_age_rating`. "
        "Only administrators set it; profiles of CHILD accounts are always child profiles."
    ),
)
_PIN = Field(
    pattern=PIN_PATTERN,
    description="4 digits; not one digit repeated or a straight run such as 1234 (`422 weak_pin`).",
)


def avatar_url(profile: Profile) -> str | None:
    if profile.avatar_file is None:
        return None
    return f"/api/v1/profiles/{profile.id}/avatar?v={profile.avatar_version}"


class ProfileOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    display_name: str
    is_child: bool
    max_age_rating: int | None
    language: str | None
    has_pin: bool
    pin_locked: bool = Field(
        description="Locked after 10 wrong PINs in 24 hours, until the account password is entered."
    )
    active: bool = Field(description="True for the active profile of the requesting session.")
    avatar: str | None = Field(
        description="URL of the profile picture on this server (JPEG, 512 x 512), or null. "
        "Its `v` changes with the picture: cache by URL."
    )
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, profile: Profile, *, active_id: uuid.UUID | None) -> ProfileOut:
        return cls(
            id=profile.id,
            user_id=profile.user_id,
            display_name=profile.display_name,
            is_child=profile.is_child,
            max_age_rating=profile.max_age_rating,
            language=profile.language,
            has_pin=profile.pin_hash is not None,
            pin_locked=profile.pin_locked_at is not None,
            avatar=avatar_url(profile),
            active=profile.id == active_id,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )


class ProfileCreate(BaseModel):
    display_name: str = _DISPLAY_NAME
    language: str | None = _LANGUAGE
    is_child: bool | None = _IS_CHILD
    max_age_rating: int | None = _MAX_AGE_RATING


class ProfileUpdate(BaseModel):
    """Fields that are left out stay unchanged."""

    display_name: str | None = Field(default=None, min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)
    language: str | None = _LANGUAGE
    is_child: bool | None = _IS_CHILD
    max_age_rating: int | None = _MAX_AGE_RATING

    @model_validator(mode="after")
    def _no_null_for_required_fields(self) -> ProfileUpdate:
        for name in ("display_name", "is_child"):
            if name in self.model_fields_set and getattr(self, name) is None:
                msg = f"{name} cannot be null"
                raise ValueError(msg)
        return self


class PinBody(BaseModel):
    pin: str = _PIN


class SelectBody(BaseModel):
    pin: str | None = Field(
        default=None,
        pattern=PIN_ENTRY_PATTERN,
        description="Needed when the profile has a PIN and is not already active. 4 digits "
        "(PINs set before PINs became exactly 4 digits may have up to 8).",
    )
