"""Job types of the library module; their handlers are in ``framehall.library.scan``."""

from __future__ import annotations

import uuid
from datetime import timedelta

from pydantic import BaseModel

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
    unavailable_roots: int = 0


# One scan per library at a time (idempotency key ``library:<id>``). The media
# queue runs one job at a time by default, so scans do not compete for disks.
SCAN = JobType(
    "library.scan",
    ScanPayload,
    queue="media",
    max_attempts=3,
    timeout=timedelta(hours=12),
    retry_delay=timedelta(minutes=1),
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
)


def keyframes_idempotency_key(version_id: uuid.UUID, fingerprint: str) -> str:
    return f"keyframes:{version_id}:{fingerprint}"
