"""Markers: time ranges in a media file that players can skip or act on."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, model_validator

DETECTOR_VERSION: Final = 1
"""Raised when detection changes enough that stored markers should be redone."""


class MarkerKind(StrEnum):
    INTRO = "intro"  # opening titles, theme song
    RECAP = "recap"  # "previously on"
    CREDITS = "credits"  # end credits; players offer "next episode" here
    PREVIEW = "preview"  # "next time on", after the credits


class MarkerSource(StrEnum):
    CHAPTERS = "chapters"  # named chapters in the file
    FINGERPRINT = "fingerprint"  # audio shared with other episodes of the season
    MANUAL = "manual"  # set by an administrator


class Marker(BaseModel):
    """One range. Times are seconds from the start of the file."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    kind: MarkerKind
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    source: MarkerSource
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _ordered(self) -> Marker:
        if self.end_seconds <= self.start_seconds:
            msg = "end_seconds must be after start_seconds"
            raise ValueError(msg)
        return self

    @property
    def duration_seconds(self) -> float:
        return self.end_seconds - self.start_seconds
