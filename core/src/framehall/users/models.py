"""User accounts."""

from __future__ import annotations

import enum
import re
import unicodedata
from datetime import datetime

from sqlalchemy import CheckConstraint, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, Timestamps, UUIDPrimaryKey, text_enum

# Usernames are login identifiers: 3-32 characters, lowercase ASCII letters,
# digits, ".", "_" and "-", starting with a letter or digit. Display names with
# any characters live on profiles. Restricting the alphabet avoids look-alike
# problems; input is NFKC-normalised and case-folded before validation and
# lookup (``normalize_username``), so full-width or upper-case input finds "anna".
USERNAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{2,31}$"
USERNAME_MAX_LENGTH = 32
_USERNAME = re.compile(USERNAME_PATTERN)
USERNAME_RULE = (
    "must be 3-32 characters: letters, digits, '.', '_' or '-', starting with a letter or digit"
)


def normalize_username(value: str) -> str:
    """Canonical form of a username: NFKC, case-folded, surrounding spaces removed."""
    return unicodedata.normalize("NFKC", value).strip().casefold()


def validate_username(value: str) -> str:
    """Normalise ``value`` and check it against the username rule (``ValueError``)."""
    normalized = normalize_username(value)
    if not _USERNAME.fullmatch(normalized):
        raise ValueError(USERNAME_RULE)
    return normalized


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
    # Set when someone else chose the password (account creation by an
    # administrator, reset, recovery command): until the owner sets their own,
    # the account can only change its password, read itself and sign out.
    password_change_required: Mapped[bool] = mapped_column(default=False, server_default=false())

    @property
    def is_disabled(self) -> bool:
        return self.disabled_at is not None
