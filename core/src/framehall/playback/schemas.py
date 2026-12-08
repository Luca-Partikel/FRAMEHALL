"""Request and response bodies of the playback session endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from framehall.media import (
    ClientCapabilities,
    Delivery,
    PlaybackDecision,
    PlaybackMode,
    PlaybackRequest,
    Reason,
)
from framehall.playback.models import PlayerState

MAX_POSITION_SECONDS = 1_000_000.0


class PlaybackSessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: uuid.UUID
    version_id: uuid.UUID | None = Field(
        default=None,
        description="A version of the item; without one the server picks the version that "
        "plays with the least work (Direct Play first), then the largest.",
    )
    start_seconds: float = Field(default=0.0, ge=0, le=MAX_POSITION_SECONDS)
    capabilities: ClientCapabilities | None = Field(
        default=None, description="What the player can play; without it a conservative baseline."
    )
    request: PlaybackRequest | None = Field(
        default=None, description="Audio and subtitle choice, quality limits."
    )
    replaces: uuid.UUID | None = Field(
        default=None,
        description="A playback session of this account to end first, for example when the "
        "audio track changes; it ends as `replaced`.",
    )


class SubtitleOut(BaseModel):
    index: int = Field(description="Stream index in the file")
    language: str | None
    name: str | None
    forced: bool
    format: str = Field(description="`webvtt`")
    url: str


class PlaybackSessionOut(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    version_id: uuid.UUID
    mode: PlaybackMode
    delivery: Delivery
    url: str = Field(
        description="Media URL with the stream token in its path. Never put it into the page "
        "URL, history or storage, and never show it."
    )
    subtitles: list[SubtitleOut]
    duration_seconds: float | None
    start_seconds: float
    reasons: list[Reason]
    decision: PlaybackDecision
    expires_at: datetime


class PlaybackProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position_seconds: float = Field(ge=0, le=MAX_POSITION_SECONDS)
    state: PlayerState
