"""Offline downloads: creating, listing and serving them.

A download belongs to an account and one of its profiles: only that profile,
on any device signed in to the account, sees it and gets its file (a
download id of another account or profile is a ``404``). The content
restriction of the profile is checked when the download is created and on
every request. A signed-out device's requests fail with the sign-in, so its
downloads stop working.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath
from typing import Final
from urllib.parse import quote

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.config import Settings
from framehall.library.items import NotPlayableError, require_profile, visible_item
from framehall.library.models import PLAYABLE_KINDS, LibraryRoot, MediaItem, MediaVersion
from framehall.media import ClientCapabilities, media_content_type
from framehall.media.copies import CopyNotPossibleError, CopyQuality
from framehall.media.streaming.copy_cache import find_copy
from framehall.media.streaming.copy_jobs import (
    CopiesBusyError,
    CopyFailedError,
    CopyRequest,
    request_download_copy,
)
from framehall.media.streaming.streams import transcode_root
from framehall.offline import copies
from framehall.offline.models import DownloadQuality, DownloadState, OfflineDownload
from framehall.offline.schemas import DownloadCreate, DownloadOut
from framehall.playback.service import VersionNotFoundError
from framehall.profiles.restrictions import ContentRestriction

API_PREFIX: Final = "/api/v1/downloads"
MAX_DOWNLOADS_PER_PROFILE: Final = 500
# File responses open at once per account in this process; more get 429.
FILES_PER_ACCOUNT: Final = 4
BUSY_RETRY_AFTER_SECONDS: Final = 10
COPIES_BUSY_RETRY_AFTER_SECONDS: Final = 300
COPY_CONTENT_TYPE: Final = "video/mp4"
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


class DownloadCopyNotPossibleError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "copy_not_possible",
            "No copy of this file can be made for this device: the file is not analysed yet, "
            "or the device plays neither HEVC nor H.264. Download `original`.",
        )


class DownloadCopyFailedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "copy_failed",
            "The copy of this file in this quality failed within the last hour. "
            "Try again later or download another quality.",
        )


class DownloadCopiesBusyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            429,
            "copies_busy",
            "The server is making as many download copies as it allows. Try again later.",
            headers={"Retry-After": str(COPIES_BUSY_RETRY_AFTER_SECONDS)},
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
    """What ``GET /downloads/{id}/file`` serves: a library file, or a copy by its key."""

    path: Path | None
    copy_key: str | None
    content_type: str
    disposition: str


def state_now(download: OfflineDownload, now: datetime | None = None) -> DownloadState:
    """The state, with a copy past ``expires_at`` shown as ``expired``."""
    if (
        download.state == DownloadState.READY
        and download.expires_at is not None
        and download.expires_at <= (now or datetime.now(UTC))
    ):
        return DownloadState.EXPIRED
    return download.state


def copy_file_name(file_name: str) -> str:
    """The name of a copy: the library file's name with ``.mp4``."""
    return f"{PurePath(file_name).stem or 'download'}.mp4"


def describe(download: OfflineDownload, version: MediaVersion) -> DownloadOut:
    """The download as the API shows it: the version's current file, or the copy."""
    state = state_now(download)
    if download.copy_key is None:
        size_bytes: int | None = version.size_bytes
        etag: str | None = file_etag(version.size_bytes, version.mtime_ns)
        file_name = version.file_name
        content_type = media_content_type(version.file_name)
    else:
        size_bytes = download.copy_size_bytes
        etag = download.copy_etag
        file_name = copy_file_name(version.file_name)
        content_type = COPY_CONTENT_TYPE
    return DownloadOut(
        id=download.id,
        item_id=download.item_id,
        version_id=download.version_id,
        quality=download.quality,
        state=state,
        progress=download.progress if state == DownloadState.PREPARING else None,
        size_bytes=size_bytes,
        etag=etag,
        file_name=file_name,
        content_type=content_type,
        url=f"{API_PREFIX}/{download.id}/file",
        subtitles=[],
        omitted_subtitles=list(download.omitted_subtitles or ()),
        error_code=download.error_code if state == DownloadState.FAILED else None,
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
    settings: Settings,
    principal: Principal,
    restriction: ContentRestriction,
    body: DownloadCreate,
) -> tuple[OfflineDownload, MediaVersion, bool]:
    """Store a download (or find the same one of this device); whether it is new.

    A transcoded quality asks the transcode worker for its copy, or takes
    the copy that exists; the same download again after its copy failed
    asks again. The caller commits, then wakes the workers.
    """
    profile_id = require_profile(principal)
    item = await visible_item(db, restriction, body.item_id)
    if item.kind not in PLAYABLE_KINDS:
        raise NotPlayableError
    version = await _version(db, item, body.version_id)
    existing = await db.scalar(
        select(OfflineDownload).where(
            _own(principal, profile_id),
            OfflineDownload.version_id == version.id,
            OfflineDownload.quality == body.quality,
            OfflineDownload.device_name.is_not_distinct_from(body.device_name),
            OfflineDownload.state != DownloadState.EXPIRED,
            or_(OfflineDownload.expires_at.is_(None), OfflineDownload.expires_at > func.now()),
        )
    )
    if existing is not None:
        if existing.state == DownloadState.FAILED and existing.copy_key is not None:
            await _ask_for_copy(db, settings, existing, version, body.capabilities)
            await db.flush()
            _announce(db, existing, item.age_rating)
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
        omitted_subtitles=[],
    )
    if body.quality != DownloadQuality.ORIGINAL:
        await _ask_for_copy(db, settings, download, version, body.capabilities)
    db.add(download)
    await db.flush()
    await db.refresh(download, ["created_at"])
    _announce(db, download, item.age_rating)
    return download, version, True


def _announce(db: AsyncSession, download: OfflineDownload, age_rating: int | None) -> None:
    copies.announce(
        db,
        download_id=download.id,
        account_id=download.account_id,
        profile_id=download.profile_id,
        state=download.state,
        progress=download.progress,
        age_rating=age_rating,
    )


async def _ask_for_copy(
    db: AsyncSession,
    settings: Settings,
    download: OfflineDownload,
    version: MediaVersion,
    capabilities: ClientCapabilities | None,
) -> None:
    """Point ``download`` at its copy: ready if it exists, else preparing."""
    try:
        request = await request_download_copy(
            db,
            settings,
            version,
            CopyQuality(download.quality.value),
            capabilities,
            account_id=download.account_id,
        )
    except CopyNotPossibleError:
        raise DownloadCopyNotPossibleError from None
    except CopyFailedError:
        raise DownloadCopyFailedError from None
    except CopiesBusyError:
        raise DownloadCopiesBusyError from None
    download.copy_capabilities = (
        capabilities.model_dump(mode="json") if capabilities is not None else None
    )
    _point_at(download, request)


def _point_at(download: OfflineDownload, request: CopyRequest) -> None:
    download.copy_key = request.key
    download.omitted_subtitles = list(request.omitted_subtitles)
    download.error_code = None
    if request.ready:
        download.state = DownloadState.READY
        download.progress = None
        download.copy_size_bytes = request.size_bytes
        download.copy_etag = request.etag
        download.expires_at = datetime.now(UTC) + copies.COPY_KEEP
    else:
        download.state = DownloadState.PREPARING
        download.progress = 0.0
        download.copy_size_bytes = None
        download.copy_etag = None
        download.expires_at = None


async def settle_copies(
    db: AsyncSession, settings: Settings, downloads: Sequence[OfflineDownload]
) -> bool:
    """Finish ``preparing`` downloads whose copy has no job any more; whether any changed.

    A copy's end is reported to every download that waits for it, but a
    download that joined a job just as it ended can miss that report: it is
    ready if the copy exists, else failed. The caller commits.
    """
    waiting = sorted(
        {
            download.copy_key
            for download in downloads
            if download.copy_key is not None and download.state == DownloadState.PREPARING
        }
    )
    if not waiting:
        return False
    running = await copies.copy_jobs_active(db, waiting)
    changed = False
    root = transcode_root(settings)
    for key in waiting:
        if key in running:
            continue
        found = await asyncio.to_thread(find_copy, root, key)
        if found is not None:
            await copies.copy_ready(db, key, size_bytes=found.size_bytes, etag=found.etag)
        else:
            await copies.copy_failed(db, key, copies.FALLBACK_FAILURE)
        changed = True
    if changed:
        for download in downloads:
            if download.copy_key in waiting and download.copy_key not in running:
                await db.refresh(download)
    return changed


async def copy_lost(
    db: AsyncSession,
    settings: Settings,
    download: OfflineDownload,
    version: MediaVersion,
) -> None:
    """A ready download whose copy is gone: ask for it again. The caller commits."""
    age_rating = await db.scalar(
        select(MediaItem.age_rating).where(MediaItem.id == download.item_id)
    )
    capabilities = (
        ClientCapabilities.model_validate(download.copy_capabilities)
        if download.copy_capabilities is not None
        else None
    )
    await _ask_for_copy(db, settings, download, version, capabilities)
    await db.flush()
    _announce(db, download, age_rating)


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
) -> tuple[DownloadFile, OfflineDownload, MediaVersion]:
    """What the file of a ready download is, after every check. The caller commits.

    A request keeps a copy for another :data:`copies.COPY_KEEP`.
    """
    download, version = await own_download(db, principal, restriction, download_id)
    now = datetime.now(UTC)
    state = state_now(download, now)
    if state != DownloadState.READY:
        raise DownloadNotReadyError(state)
    if download.last_requested_at is None or now - download.last_requested_at >= TOUCH_INTERVAL:
        touched: dict[str, object] = {"last_requested_at": now}
        if download.copy_key is not None:
            touched["expires_at"] = now + copies.COPY_KEEP
        await db.execute(
            update(OfflineDownload).where(OfflineDownload.id == download.id).values(**touched)
        )
    if download.copy_key is not None:
        name = copy_file_name(version.file_name)
        found = DownloadFile(
            path=None,
            copy_key=download.copy_key,
            content_type=COPY_CONTENT_TYPE,
            disposition=content_disposition(name),
        )
        return found, download, version
    root = await db.get_one(LibraryRoot, version.root_id)
    found = DownloadFile(
        path=Path(root.path) / version.relative_path,
        copy_key=None,
        content_type=media_content_type(version.file_name),
        disposition=content_disposition(version.file_name),
    )
    return found, download, version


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
