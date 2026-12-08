"""Playback sessions: one player playing one version of an item.

A session is created by ``POST /playback/sessions``. Its media URLs carry a
stream token in the path (``/api/v1/stream/{id}/{token}/...``); only the
token's SHA-256 is stored. The Media Engine's stream router and worker serve
and transcode on top of this table.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from framehall.auth.models import AuthSession
from framehall.db.base import Base, UUIDPrimaryKey, text_enum
from framehall.jobs.models import Job
from framehall.library.models import MediaItem, MediaVersion
from framehall.media import Delivery, PlaybackMode
from framehall.profiles.models import Profile
from framehall.users.models import User

TOKEN_HASH_BYTES = 32
OUTPUT_DIR_MAX_LENGTH = 255


class PlaybackState(enum.StrEnum):
    STARTING = "starting"  # HLS: waiting for the first FFmpeg run
    ACTIVE = "active"
    ENDED = "ended"


class EndedReason(enum.StrEnum):
    STOPPED = "stopped"
    IDLE = "idle"
    EXPIRED = "expired"
    SIGNED_OUT = "signed_out"
    PROFILE_CHANGED = "profile_changed"
    REPLACED = "replaced"
    FILE_CHANGED = "file_changed"
    FAILED = "failed"


class PlayerState(enum.StrEnum):
    PLAYING = "playing"
    PAUSED = "paused"
    BUFFERING = "buffering"


class PlaybackSession(UUIDPrimaryKey, Base):
    """One playback of one version, bound to a sign-in session and a profile."""

    __tablename__ = "playback_sessions"
    __table_args__ = (
        CheckConstraint(
            "(state = 'ended') = (ended_at IS NOT NULL AND ended_reason IS NOT NULL)",
            name="ended_fields",
        ),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        CheckConstraint(
            "output_dir IS NULL OR (output_dir ~ '^[A-Za-z0-9][A-Za-z0-9._-]*$'"
            f" AND char_length(output_dir) <= {OUTPUT_DIR_MAX_LENGTH})",
            name="output_dir_relative",
        ),
        CheckConstraint(f"octet_length(token_hash) = {TOKEN_HASH_BYTES}", name="token_hash_length"),
        CheckConstraint("start_seconds >= 0", name="start_not_negative"),
        CheckConstraint(
            "position_seconds IS NULL OR position_seconds >= 0", name="position_not_negative"
        ),
        CheckConstraint("jsonb_typeof(request) = 'object'", name="request_object"),
        CheckConstraint("jsonb_typeof(decision) = 'object'", name="decision_object"),
        CheckConstraint("(delivery = 'hls') = (plan IS NOT NULL)", name="plan_for_hls"),
        Index("ix_playback_sessions_state_mode", "state", "mode"),
        Index(
            "ix_playback_sessions_live_auth_session_id",
            "auth_session_id",
            postgresql_where=text("state <> 'ended'"),
        ),
        Index(
            "ix_playback_sessions_live_account_id",
            "account_id",
            postgresql_where=text("state <> 'ended'"),
        ),
        Index(
            "ix_playback_sessions_live_last_request_at",
            "last_request_at",
            postgresql_where=text("state <> 'ended'"),
        ),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(User.id, ondelete="CASCADE"))
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(Profile.id, ondelete="CASCADE"), index=True
    )
    auth_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(AuthSession.id, ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaItem.id, ondelete="CASCADE"), index=True
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaVersion.id, ondelete="CASCADE"), index=True
    )
    # Size and modification time of the file when the session started; a
    # change ends the session (``file_changed``) and is the ETag base.
    file_fingerprint: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    mode: Mapped[PlaybackMode] = mapped_column(text_enum(PlaybackMode, name="mode"))
    delivery: Mapped[Delivery] = mapped_column(text_enum(Delivery, name="delivery"))
    start_seconds: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    # The Media Engine's PlaybackRequest and PlaybackDecision as JSON.
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    decision: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # SegmentPlan, frozen at creation so the playlist never changes (HLS only).
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # VideoEncoder the worker chose (hardware or CPU); set by the worker.
    video_encoder: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # The current FFmpeg run, cancelled when the session ends.
    transcode_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Job.id, ondelete="SET NULL")
    )
    # Folder name inside the transcode cache; never an absolute path.
    output_dir: Mapped[str | None] = mapped_column(Text)
    state: Mapped[PlaybackState] = mapped_column(text_enum(PlaybackState, name="state"))
    ended_reason: Mapped[EndedReason | None] = mapped_column(
        text_enum(EndedReason, name="ended_reason")
    )
    # Stable ``media_*`` code when the session failed.
    error_code: Mapped[str | None] = mapped_column(String(64))
    position_seconds: Mapped[float | None] = mapped_column(Float)
    player_state: Mapped[PlayerState | None] = mapped_column(
        text_enum(PlayerState, name="player_state")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Written by progress reports and (at most every 30 s) by stream requests.
    last_request_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Absolute end: the duration plus 4 hours, at most 24 hours (ST-4).
    expires_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
