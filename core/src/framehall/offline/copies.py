"""Downloads in transcoded qualities: Backend's side of the copies.

The transcode worker makes the copies (:mod:`framehall.media.streaming.copy_jobs`);
downloads of the same file, quality and plan share one copy by its key. The
worker tells this module how a copy goes through :class:`DownloadCopyReporter`
(registered on import, which ``load_job_types`` does in every process), and
every download that changes is announced with ``download.updated``.

A copy stays on the server while a download that is ``preparing`` or
``ready`` and not past ``expires_at`` uses it: 7 days after it was made or
last requested (contract section 5). The hourly sweep removes the others.
"""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Collection, Sequence
from datetime import timedelta
from typing import Any, Final

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import DOWNLOAD_UPDATED
from framehall.jobs.models import ACTIVE_STATES, Job
from framehall.library.models import MediaItem
from framehall.media.streaming.copy_jobs import COPIES_LOCK, COPY, set_copy_reporter
from framehall.offline.models import DownloadState, OfflineDownload

# A copy nobody requested for this long is removed (contract section 5).
COPY_KEEP: Final = timedelta(days=7)
# Progress is stored and announced in steps of 1 %.
PROGRESS_DIGITS: Final = 2
# The worker's failure codes are shown to clients; anything else becomes this.
FALLBACK_FAILURE: Final = "copy_failed"
_FAILURE_CODE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")


def announce(
    db: AsyncSession,
    *,
    download_id: uuid.UUID,
    account_id: uuid.UUID,
    profile_id: uuid.UUID,
    state: DownloadState,
    progress: float | None,
    age_rating: int | None,
) -> None:
    """``download.updated`` to the profile's sockets once ``db`` commits."""
    publish_after_commit(
        db,
        Event(
            DOWNLOAD_UPDATED,
            {"download_id": download_id, "state": state.value, "progress": progress},
            Audience.for_profile(account_id, profile_id, age_rating),
        ),
    )


def in_use() -> ColumnElement[bool]:
    """Downloads that keep their copy: preparing, or ready and not expired."""
    return and_(
        OfflineDownload.state.in_((DownloadState.PREPARING, DownloadState.READY)),
        or_(OfflineDownload.expires_at.is_(None), OfflineDownload.expires_at > func.now()),
    )


async def _lock(db: AsyncSession) -> None:
    """The lock ``request_download_copy`` holds until its caller commits.

    A copy's end is reported under it, so a download created while the copy
    was being finished either finds the copy or is updated with the others.
    """
    await db.execute(select(func.pg_advisory_xact_lock(COPIES_LOCK)))


async def _update_preparing(
    db: AsyncSession,
    key: str,
    values: dict[str, Any],
    *extra: ColumnElement[bool],
) -> int:
    """Update the ``preparing`` downloads of a copy and announce each; how many."""
    statement = (
        update(OfflineDownload)
        .where(
            OfflineDownload.copy_key == key,
            OfflineDownload.state == DownloadState.PREPARING,
            OfflineDownload.item_id == MediaItem.id,
            *extra,
        )
        .values(**values)
        .returning(
            OfflineDownload.id,
            OfflineDownload.account_id,
            OfflineDownload.profile_id,
            OfflineDownload.state,
            OfflineDownload.progress,
            MediaItem.age_rating,
        )
        .execution_options(synchronize_session=False)
    )
    rows = (await db.execute(statement)).all()
    for download_id, account_id, profile_id, state, progress, age_rating in rows:
        announce(
            db,
            download_id=download_id,
            account_id=account_id,
            profile_id=profile_id,
            state=state,
            progress=progress,
            age_rating=age_rating,
        )
    return len(rows)


async def copy_ready(db: AsyncSession, key: str, *, size_bytes: int, etag: str) -> int:
    await _lock(db)
    return await _update_preparing(
        db,
        key,
        {
            "state": DownloadState.READY,
            "progress": None,
            "copy_size_bytes": size_bytes,
            "copy_etag": etag,
            "error_code": None,
            "expires_at": func.now() + COPY_KEEP,
        },
    )


async def copy_failed(db: AsyncSession, key: str, code: str) -> int:
    await _lock(db)
    shown = code if _FAILURE_CODE.fullmatch(code) else FALLBACK_FAILURE
    return await _update_preparing(
        db, key, {"state": DownloadState.FAILED, "progress": None, "error_code": shown}
    )


async def copy_progress(db: AsyncSession, key: str, fraction: float) -> int:
    if not math.isfinite(fraction):
        return 0
    value = round(min(max(fraction, 0.0), 1.0), PROGRESS_DIGITS)
    return await _update_preparing(
        db, key, {"progress": value}, OfflineDownload.progress.is_distinct_from(value)
    )


async def copy_jobs_active(db: AsyncSession, keys: Sequence[str]) -> set[str]:
    """Which of these copies a ``media.download`` job is queued or running for."""
    if not keys:
        return set()
    idempotency = {f"download:{key}": key for key in keys}
    found = await db.scalars(
        select(Job.idempotency_key).where(
            Job.type == COPY.name,
            Job.idempotency_key.in_(idempotency),
            Job.state.in_(ACTIVE_STATES),
        )
    )
    return {idempotency[name] for name in found if name is not None}


class DownloadCopyReporter:
    """What the transcode worker calls (``CopyReporter``); it commits after each call."""

    async def wanted(self, db: AsyncSession, key: str) -> bool:
        return bool(
            await db.scalar(select(exists().where(OfflineDownload.copy_key == key, in_use())))
        )

    async def wanted_keys(self, db: AsyncSession) -> Collection[str]:
        keys = await db.scalars(
            select(OfflineDownload.copy_key)
            .where(OfflineDownload.copy_key.is_not(None), in_use())
            .distinct()
        )
        return {key for key in keys if key is not None}

    async def progress(self, db: AsyncSession, key: str, fraction: float) -> None:
        await copy_progress(db, key, fraction)

    async def ready(self, db: AsyncSession, key: str, *, size_bytes: int, etag: str) -> None:
        await copy_ready(db, key, size_bytes=size_bytes, etag=etag)

    async def failed(self, db: AsyncSession, key: str, code: str) -> None:
        await copy_failed(db, key, code)


set_copy_reporter(DownloadCopyReporter())
