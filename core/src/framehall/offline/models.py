"""The ``offline_downloads`` table: one row per download a profile keeps."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, Timestamps, UUIDPrimaryKey, text_enum
from framehall.library.models import MediaItem, MediaVersion
from framehall.profiles.models import Profile
from framehall.users.models import User

DEVICE_NAME_MAX_LENGTH = 100


class DownloadQuality(enum.StrEnum):
    ORIGINAL = "original"
    HIGH = "high"  # 1080p
    MEDIUM = "medium"  # 720p
    LOW = "low"  # 480p
    COMPATIBLE = "compatible"  # H.264 High for older devices and AirPlay


class DownloadState(enum.StrEnum):
    PREPARING = "preparing"
    READY = "ready"
    FAILED = "failed"
    EXPIRED = "expired"


class OfflineDownload(UUIDPrimaryKey, Timestamps, Base):
    """A download of one version of an item by one profile of an account."""

    __tablename__ = "offline_downloads"
    __table_args__ = (
        CheckConstraint(
            "progress IS NULL OR (progress >= 0 AND progress <= 1)", name="progress_fraction"
        ),
        CheckConstraint(
            f"device_name IS NULL OR char_length(device_name) BETWEEN 1 AND "
            f"{DEVICE_NAME_MAX_LENGTH}",
            name="device_name_length",
        ),
        Index("ix_offline_downloads_account_id_profile_id_id", "account_id", "profile_id", "id"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(User.id, ondelete="CASCADE"))
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(Profile.id, ondelete="CASCADE"), index=True
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaItem.id, ondelete="CASCADE"), index=True
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaVersion.id, ondelete="CASCADE"), index=True
    )
    quality: Mapped[DownloadQuality] = mapped_column(text_enum(DownloadQuality, name="quality"))
    state: Mapped[DownloadState] = mapped_column(text_enum(DownloadState, name="state"))
    progress: Mapped[float | None]
    device_name: Mapped[str | None] = mapped_column(String(DEVICE_NAME_MAX_LENGTH))
    # When a transcoded copy is deleted for lack of requests; None for originals.
    expires_at: Mapped[datetime | None]
    last_requested_at: Mapped[datetime | None]
