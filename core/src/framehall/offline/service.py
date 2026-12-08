"""Offline downloads: creating, listing and serving them.

A download belongs to an account and one of its profiles: only that profile,
on any device signed in to the account, sees it and gets its file (a
download id of another account or profile is a ``404``). The content
restriction of the profile is checked when the download is created and on
every request. A signed-out device's requests fail with the sign-in, so its
downloads stop working.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final
from urllib.parse import quote

from sqlalchemy import ColumnElement, and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import DOWNLOAD_UPDATED
from framehall.library.items import NotPlayableError, require_profile, visible_item
from framehall.library.models import PLAYABLE_KINDS, LibraryRoot, MediaItem, MediaVersion
from framehall.media import media_content_type
from framehall.offline.models import DownloadQuality, DownloadState, OfflineDownload
from framehall.offline.schemas import DownloadCreate, DownloadOut
from framehall.playback.service import VersionNotFoundError
from framehall.profiles.restrictions import ContentRestriction

API_PREFIX: Final = "/api/v1/downloads"
MAX_DOWNLOADS_PER_PROFILE: Final = 500
# File responses open at once per account in this process; more get 429.
FILES_PER_ACCOUNT: Final = 4
BUSY_RETRY_AFTER_SECONDS: Final = 10
# ``last_requested_at`` is written at most this often.
TOUCH_INTERVAL: Final = timedelta(minutes=1)
_DISPOSITION_SAFE: Final = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,-_()[]+&!'"
)


class DownloadNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "download_not_found", "There is no such download.")


class DownloadFileMissingError(AppError):
    def __init__(self) -> None:
        super().__init__(
            404,
            "download_file_missing",
            "The file of this download cannot be read on the server right now.",
        )


class DownloadNotReadyError(AppError):
    def __init__(self, state: DownloadState) -> None:
        super().__init__(
            409,
            "download_not_ready",
            "The file of this download is not ready.",
            extensions={"state": state.value},
        )


class DownloadQualityNotImplementedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            501,
            "not_implemented",
            "This server makes no transcoded download copies yet. Download `original`.",
        )


class DownloadLimitError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "download_limit_reached",
            f"A profile keeps at most {MAX_DOWNLOADS_PER_PROFILE} downloads. Delete some first.",
        )


class DownloadsNotAllowedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            403,
            "downloads_not_allowed",
            "Downloads for offline use are turned off for your account on this server.",
        )


class DownloadBusyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            429,
            "download_busy",
            f"At most {FILES_PER_ACCOUNT} downloads of this account can run at once.",
            headers={"Retry-After": str(BUSY_RETRY_AFTER_SECONDS)},
        )


@dataclass(frozen=True, slots=True)
class DownloadFile:
    """What ``GET /downloads/{id}/file`` serves."""

    path: Path
    content_type: str
    disposition: str


def describe(download: OfflineDownload, version: MediaVersion) -> DownloadOut:
    """The download as the API shows it, with the version's current file."""
    return DownloadOut(
        id=download.id,
        item_id=download.item_id,
        version_id=download.version_id,
        quality=download.quality,
        state=download.state,
        progress=download.progress,
        size_bytes=version.size_bytes,
        etag=file_etag(version.size_bytes, version.mtime_ns),
        file_name=version.file_name,
        content_type=media_content_type(version.file_name),
        url=f"{API_PREFIX}/{download.id}/file",
        subtitles=[],
        omitted_subtitles=[],
        device_name=download.device_name,
        created_at=download.created_at,
        expires_at=download.expires_at,
    )


def file_etag(size: int, mtime_ns: int) -> str:
    """The strong ``ETag`` of a library file (as ``OpenMediaFile.etag`` makes it)."""
    return f'"{size:x}-{mtime_ns:x}"'


def content_disposition(file_name: str) -> str:
    """``attachment`` with an ASCII ``filename`` and the exact UTF-8 ``filename*`` (RFC 6266)."""
    plain = "".join(char if char in _DISPOSITION_SAFE else "_" for char in file_name).strip()
    plain = plain or "download"
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(file_name, safe='')}"


async def _version(db: AsyncSession, item: MediaItem, version_id: uuid.UUID | None) -> MediaVersion:
    if version_id is not None:
        version = await db.get(MediaVersion, version_id)
        if version is None or version.item_id != item.id:
            raise VersionNotFoundError
        return version
    version = await db.scalar(
        select(MediaVersion)
        .where(MediaVersion.item_id == item.id)
        .order_by(
            MediaVersion.part.nulls_first(),
            MediaVersion.height.desc().nulls_last(),
            MediaVersion.size_bytes.desc(),
            MediaVersion.id,
        )
        .limit(1)
    )
    if version is None:
        raise VersionNotFoundError
    return version


def _own(principal: Principal, profile_id: uuid.UUID) -> ColumnElement[bool]:
    return and_(
        OfflineDownload.account_id == principal.user_id, OfflineDownload.profile_id == profile_id
    )


async def create_download(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    body: DownloadCreate,
) -> tuple[OfflineDownload, MediaVersion, bool]:
    """Store a download (or find the same one of this device); whether it is new.
    The caller commits."""
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, body.item_id)
    if item.kind not in PLAYABLE_KINDS:
        raise NotPlayableError
    if body.quality != DownloadQuality.ORIGINAL:
        raise DownloadQualityNotImplementedError
    version = await _version(db, item, body.version_id)
    existing = await db.scalar(
        select(OfflineDownload).where(
            _own(principal, profile_id),
            OfflineDownload.version_id == version.id,
            OfflineDownload.quality == body.quality,
            OfflineDownload.device_name.is_not_distinct_from(body.device_name),
            OfflineDownload.state != DownloadState.EXPIRED,
        )
    )
    if existing is not None:
        return existing, version, False
    kept = await db.scalar(
        select(func.count()).select_from(OfflineDownload).where(_own(principal, profile_id))
    )
    if (kept or 0) >= MAX_DOWNLOADS_PER_PROFILE:
        raise DownloadLimitError
    download = OfflineDownload(
        account_id=principal.user_id,
        profile_id=profile_id,
        item_id=item.id,
        version_id=version.id,
        quality=body.quality,
        state=DownloadState.READY,
        device_name=body.device_name,
    )
    db.add(download)
    await db.flush()
    await db.refresh(download, ["created_at"])
    publish_after_commit(
        db,
        Event(
            DOWNLOAD_UPDATED,
            {"download_id": download.id, "state": download.state.value, "progress": None},
            Audience.for_profile(principal.user_id, profile_id, item.age_rating),
        ),
    )
    return download, version, True


async def list_downloads(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    *,
    after: uuid.UUID | None,
    limit: int,
) -> tuple[list[tuple[OfflineDownload, MediaVersion]], uuid.UUID | None]:
    """The active profile's downloads, newest first, of items it may still see."""
    profile_id = require_profile(principal)
    query = (
        select(OfflineDownload, MediaVersion)
        .join(MediaVersion, MediaVersion.id == OfflineDownload.version_id)
        .join(MediaItem, MediaItem.id == OfflineDownload.item_id)
        .where(_own(principal, profile_id), restriction.where(MediaItem.age_rating))
        .order_by(OfflineDownload.id.desc())
        .limit(limit + 1)
    )
    if after is not None:
        query = query.where(OfflineDownload.id < after)
    rows = [(download, version) for download, version in (await db.execute(query)).all()]
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, rows[-1][0].id if more and rows else None


async def own_download(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    download_id: uuid.UUID,
) -> tuple[OfflineDownload, MediaVersion]:
    """The download of the active profile, if it may still see the item; else ``404``."""
    profile_id = require_profile(principal)
    row = (
        await db.execute(
            select(OfflineDownload, MediaVersion, MediaItem.age_rating)
            .join(MediaVersion, MediaVersion.id == OfflineDownload.version_id)
            .join(MediaItem, MediaItem.id == OfflineDownload.item_id)
            .where(_own(principal, profile_id), OfflineDownload.id == download_id)
        )
    ).first()
    if row is None or not restriction.allows(row[2]):
        raise DownloadNotFoundError
    return row[0], row[1]


async def delete_download(db: AsyncSession, principal: Principal, download_id: uuid.UUID) -> None:
    """Forget a download of the active profile (whatever its item's rating). The caller commits."""
    profile_id = require_profile(principal)
    download = await db.scalar(
        select(OfflineDownload).where(
            _own(principal, profile_id), OfflineDownload.id == download_id
        )
    )
    if download is None:
        raise DownloadNotFoundError
    await db.delete(download)
    await db.flush()


async def download_file(
    db: AsyncSession,
    principal: Principal,
    restriction: ContentRestriction,
    download_id: uuid.UUID,
) -> DownloadFile:
    """Where the file of a ready download is, after every check. The caller commits."""
    download, version = await own_download(db, principal, restriction, download_id)
    if download.state != DownloadState.READY:
        raise DownloadNotReadyError(download.state)
    root = await db.get_one(LibraryRoot, version.root_id)
    now = datetime.now(UTC)
    if download.last_requested_at is None or now - download.last_requested_at >= TOUCH_INTERVAL:
        await db.execute(
            update(OfflineDownload)
            .where(OfflineDownload.id == download.id)
            .values(last_requested_at=now)
        )
    return DownloadFile(
        path=Path(root.path) / version.relative_path,
        content_type=media_content_type(version.file_name),
        disposition=content_disposition(version.file_name),
    )


class FileSlots:
    """File responses open per account in this process (``FILES_PER_ACCOUNT``)."""

    def __init__(self, limit: int = FILES_PER_ACCOUNT) -> None:
        self.limit = limit
        self._open: dict[uuid.UUID, int] = {}

    def take(self, account_id: uuid.UUID) -> Callable[[], None]:
        """Take a slot or raise :class:`DownloadBusyError`; returns its release (idempotent)."""
        count = self._open.get(account_id, 0)
        if count >= self.limit:
            raise DownloadBusyError
        self._open[account_id] = count + 1
        released = False

        def release() -> None:
            nonlocal released
            if released:
                return
            released = True
            left = self._open.get(account_id, 1) - 1
            if left > 0:
                self._open[account_id] = left
            else:
                self._open.pop(account_id, None)

        return release

    def open(self, account_id: uuid.UUID) -> int:
        return self._open.get(account_id, 0)
