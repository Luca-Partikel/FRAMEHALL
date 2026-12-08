"""Job types of the library module; their handlers are in ``framehall.library.scan``."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, Field

from framehall.jobs.types import JobType


class ScanPayload(BaseModel):
    library_id: uuid.UUID
    # Analyse every file again, not only new and changed ones.
    full: bool = False


class ScanResult(BaseModel):
    files: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    failed: int = 0
    skipped: int = 0
    # Roots that could not be read (missing, not a folder, a link, outside
    # the media folders), roots found empty whose entries were kept, and
    # marked empty roots whose entries were removed.
    unavailable_roots: int = 0
    empty_roots: int = 0
    emptied_roots: int = 0
    # Images next to the files (framehall.library.local_artwork).
    artwork_stored: int = 0
    artwork_removed: int = 0


# One scan per library at a time (idempotency key ``library:<id>``). The media
# queue runs one job at a time by default, so scans do not compete for disks.
SCAN = JobType(
    "library.scan",
    ScanPayload,
    queue="media",
    max_attempts=3,
    timeout=timedelta(hours=12),
    retry_delay=timedelta(minutes=1),
    cancellable=True,
)


def scan_idempotency_key(library_id: uuid.UUID) -> str:
    return f"library:{library_id}"


class KeyframesPayload(BaseModel):
    version_id: uuid.UUID
    # The version's fingerprint when the job was queued; a changed file skips it.
    file_fingerprint: str


class KeyframesResult(BaseModel):
    stored: bool = False
    keyframes: int = 0
    source: str | None = None
    # Why nothing was read: version_gone, file_changed, not_analyzed, no_video,
    # root_unavailable or already_stored.
    skipped: str | None = None


# Keyframe times of a version's video, for copied (remuxed) HLS. After the
# analysis, on the media queue: the container index takes seconds, a file
# without one is read packet by packet (minutes on a network share).
KEYFRAMES = JobType(
    "library.keyframes",
    KeyframesPayload,
    queue="media",
    max_attempts=2,
    timeout=timedelta(minutes=30),
    retry_delay=timedelta(minutes=1),
    # Also queued when someone starts playing a file whose keyframes are missing.
    personal=True,
)


def keyframes_idempotency_key(version_id: uuid.UUID, fingerprint: str) -> str:
    return f"keyframes:{version_id}:{fingerprint}"


class ManualMatch(BaseModel):
    """An administrator's choice of provider entry for one movie or show."""

    provider: Literal["tmdb", "tvmaze"]
    provider_id: str = Field(pattern=r"^[0-9]{1,12}$")


class MetadataPayload(BaseModel):
    library_id: uuid.UUID
    # One movie or show; otherwise every item of the library that needs it.
    item_id: uuid.UUID | None = None
    # Fetch the details of matched items again (new artwork, cast, ratings).
    refresh: bool = False
    match: ManualMatch | None = None


class MetadataResult(BaseModel):
    identified: int = 0
    matched: int = 0
    needs_confirmation: int = 0
    unmatched: int = 0
    refreshed: int = 0
    images: int = 0
    # Why nothing ran: no_providers.
    skipped: str | None = None


# Identify movies and shows at TMDB and TVmaze and keep their details and
# artwork (framehall.library.matching). The metadata queue runs in the one
# worker that may reach the providers; provider limits make it slow, so one
# unfinished job per kind of request at a time (metadata_idempotency_key).
METADATA = JobType(
    "library.metadata",
    MetadataPayload,
    queue="metadata",
    max_attempts=4,
    timeout=timedelta(hours=12),
    retry_delay=timedelta(minutes=10),
    max_retry_delay=timedelta(hours=2),
    cancellable=True,
)


def metadata_idempotency_key(payload: MetadataPayload) -> str:
    """One unfinished job per request kind: after a scan, a refresh, or a manual match."""
    if payload.item_id is None:
        prefix = "metadata-refresh" if payload.refresh else "metadata"
        return f"{prefix}:{payload.library_id}"
    prefix = "metadata-match" if payload.match is not None else "metadata-item"
    return f"{prefix}:{payload.item_id}"
