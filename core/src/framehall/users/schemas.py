"""Request and response bodies of the user administration endpoints."""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from framehall.auth.passwords import PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH
from framehall.profiles.models import DISPLAY_NAME_MAX_LENGTH
from framehall.users.models import USERNAME_PATTERN, User, UserRole

_USERNAME = re.compile(USERNAME_PATTERN)


def normalize_username_field(value: str) -> str:
    normalized = value.strip().lower()
    if not _USERNAME.fullmatch(normalized):
        msg = (
            "must be 3-32 characters: letters, digits, '.', '_' or '-', "
            "starting with a letter or digit"
        )
        raise ValueError(msg)
    return normalized


class UserOut(BaseModel):
    id: uuid.UUID
    username: str
    role: UserRole
    disabled: bool
    disabled_at: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, user: User) -> UserOut:
        return cls(
            id=user.id,
            username=user.username,
            role=user.role,
            disabled=user.is_disabled,
            disabled_at=user.disabled_at,
            last_login_at=user.last_login_at,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )


class UserCreate(BaseModel):
    username: str = Field(
        min_length=3,
        max_length=32,
        description="3-32 characters: letters, digits, '.', '_', '-'; stored in lowercase.",
    )
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    role: UserRole = UserRole.USER
    display_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=DISPLAY_NAME_MAX_LENGTH,
        description="Name of the first profile; defaults to the username.",
    )

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str) -> str:
        return normalize_username_field(value)


class UserUpdate(BaseModel):
    """Fields that are left out stay unchanged."""

    role: UserRole | None = None
    disabled: bool | None = Field(
        default=None, description="Disabling signs out every session of the account."
    )
    password: str | None = Field(
        default=None,
        min_length=PASSWORD_MIN_LENGTH,
        max_length=PASSWORD_MAX_LENGTH,
        description="Set a new password; signs out every session of the account.",
    )
