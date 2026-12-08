"""Keyframe times of versions, read by the ``library.keyframes`` job.

Copied (remuxed) HLS cuts segments at keyframes, so a copy session needs the
keyframes of exactly the file it plays: a stored list is valid only while
its ``file_fingerprint`` equals the version's.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.jobs.models import Job, JobState
from framehall.jobs.service import enqueue
from framehall.jobs.types import JobContext, JobError
from framehall.library.jobs import (
    KEYFRAMES,
    KeyframesPayload,
    KeyframesResult,
    keyframes_idempotency_key,
)
from framehall.library.models import LibraryRoot, MediaVersion, MediaVersionKeyframes
from framehall.library.roots import is_within, media_roots
from framehall.media import (
    KeyframeIndex,
    MediaAnalysis,
    MediaError,
    file_fingerprint,
    read_keyframes,
)


def primary_video_index(version: MediaVersion) -> int | None:
    if version.analysis is None:
        return None
    video = MediaAnalysis.model_validate(version.analysis).primary_video
    return video.index if video is not None else None


async def schedule_keyframes(db: AsyncSession, version: MediaVersion) -> None:
    """Queue reading the keyframes of a version with video, unless they are stored.

    Stored keyframes of an earlier file are deleted at once. The caller commits.
    """
    stored = await db.get(MediaVersionKeyframes, version.id)
    if stored is not None and stored.file_fingerprint == version.fingerprint:
        return
    if stored is not None:
        await db.execute(
            delete(MediaVersionKeyframes).where(MediaVersionKeyframes.version_id == version.id)
        )
    if primary_video_index(version) is None:
        return
    await enqueue(
        db,
        KEYFRAMES,
        KeyframesPayload(version_id=version.id, file_fingerprint=version.fingerprint),
        idempotency_key=keyframes_idempotency_key(version.id, version.fingerprint),
    )


async def keyframes_failed(db: AsyncSession, version: MediaVersion) -> bool:
    """Whether the last read of the keyframes of the version's current file failed.

    Until the file changes or a scan queues a new read, playback answers that
    instead of queuing another full read of the file (Security PB-3). Failed
    jobs are deleted after their retention time, which then allows one more
    attempt.
    """
    last = await db.scalar(
        select(Job)
        .where(
            Job.type == KEYFRAMES.name,
            Job.idempotency_key == keyframes_idempotency_key(version.id, version.fingerprint),
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )
    if last is None:
        return False
    if last.state == JobState.FAILED:
        return True
    # The root lies outside the media folders: another read finds the same.
    return last.state == JobState.SUCCEEDED and (last.result or {}).get("skipped") == (
        "root_unavailable"
    )


async def stored_keyframes(db: AsyncSession, version: MediaVersion) -> KeyframeIndex | None:
    """The keyframes of the version's current file, if they were read."""
    stored = await db.get(MediaVersionKeyframes, version.id)
    if stored is None or stored.file_fingerprint != version.fingerprint:
        return None
    return KeyframeIndex(
        stream_index=stored.stream_index,
        times=tuple(stored.times),
        stream_starts={int(index): start for index, start in stored.stream_starts.items()},
        source=stored.source,
    )


def _current_fingerprint(path: Path) -> str | None:
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    return file_fingerprint(info.st_size, info.st_mtime_ns)


@KEYFRAMES.handler
async def read_version_keyframes(payload: KeyframesPayload, context: JobContext) -> KeyframesResult:
    async with context.sessions() as db:
        version = await db.get(MediaVersion, payload.version_id)
        if version is None:
            return KeyframesResult(skipped="version_gone")
        if version.fingerprint != payload.file_fingerprint:
            return KeyframesResult(skipped="file_changed")
        stream_index = primary_video_index(version)
        if stream_index is None:
            return KeyframesResult(
                skipped="not_analyzed" if version.analysis is None else "no_video"
            )
        if await stored_keyframes(db, version) is not None:
            return KeyframesResult(skipped="already_stored")
        root = await db.get_one(LibraryRoot, version.root_id)
        root_path = Path(root.path)
        path = root_path / version.relative_path

    # No database connection is held while FFprobe reads the file.
    allowed = await asyncio.to_thread(media_roots, context.settings)
    if not any(is_within(root_path, folder) for folder in allowed):
        return KeyframesResult(skipped="root_unavailable")
    try:
        index = await read_keyframes(path, stream_index, allowed_roots=[root_path])
    except MediaError as exc:
        raise JobError("The keyframes of this file could not be read.", code=exc.code) from exc
    if await asyncio.to_thread(_current_fingerprint, path) != payload.file_fingerprint:
        return KeyframesResult(skipped="file_changed")  # replaced while it was read

    async with context.sessions() as db:
        version = await db.get(MediaVersion, payload.version_id, with_for_update=True)
        if version is None or version.fingerprint != payload.file_fingerprint:
            return KeyframesResult(skipped="file_changed")
        await db.execute(
            delete(MediaVersionKeyframes).where(MediaVersionKeyframes.version_id == version.id)
        )
        db.add(
            MediaVersionKeyframes(
                version_id=version.id,
                stream_index=index.stream_index,
                file_fingerprint=payload.file_fingerprint,
                times=list(index.times),
                stream_starts={str(key): start for key, start in index.stream_starts.items()},
                source=index.source,
            )
        )
        await db.commit()
    return KeyframesResult(stored=True, keyframes=len(index.times), source=index.source.value)
