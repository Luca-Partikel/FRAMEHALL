"""Request and response bodies of the setup and authentication endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from framehall.auth.models import DEVICE_NAME_MAX_LENGTH, AuthSession, ClientPlatform
from framehall.auth.passwords import PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH
from framehall.db.base import IPAddress
from framehall.profiles.models import DISPLAY_NAME_MAX_LENGTH
from framehall.users.models import User, UserRole, validate_username

DeviceName = Annotated[
    str,
    Field(min_length=1, max_length=DEVICE_NAME_MAX_LENGTH, examples=["Living room Apple TV"]),
]


class ClientDescription(BaseModel):
    """How a client names itself; shown in the session list."""

    device_name: DeviceName
    platform: ClientPlatform
    client_version: str | None = Field(default=None, max_length=50)
    use_cookies: bool = Field(
        default=False,
        description=(
            "Browser clients (Studio): deliver the tokens as HttpOnly cookies plus a CSRF "
            "cookie instead of in the response body."
        ),
    )

    @field_validator("device_name")
    @classmethod
    def _strip_device_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            msg = "must not be blank"
            raise ValueError(msg)
        return stripped


class SetupStatus(BaseModel):
    setup_required: bool


class SetupRequest(ClientDescription):
    setup_token: str = Field(min_length=1, max_length=200)
    username: str = Field(
        min_length=3,
        max_length=32,
        description="3-32 characters: letters, digits, '.', '_', '-'; stored in lowercase.",
    )
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    display_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=DISPLAY_NAME_MAX_LENGTH,
        description="Name of the first profile; defaults to the username.",
    )

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str) -> str:
        return validate_username(value)

    @field_validator("display_name")
    @classmethod
    def _strip_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            msg = "must not be blank"
            raise ValueError(msg)
        return stripped


class LoginRequest(ClientDescription):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class ReauthenticateRequest(BaseModel):
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class RefreshRequest(BaseModel):
    refresh_token: str | None = Field(
        default=None,
        max_length=200,
        description="Omit when the refresh token is in the cookie (browser clients).",
    )


class UserSummary(BaseModel):
    id: uuid.UUID
    username: str
    role: UserRole
    password_change_required: bool = Field(
        description=(
            "The password was set by someone else: until the user changes it with "
            "POST /api/v1/auth/password, other endpoints answer 403 password_change_required."
        )
    )

    @classmethod
    def of(cls, user: User) -> UserSummary:
        return cls(
            id=user.id,
            username=user.username,
            role=user.role,
            password_change_required=user.password_change_required,
        )


class SessionInfo(BaseModel):
    id: uuid.UUID
    device_name: str
    platform: ClientPlatform
    client_version: str | None
    ip_address: IPAddress | None
    profile_id: uuid.UUID | None
    created_at: datetime
    last_seen_at: datetime
    refresh_expires_at: datetime
    expires_at: datetime = Field(description="The session ends then, however often it refreshes.")
    current: bool = Field(description="True for the session that made this request.")

    @classmethod
    def of(cls, auth_session: AuthSession, *, current_id: uuid.UUID | None) -> SessionInfo:
        return cls(
            id=auth_session.id,
            device_name=auth_session.device_name,
            platform=auth_session.platform,
            client_version=auth_session.client_version,
            ip_address=auth_session.ip_address,
            profile_id=auth_session.profile_id,
            created_at=auth_session.created_at,
            last_seen_at=auth_session.last_seen_at,
            refresh_expires_at=auth_session.refresh_expires_at,
            expires_at=auth_session.expires_at,
            current=auth_session.id == current_id,
        )


class TokenResponse(BaseModel):
    """Issued tokens. With cookies the token fields are null and the cookies carry them."""

    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - the scheme name
    access_token: str | None
    access_expires_at: datetime
    refresh_token: str | None
    refresh_expires_at: datetime
    csrf_token: str | None = Field(
        description=(
            "Cookie sessions only: the value for the X-CSRF-Token header (also in the "
            "framehall_csrf cookie). Changes on every refresh."
        )
    )
    user: UserSummary
    session: SessionInfo


class MeResponse(BaseModel):
    user: UserSummary
    session: SessionInfo
