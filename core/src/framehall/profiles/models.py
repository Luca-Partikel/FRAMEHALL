"""Profiles: the people or viewing contexts that share one account."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from framehall.db.base import Base, Timestamps, UUIDPrimaryKey
from framehall.users.models import User

DISPLAY_NAME_MAX_LENGTH = 50
# Minimum viewer age in years; covers FSK, PEGI, BBFC, MPA and similar systems.
MAX_AGE_RATING_LIMIT = 21
# Limit of a child profile nobody chose one for: only content rated for all ages.
CHILD_DEFAULT_MAX_AGE_RATING = 0
# BCP 47 language tag, e.g. "de", "en-US", "zh-Hant-TW".
LANGUAGE_PATTERN = r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$"
LANGUAGE_MAX_LENGTH = 35
# Profile pictures are stored re-encoded as JPEG under a random name
# (framehall.profiles.avatars).
AVATAR_FILE_PATTERN = r"^[0-9a-f]{32}\.jpg$"


class Profile(UUIDPrimaryKey, Timestamps, Base):
    """A profile of an account.

    ``max_age_rating`` is the highest minimum age (in years) of content the
    profile may see; ``NULL`` means unrestricted. Child profiles must have a
    limit. Enforcement happens in the service layer (ADR-0006).
    """

    __tablename__ = "profiles"
    __table_args__ = (
        UniqueConstraint("user_id", "display_name"),
        CheckConstraint(
            f"char_length(display_name) BETWEEN 1 AND {DISPLAY_NAME_MAX_LENGTH}",
            name="display_name_length",
        ),
        CheckConstraint(
            f"max_age_rating BETWEEN 0 AND {MAX_AGE_RATING_LIMIT}", name="max_age_rating_range"
        ),
        CheckConstraint("NOT is_child OR max_age_rating IS NOT NULL", name="child_age_rating"),
        CheckConstraint(f"language ~ '{LANGUAGE_PATTERN}'", name="language_format"),
        CheckConstraint("pin_hash LIKE '$argon2id$%'", name="pin_hash_argon2id"),
        CheckConstraint(f"avatar_file ~ '{AVATAR_FILE_PATTERN}'", name="avatar_file_format"),
        CheckConstraint("avatar_version >= 0", name="avatar_version_not_negative"),
    )

    # The unique constraint on (user_id, display_name) also indexes user_id.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(User.id, ondelete="CASCADE"))
    display_name: Mapped[str] = mapped_column(String(DISPLAY_NAME_MAX_LENGTH))
    is_child: Mapped[bool] = mapped_column(default=False, server_default=false())
    max_age_rating: Mapped[int | None] = mapped_column(SmallInteger)
    language: Mapped[str | None] = mapped_column(String(LANGUAGE_MAX_LENGTH))
    # Argon2id hash of HMAC-SHA256(pepper, PIN); NULL when the profile has no PIN.
    pin_hash: Mapped[str | None] = mapped_column(Text)
    # Set after 10 wrong PINs within 24 hours; cleared when the account
    # password is entered again (AUTH_REQUIREMENTS RL-4).
    pin_locked_at: Mapped[datetime | None]
    # The profile picture in <data>/metadata/avatars/; the version is part of
    # its URL and rises with every new picture, so clients may cache by URL.
    avatar_file: Mapped[str | None] = mapped_column(String(64), unique=True)
    avatar_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # Declared so the unit of work inserts the user before its profiles. "raise":
    # implicit lazy loads are errors under asyncio; load explicitly when needed.
    user: Mapped[User] = relationship(lazy="raise")
