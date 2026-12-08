"""Authentication sessions (ADR-0006)."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, LargeBinary, String, func
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from framehall.db.base import Base, CreatedAt, IPAddress, Timestamps, UUIDPrimaryKey, text_enum
from framehall.profiles.models import Profile
from framehall.users.models import User

# Tokens are stored as SHA-256 digests only.
TOKEN_HASH_LENGTH = 32
DEVICE_NAME_MAX_LENGTH = 100


class ClientPlatform(enum.StrEnum):
    """The kind of client a session belongs to."""

    WEB = "web"
    IOS = "ios"
    IPADOS = "ipados"
    TVOS = "tvos"
    OTHER = "other"


class SessionRevocationReason(enum.StrEnum):
    """Why a session ended before its refresh token expired."""

    LOGOUT = "logout"
    REVOKED_BY_USER = "revoked_by_user"
    REVOKED_BY_ADMIN = "revoked_by_admin"
    REFRESH_TOKEN_REUSE = "refresh_token_reuse"  # noqa: S105 - a reason, not a secret
    PASSWORD_CHANGED = "password_changed"  # noqa: S105 - a reason, not a secret
    USER_DISABLED = "user_disabled"


class AuthSession(UUIDPrimaryKey, Timestamps, Base):
    """A signed-in device: one access token and one refresh token at a time.

    Every authenticated request looks the session up by
    ``access_token_hash``, so revocation is immediate. Refreshing replaces
    both hashes (rotation) and records the old refresh token hash in
    ``auth_rotated_refresh_tokens``. ``profile_id`` is the active profile, if
    one was selected; it must belong to ``user_id`` (checked by the profile
    service).
    """

    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint(
            f"octet_length(access_token_hash) = {TOKEN_HASH_LENGTH}",
            name="access_token_hash_length",
        ),
        CheckConstraint(
            f"octet_length(refresh_token_hash) = {TOKEN_HASH_LENGTH}",
            name="refresh_token_hash_length",
        ),
        CheckConstraint(
            f"char_length(device_name) BETWEEN 1 AND {DEVICE_NAME_MAX_LENGTH}",
            name="device_name_length",
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)", name="revoked_reason_present"
        ),
        CheckConstraint(
            f"octet_length(csrf_token_hash) = {TOKEN_HASH_LENGTH}", name="csrf_token_hash_length"
        ),
        CheckConstraint(
            "access_expires_at <= expires_at AND refresh_expires_at <= expires_at",
            name="tokens_within_lifetime",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(User.id, ondelete="CASCADE"), index=True)
    profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Profile.id, ondelete="SET NULL"), index=True
    )
    access_token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    access_expires_at: Mapped[datetime]
    refresh_token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    refresh_expires_at: Mapped[datetime]
    # Absolute end of the session, however often it is refreshed (AUTH SE-2).
    expires_at: Mapped[datetime]
    # When the account password was last entered in this session (sign-in,
    # password change, re-authentication); sensitive operations need it recent.
    password_verified_at: Mapped[datetime | None]
    # Set for sessions that use cookies (Studio): the CSRF header must match it.
    csrf_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    device_name: Mapped[str] = mapped_column(String(DEVICE_NAME_MAX_LENGTH))
    platform: Mapped[ClientPlatform] = mapped_column(text_enum(ClientPlatform, name="platform"))
    client_version: Mapped[str | None] = mapped_column(String(50))
    ip_address: Mapped[IPAddress | None] = mapped_column(INET)
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[SessionRevocationReason | None] = mapped_column(
        text_enum(SessionRevocationReason, name="revoked_reason")
    )

    # Many-to-one links for flush ordering and explicit loading; never lazy loaded.
    user: Mapped[User] = relationship(lazy="raise")
    profile: Mapped[Profile | None] = relationship(lazy="raise")

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None


class RotatedRefreshToken(UUIDPrimaryKey, CreatedAt, Base):
    """A refresh token that was already exchanged (``created_at`` = rotation time).

    Presenting one again means the token family leaked: the session is
    revoked (ADR-0006). Rows go with their session and are pruned once older
    than the refresh token lifetime.
    """

    __tablename__ = "auth_rotated_refresh_tokens"
    __table_args__ = (
        CheckConstraint(
            f"octet_length(token_hash) = {TOKEN_HASH_LENGTH}", name="token_hash_length"
        ),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(AuthSession.id, ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)

    session: Mapped[AuthSession] = relationship(lazy="raise")
