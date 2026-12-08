"""The ``offline_downloads`` table: one row per download a profile keeps."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, Timestamps, UUIDPrimaryKey, text_enum
from framehall.library.models import MediaItem, MediaVersion
from framehall.profiles.models import Profile
from framehall.users.models import User

DEVICE_NAME_MAX_LENGTH = 100
ERROR_CODE_MAX_LENGTH = 64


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
        # A transcoded quality has the key of its copy (made by the transcode
        # worker, framehall.media.streaming.copy_jobs); the original has none.
        CheckConstraint("(quality = 'original') = (copy_key IS NULL)", name="copy_key_for_copies"),
        CheckConstraint("copy_key IS NULL OR copy_key ~ '^[0-9a-f]{32}$'", name="copy_key_format"),
        CheckConstraint(
            "copy_size_bytes IS NULL OR copy_size_bytes >= 0", name="copy_size_bytes_not_negative"
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_]{0,63}$'",
            name="error_code_format",
        ),
        Index("ix_offline_downloads_account_id_profile_id_id", "account_id", "profile_id", "id"),
        Index(
            "ix_offline_downloads_copy_key",
            "copy_key",
            postgresql_where=text("copy_key IS NOT NULL"),
        ),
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
    # Transcoded qualities: the copy's key, what the device plays (to ask for
    # the same copy again), and the copy's size and ETag once it is made.
    copy_key: Mapped[str | None] = mapped_column(String(32))
    copy_capabilities: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    copy_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    copy_etag: Mapped[str | None] = mapped_column(String(64))
    # Stream indexes of picture subtitles the copy leaves out.
    omitted_subtitles: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), default=list, server_default="{}"
    )
    # Why the copy failed (``failed`` only), as the transcode worker reports it.
    error_code: Mapped[str | None] = mapped_column(String(ERROR_CODE_MAX_LENGTH))
