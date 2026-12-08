"""User accounts."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, Timestamps, UUIDPrimaryKey, text_enum

# Usernames are login identifiers: 3-32 characters, lowercase ASCII letters,
# digits, ".", "_" and "-", starting with a letter or digit. Display names with
# any characters live on profiles. Restricting the alphabet avoids look-alike
# and Unicode normalisation problems; the API lowercases input before lookup.
USERNAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{2,31}$"
USERNAME_MAX_LENGTH = 32


class UserRole(enum.StrEnum):
    """Account roles (ADR-0006), from most to least privileged."""

    SUPERADMIN = "superadmin"
    ADMIN = "admin"
    USER = "user"
    CHILD = "child"


class User(UUIDPrimaryKey, Timestamps, Base):
    """A FRAMEHALL account. Profiles, sessions and permissions hang off it."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(f"username ~ '{USERNAME_PATTERN}'", name="username_format"),
        CheckConstraint("password_hash LIKE '$argon2id$%'", name="password_hash_argon2id"),
    )

    username: Mapped[str] = mapped_column(String(USERNAME_MAX_LENGTH), unique=True)
    role: Mapped[UserRole] = mapped_column(text_enum(UserRole, name="role"))
    # Argon2id hash in PHC string format; never the password itself.
    password_hash: Mapped[str] = mapped_column(Text)
    disabled_at: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]

    @property
    def is_disabled(self) -> bool:
        return self.disabled_at is not None
