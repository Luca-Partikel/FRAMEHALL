"""Join the German and the original version of a MediathekView broadcast
into one file (docs/sources/LANGUAGE_VERSIONS.md).

Runs in the downloader, in the download job of whichever version finishes
second, after its file was placed. Security conditions (review
S-language-versions-design):

- C1: the library always holds the German original or the joined file
  under the German name. The joined file takes its place with one atomic
  ``renameat2(RENAME_EXCHANGE)``; where the file system refuses that,
  nothing is joined.
- C2: no name in a library folder is ever unlinked. An original is moved
  into the private work directory, compared there with what was checked
  (device, inode, size, one link, our user) and removed only there; a file
  that is not the one checked goes back, never replacing anything.
- C3: only downloads of the same user with the same rights basis are paired.
- C4: the pair is claimed (``joined_with_id`` on both rows) and committed
  before FFmpeg runs; no lock or transaction is held meanwhile.
- C5: the free-space check and FFmpeg's size limit cover both inputs.
- C6: FFmpeg reads both files and writes the joined one through the
  descriptors checked here (``/proc/self/fd/<n>``), never by name; it copies
  exactly the first video stream and the two audio streams, and the
  original's language tag goes through ``normalize_language``.
- C7: only with ``FRAMEHALL_SOURCES_JOIN_LANGUAGE_VERSIONS=true``.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import secrets
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Final

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.jobs.service import database_now
from framehall.media import (
    MediaAnalysis,
    MediaError,
    MergeAudio,
    analyze_file,
    build_audio_merge_command,
    create_joined_file,
    run_ffmpeg,
    stream_hash,
)
from framehall.media.languages import normalize_language
from framehall.sources.downloads.model import DownloadState
from framehall.sources.downloads.service import request_scan
from framehall.sources.downloads.storage import check_space, read_storage
from framehall.sources.downloads.versions import (
    are_language_versions,
    pair_lock_key,
    version_title,
)
from framehall.sources.downloads.workdir import (
    RENAME_EXCHANGE,
    RENAME_NOREPLACE,
    PlacedFile,
    RootIdentity,
    identity_in,
    open_held_work,
    open_placed,
    open_root,
    put_back,
    renameat2,
)
from framehall.sources.errors import DestinationError, SourceError
from framehall.sources.locks import LANGUAGE_PAIR_LOCK
from framehall.sources.models import RemoteItem
from framehall.sources.registry import ProviderRegistry
from framehall.sources.settings import SourcesSettings
from framehall.sources.tables import SourceDownload

log = structlog.get_logger(__name__)

type Sessions = async_sessionmaker[AsyncSession]

PROVIDER: Final = "mediathekview"
JOIN_WINDOW: Final = timedelta(days=7)
"""Both versions finished within this time of each other."""
MAX_CANDIDATES: Final = 20
STALE_AFTER: Final = timedelta(hours=6)
"""A claim this much older than the later download's end is an interrupted join:
well above the longest a join can run (four hashes, the merge and the probes,
about 3 h 15 min with the time limits below; review note LV-2)."""
DURATION_TOLERANCE: Final = 0.5
START_TOLERANCE: Final = 0.05
HASH_TIME_LIMIT: Final = 30 * 60.0
MERGE_TIME_LIMIT: Final = 60 * 60.0
PROBE_TIME_LIMIT: Final = 120.0
GERMAN: Final = "deu"
UNDETERMINED: Final = "und"
# Tags that do not say which language an original version speaks.
_NO_LANGUAGE: Final = frozenset({GERMAN, UNDETERMINED, "mul", "mis", "zxx"})
# Errors of renameat2 that mean "this file system or kernel cannot exchange".
_NO_EXCHANGE: Final = frozenset({errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, errno.EXDEV})


class JoinRefusedError(Exception):
    """The pair is not joined; both originals are as they were."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Side:
    download_id: uuid.UUID
    relative_path: PurePosixPath
    size: int


@dataclass(frozen=True, slots=True)
class Pair:
    german: Side
    original: Side
    language: str | None
    """The original version's language if its title suffix says it."""
    root: Path
    library_id: uuid.UUID | None


def original_language(from_title: str | None, from_stream: str | None) -> str:
    """The tag of the original version's audio. A title suffix that names
    the language wins: 3sat delivers English sound tagged German. Else the
    stream's own tag, unless it is German or says nothing (``und``)."""
    if from_title is not None:
        return from_title
    tag = normalize_language(from_stream)
    return tag if tag is not None and tag not in _NO_LANGUAGE else UNDETERMINED


def _joinable(row: SourceDownload | None) -> bool:
    return (
        row is not None
        and row.provider_id == PROVIDER
        and row.state == DownloadState.SUCCEEDED
        and row.relative_path is not None
        and row.joined_with_id is None
        and row.created_by_user_id is not None
        and row.bytes_total is not None
        and row.finished_at is not None
    )


async def _entry(registry: ProviderRegistry, external_id: str) -> RemoteItem | None:
    """The download's film-list entry from the local index (no network)."""
    try:
        return await registry.get(PROVIDER).get_item(external_id)
    except SourceError:
        return None


def _side(row: SourceDownload) -> Side:
    # _joinable: both are set.
    return Side(row.id, PurePosixPath(row.relative_path or ""), row.bytes_total or 0)


async def release_stale_claims(db: AsyncSession, destination_root: str) -> None:
    """Undo claims of joins that were interrupted (a worker that stopped
    while FFmpeg ran): the rows point at each other but do not share a file.
    Nothing was published then, or the German file was joined a moment
    before the stop and the original's file stays next to it."""
    partner = SourceDownload.__table__.alias("partner")
    cutoff = await database_now(db) - STALE_AFTER
    stale = await db.scalars(
        select(SourceDownload)
        .join(partner, partner.c.id == SourceDownload.joined_with_id)
        .where(
            SourceDownload.destination_root == destination_root,
            or_(
                partner.c.relative_path.is_(None),
                SourceDownload.relative_path.is_(None),
                partner.c.relative_path != SourceDownload.relative_path,
            ),
            func.greatest(SourceDownload.finished_at, partner.c.finished_at) < cutoff,
        )
        .with_for_update(of=SourceDownload)
    )
    for row in stale:
        log.warning(
            "source_language_join_released",
            download_id=str(row.id),
            joined_with_id=str(row.joined_with_id),
        )
        row.joined_with_id = None


async def claim_pair(
    sessions: Sessions, registry: ProviderRegistry, download_id: uuid.UUID
) -> Pair | None:
    """Find the other language version of a download that just finished and
    claim both (C4). ``None`` when there is none."""
    async with sessions() as db:
        own = await db.get(SourceDownload, download_id)
        if own is None or not _joinable(own):
            return None
        own_item = await _entry(registry, own.external_id)
        if own_item is None:
            return None
        await release_stale_claims(db, own.destination_root)
        key = pair_lock_key(own.destination_root, own_item)
        await db.execute(select(func.pg_advisory_xact_lock(LANGUAGE_PAIR_LOCK, key)))
        await db.refresh(own, with_for_update=True)
        if not _joinable(own):
            await db.commit()
            return None
        finished = own.finished_at
        if finished is None:  # pragma: no cover - _joinable
            return None
        candidates = await db.scalars(
            select(SourceDownload)
            .where(
                SourceDownload.id != own.id,
                SourceDownload.provider_id == PROVIDER,
                SourceDownload.state == DownloadState.SUCCEEDED,
                SourceDownload.destination_root == own.destination_root,
                SourceDownload.library_id.is_not_distinct_from(own.library_id),
                SourceDownload.relative_path.is_not(None),
                SourceDownload.joined_with_id.is_(None),
                SourceDownload.bytes_total.is_not(None),
                # C3: one user's downloads, on one rights basis.
                SourceDownload.created_by_user_id == own.created_by_user_id,
                SourceDownload.rights_basis.is_not_distinct_from(own.rights_basis),
                SourceDownload.finished_at >= finished - JOIN_WINDOW,
            )
            .order_by(SourceDownload.finished_at.desc(), SourceDownload.id)
            .limit(MAX_CANDIDATES)
            .with_for_update()
        )
        for row in candidates:
            item = await _entry(registry, row.external_id)
            if item is None:
                continue
            if are_language_versions(own_item, item):
                german, original, original_item = own, row, item
            elif are_language_versions(item, own_item):
                german, original, original_item = row, own, own_item
            else:
                continue
            own.joined_with_id, row.joined_with_id = row.id, own.id
            pair = Pair(
                german=_side(german),
                original=_side(original),
                language=version_title(original_item.title).language,
                root=Path(own.destination_root),
                library_id=own.library_id,
            )
            await db.commit()
            log.info(
                "source_language_join_claimed",
                german_id=str(german.id),
                original_id=str(original.id),
            )
            return pair
        await db.commit()
        return None


async def release_claim(sessions: Sessions, pair: Pair) -> None:
    async with sessions() as db:
        sides = ((pair.german, pair.original), (pair.original, pair.german))
        for side, other in sides:
            row = await db.get(SourceDownload, side.download_id, with_for_update=True)
            if row is not None and row.joined_with_id == other.download_id:
                row.joined_with_id = None
        await db.commit()


# Checking the files


def _descriptor_path(fd: int) -> str:
    return f"/proc/self/fd/{fd}"


def _single_audio(analysis: MediaAnalysis) -> int:
    if not analysis.video_streams or len(analysis.audio_streams) != 1:
        raise JoinRefusedError("streams")
    return analysis.audio_streams[0].index


def check_inputs(german: MediaAnalysis, original: MediaAnalysis) -> None:
    """The two files hold the same picture, each with one audio stream."""
    _single_audio(german)
    _single_audio(original)
    first, second = german.video_streams[0], original.video_streams[0]
    if (first.codec, first.width, first.height, first.frame_rate) != (
        second.codec,
        second.width,
        second.height,
        second.frame_rate,
    ):
        raise JoinRefusedError("video_format")
    starts = (german.start_time_seconds or 0.0, original.start_time_seconds or 0.0)
    if abs(starts[0] - starts[1]) > START_TOLERANCE:
        raise JoinRefusedError("start_time")
    durations = (german.duration_seconds, original.duration_seconds)
    if (
        durations[0] is None
        or durations[1] is None
        or abs(durations[0] - durations[1]) > DURATION_TOLERANCE
    ):
        raise JoinRefusedError("duration")


def check_joined(joined: MediaAnalysis, german: MediaAnalysis, language: str) -> None:
    """The joined file is what was asked for (FFmpeg can exit 0 without it)."""
    audio = joined.audio_streams
    if len(joined.video_streams) != 1 or len(audio) != 2:
        raise JoinRefusedError("joined_streams")
    if (audio[0].language, audio[1].language) != (GERMAN, language):
        raise JoinRefusedError("joined_languages")
    if not audio[0].disposition.default or audio[1].disposition.default:
        raise JoinRefusedError("joined_default")
    if (
        joined.duration_seconds is None
        or german.duration_seconds is None
        or abs(joined.duration_seconds - german.duration_seconds) > DURATION_TOLERANCE
    ):
        raise JoinRefusedError("joined_duration")


# File steps (blocking; run in a thread)


@dataclass(slots=True)
class _Files:
    stack: ExitStack
    work_fd: int
    german: PlacedFile
    original: PlacedFile


def _open_files(pair: Pair, work: Path, identity: RootIdentity | None) -> _Files:
    stack = ExitStack()
    try:
        root_fd = stack.enter_context(open_root(pair.root, identity))
        german = stack.enter_context(
            open_placed(root_fd, pair.german.relative_path, pair.german.size)
        )
        original = stack.enter_context(
            open_placed(root_fd, pair.original.relative_path, pair.original.size)
        )
        work_fd = open_held_work(work)
        stack.callback(os.close, work_fd)
    except DestinationError as error:
        stack.close()
        raise JoinRefusedError(f"file_{error.reason}") from None
    except BaseException:
        stack.close()
        raise
    return _Files(stack, work_fd, german, original)


def _check_output(work_fd: int, name: str, created: tuple[int, int]) -> None:
    """The name is still the file created for FFmpeg, with one link, ours."""
    info = identity_in(work_fd, name)
    if (info.st_dev, info.st_ino) != created or info.st_nlink != 1 or info.st_uid != os.geteuid():
        raise JoinRefusedError("joined_file")


def _publish(files: _Files, name: str) -> None:
    """Swap the joined file in for the German original (C1), which lands in
    the work directory under ``name``; swap back if it was not the file
    checked."""
    german = files.german
    try:
        renameat2(files.work_fd, name, german.folder_fd, german.name, RENAME_EXCHANGE)
    except OSError as error:
        if error.errno in _NO_EXCHANGE:
            raise JoinRefusedError("exchange_unsupported") from None
        raise JoinRefusedError("exchange_failed") from None
    if not german.identity.matches(identity_in(files.work_fd, name)):
        renameat2(files.work_fd, name, german.folder_fd, german.name, RENAME_EXCHANGE)
        raise JoinRefusedError("german_changed")
    os.fsync(german.folder_fd)


def _remove_in_work(files: _Files, name: str) -> None:
    os.unlink(name, dir_fd=files.work_fd)


def _remove_original(files: _Files) -> bool:
    """Move the original version's file into the work directory and remove
    it there if it is still the file checked (C2); else put it back."""
    original = files.original
    name = f"original-{secrets.token_hex(4)}.old"
    try:
        renameat2(original.folder_fd, original.name, files.work_fd, name, RENAME_NOREPLACE)
    except FileNotFoundError:
        return False  # moved or renamed meanwhile: it stays where it is now
    if not original.identity.matches(identity_in(files.work_fd, name)):
        put_back(files.work_fd, name, original.folder_fd, original.name)
        return False
    os.unlink(name, dir_fd=files.work_fd)
    os.fsync(original.folder_fd)
    return True


def _still_placed(placed: PlacedFile) -> None:
    try:
        info = identity_in(placed.folder_fd, placed.name)
    except OSError:
        raise JoinRefusedError("file_changed") from None
    if not placed.identity.matches(info):
        raise JoinRefusedError("file_changed")


async def _analyze(placed: PlacedFile, root: Path) -> MediaAnalysis:
    """FFprobe of a placed file. FFprobe opens the file by the name its
    descriptor has now; the name must still lead to the same file after."""
    try:
        analysis = await analyze_file(
            _descriptor_path(placed.file_fd), allowed_roots=[root], time_limit=PROBE_TIME_LIMIT
        )
    except MediaError:
        raise JoinRefusedError("probe_failed") from None
    await asyncio.to_thread(_still_placed, placed)
    return analysis


async def _hash(fd: int, stream_index: int | None = None) -> str:
    """SHA-256 over one stream's packets (default: the first video stream)."""
    try:
        return await stream_hash(fd, time_limit=HASH_TIME_LIMIT, stream_index=stream_index)
    except MediaError:
        raise JoinRefusedError("hash_failed") from None


async def _write_joined(files: _Files, pair: Pair, work: Path, config: SourcesSettings) -> str:
    """Check both inputs and write the joined file into the work directory;
    returns its name there."""
    root = pair.root
    status = await asyncio.to_thread(read_storage, root)
    needed = pair.german.size + pair.original.size  # C5: the output is at most both
    if not check_space(status, config.storage_policy, needed_bytes=needed).ok:
        raise JoinRefusedError("insufficient_space")
    german = await _analyze(files.german, root)
    original = await _analyze(files.original, root)
    check_inputs(german, original)
    german_fd, original_fd = files.german.file_fd, files.original.file_fd
    german_audio = german.audio_streams[0].index
    original_audio = original.audio_streams[0].index
    if await _hash(german_fd) != await _hash(original_fd):
        raise JoinRefusedError("video_differs")
    if await _hash(german_fd, german_audio) == await _hash(original_fd, original_audio):
        raise JoinRefusedError("same_audio")  # German sound sold as the original
    language = original_language(pair.language, original.audio_streams[0].language)
    name = f"joined-{secrets.token_hex(4)}.mp4"
    # FFmpeg writes only through the descriptor of this new file (O_EXCL, no
    # links followed); it is removed below on any failure.
    try:
        output_fd = await asyncio.to_thread(create_joined_file, files.work_fd, name)
    except MediaError:
        raise JoinRefusedError("joined_file") from None
    try:
        try:
            info = os.fstat(output_fd)
            await _merge(files, german, original, language, output_fd, needed)
        finally:
            os.close(output_fd)
        try:
            joined = await analyze_file(
                work / name, allowed_roots=[root], time_limit=PROBE_TIME_LIMIT
            )
        except (MediaError, OSError):
            raise JoinRefusedError("joined_probe_failed") from None
        check_joined(joined, german, language)
        created = (info.st_dev, info.st_ino)
        await asyncio.to_thread(_check_output, files.work_fd, name, created)
    except BaseException:
        await asyncio.to_thread(_remove_quietly, files, name)
        raise
    return name


async def _merge(
    files: _Files,
    german: MediaAnalysis,
    original: MediaAnalysis,
    language: str,
    output_fd: int,
    max_bytes: int,
) -> None:
    german_fd, original_fd = files.german.file_fd, files.original.file_fd
    german_audio = german.audio_streams[0].index
    original_audio = original.audio_streams[0].index
    try:
        command = build_audio_merge_command(
            german_fd,
            german,
            [
                MergeAudio(german_fd, german, german_audio, GERMAN),
                MergeAudio(original_fd, original, original_audio, language),
            ],
            output_fd,
            max_file_bytes=max_bytes,
        )
        await run_ffmpeg(command, time_limit=MERGE_TIME_LIMIT)
    except MediaError:
        raise JoinRefusedError("ffmpeg_failed") from None


async def join_pair(
    sessions: Sessions,
    pair: Pair,
    work: Path,
    identity: RootIdentity | None,
    config: SourcesSettings,
) -> None:
    """Join a claimed pair, writing into the held work directory ``work``.

    Raises :class:`JoinRefusedError` while both originals are untouched.
    Once the joined file is published, problems are logged instead.
    """
    files = await asyncio.to_thread(_open_files, pair, work, identity)
    try:
        name = await _write_joined(files, pair, work, config)
        try:
            await asyncio.to_thread(_publish, files, name)
        except JoinRefusedError:
            await asyncio.to_thread(_remove_quietly, files, name)
            raise
        # The German original is now in the work directory under ``name``.
        await asyncio.to_thread(_remove_in_work, files, name)
        async with sessions() as db:
            row = await db.get(SourceDownload, pair.original.download_id, with_for_update=True)
            if row is not None and row.joined_with_id == pair.german.download_id:
                row.relative_path = str(pair.german.relative_path)
            if pair.library_id is not None:
                await request_scan(db, pair.library_id)
            await db.commit()
        removed = await asyncio.to_thread(_remove_original, files)
        log.info(
            "source_language_join_done",
            german_id=str(pair.german.download_id),
            original_id=str(pair.original.download_id),
            original_removed=removed,
        )
    finally:
        await asyncio.to_thread(files.stack.close)


def _remove_quietly(files: _Files, name: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(name, dir_fd=files.work_fd)


async def join_language_versions(
    sessions: Sessions,
    registry: ProviderRegistry,
    config: SourcesSettings,
    download_id: uuid.UUID,
    work: Path,
    identity: RootIdentity | None,
) -> bool:
    """After a MediathekView download was placed: join it with its other
    language version, if that has finished too. Never fails the download.

    Returns True when the work directory must be kept: an unexpected error
    may have left a file there that is not ours to delete (C2).
    """
    if not config.join_language_versions:
        return False
    pair = await claim_pair(sessions, registry, download_id)
    if pair is None:
        return False
    ids = {
        "german_id": str(pair.german.download_id),
        "original_id": str(pair.original.download_id),
    }
    try:
        await join_pair(sessions, pair, work, identity, config)
    except JoinRefusedError as refused:
        log.info("source_language_join_refused", reason=refused.reason, **ids)
        await release_claim(sessions, pair)
    except Exception as error:  # the claim stays until it is stale
        log.error("source_language_join_failed", error=type(error).__name__, **ids)
        return True
    return False
