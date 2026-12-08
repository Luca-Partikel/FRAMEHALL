"""Request and response bodies of ``/api/v1/downloads``."""

from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from framehall.media import ClientCapabilities
from framehall.offline.models import DEVICE_NAME_MAX_LENGTH, DownloadQuality, DownloadState

# Control, format, separator and private characters do not belong in a name
# that other screens show (the same rule as subtitle track names).
_REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cs"})


class DownloadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: uuid.UUID
    version_id: uuid.UUID | None = Field(
        default=None,
        description="A version of the item; without one the server picks the largest picture "
        "(the first part of a split movie).",
    )
    quality: DownloadQuality = Field(
        default=DownloadQuality.ORIGINAL,
        description="`original` is the library file itself. The transcoded qualities answer "
        "`501 not_implemented` until the server makes download copies.",
    )
    capabilities: ClientCapabilities | None = Field(
        default=None, description="What the device plays; used for transcoded qualities."
    )
    device_name: str | None = Field(
        default=None,
        max_length=DEVICE_NAME_MAX_LENGTH,
        description="Shown in the account's list of downloads, for example `Lucas iPhone`.",
    )

    @field_validator("device_name")
    @classmethod
    def _plain_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if any(unicodedata.category(char) in _REFUSED_CATEGORIES for char in value):
            msg = "the device name contains control or invisible characters"
            raise ValueError(msg)
        return " ".join(value.split()) or None


class DownloadSubtitle(BaseModel):
    index: int = Field(description="Stream index in the file")
    language: str | None
    url: str


class DownloadOut(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    version_id: uuid.UUID
    quality: DownloadQuality
    state: DownloadState
    progress: float | None = Field(description="0 to 1 while `preparing`, else `null`.")
    size_bytes: int = Field(description="Exact size of the file the URL serves.")
    etag: str = Field(description="The file's strong entity tag, as `ETag` sends it.")
    file_name: str
    content_type: str
    url: str = Field(
        description="The file; send the bearer header (no token in the URL). `Range` and "
        "`If-Range` resume an interrupted download."
    )
    subtitles: list[DownloadSubtitle] = Field(
        description="Separate subtitle files. Empty for `original`: its subtitle tracks are "
        "inside the file."
    )
    omitted_subtitles: list[int] = Field(
        description="Stream indexes of picture subtitles a transcoded copy leaves out."
    )
    device_name: str | None
    created_at: datetime
    expires_at: datetime | None = Field(
        description="When the server deletes a transcoded copy nobody requested; `null` for "
        "`original`."
    )
