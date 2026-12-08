"""Download copies (contract section 5): requested by Core, made by the transcode worker."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import struct
import uuid
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.config import Settings
from framehall.jobs.models import Job, JobState
from framehall.jobs.registry import JOB_MODULES
from framehall.jobs.types import PermanentJobError
from framehall.library.models import AnalysisState, MediaVersion
from framehall.media import TranscodeError, build_copy_command
from framehall.media.capabilities import ClientCapabilities, VideoCodecSupport
from framehall.media.copies import CopyNotPossibleError, CopyQuality, mark_subtitle_tracks
from framehall.media.errors import MediaError, MediaPathError
from framehall.media.streaming import copy_jobs
from framehall.media.streaming.copy_cache import (
    COPY_FILE,
    COPY_FOLDER,
    copy_work_directory,
    find_copy,
    open_download_copy,
    publish_copy,
)
from framehall.media.streaming.copy_jobs import (
    COPY,
    COPY_SWEEP,
    CopiesBusyError,
    CopyFailedError,
    CopyPayload,
    CopyRequest,
    CopyResult,
    CopySweepPayload,
    CopySweepResult,
    request_download_copy,
    set_copy_reporter,
)
from framehall.media.streaming.streams import transcode_root
from tests.accounts import UserFactory
from tests.media.streaming.conftest import Films, job_row
from tests.playback.conftest import Sessions, job_context, run_job

Q = CopyQuality


@dataclass
class Reporter:
    """Backend's side, as a list of calls."""

    wants: set[str] | None = None  # None: every copy is wanted
    unwanted_after: int | None = None  # wanted() answers False after this many calls
    calls: list[tuple[Any, ...]] = field(default_factory=list)

    async def wanted(self, db: AsyncSession, key: str) -> bool:
        assert isinstance(db, AsyncSession)
        self.calls.append(("wanted", key))
        asked = sum(1 for call in self.calls if call[0] == "wanted")
        if self.unwanted_after is not None and asked > self.unwanted_after:
            return False
        return self.wants is None or key in self.wants

    async def wanted_keys(self, db: AsyncSession) -> Collection[str]:
        assert isinstance(db, AsyncSession)
        return set(self.wants or ())

    async def progress(self, db: AsyncSession, key: str, fraction: float) -> None:
        assert isinstance(db, AsyncSession)
        self.calls.append(("progress", key, fraction))

    async def ready(self, db: AsyncSession, key: str, *, size_bytes: int, etag: str) -> None:
        assert isinstance(db, AsyncSession)
        self.calls.append(("ready", key, size_bytes, etag))

    async def failed(self, db: AsyncSession, key: str, code: str) -> None:
        assert isinstance(db, AsyncSession)
        self.calls.append(("failed", key, code))

    def reports(self) -> list[tuple[Any, ...]]:
        """Every call but progress and the wanted questions."""
        return [call for call in self.calls if call[0] not in ("progress", "wanted")]


@pytest.fixture
def reporter() -> Iterator[Reporter]:
    found = Reporter()
    set_copy_reporter(found)
    yield found
    set_copy_reporter(None)


@pytest.fixture
async def anna(create_user: UserFactory) -> uuid.UUID:
    return (await create_user("anna")).id


async def _version(sessions: Sessions, item_id: uuid.UUID) -> MediaVersion:
    async with sessions() as db:
        found = await db.scalar(select(MediaVersion).where(MediaVersion.item_id == item_id))
        assert found is not None
        return found


async def request(
    sessions: Sessions,
    settings: Settings,
    item_id: uuid.UUID,
    quality: CopyQuality,
    account_id: uuid.UUID,
    capabilities: ClientCapabilities | None = None,
) -> CopyRequest:
    version = await _version(sessions, item_id)
    async with sessions() as db:
        found = await request_download_copy(
            db, settings, version, quality, capabilities, account_id=account_id
        )
        await db.commit()
    return found


async def run_copy_job(sessions: Sessions, settings: Settings, job_id: uuid.UUID) -> CopyResult:
    """Run a queued ``media.download`` job as the transcode worker would."""
    job = await job_row(sessions, job_id)
    assert job.state == JobState.QUEUED, job.state
    context = job_context(sessions, settings, COPY)
    context.job_id = job_id
    result = await COPY.call(CopyPayload.model_validate(job.payload), context)
    assert isinstance(result, CopyResult)
    return result


async def _copy_jobs(sessions: Sessions) -> list[Job]:
    async with sessions() as db:
        return list(await db.scalars(select(Job).where(Job.type == COPY.name).order_by(Job.id)))


def _cache_names(settings: Settings) -> list[str]:
    folder = transcode_root(settings) / COPY_FOLDER
    return sorted(os.listdir(folder)) if folder.exists() else []


# --------------------------------------------------------------------------
# reading MP4 boxes


@dataclass(frozen=True)
class Track:
    handler: str
    enabled: bool
    entry: str  # sample entry type: hvc1, avc1, mp4a, tx3g
    language: str
    display_flags: int | None  # tx3g only


def _boxes(data: bytes, start: int, end: int) -> Iterator[tuple[str, int, int]]:
    """(type, body start, end) of the boxes between ``start`` and ``end``."""
    position = start
    while position + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, position)
        header = 8
        if size == 1:
            (size,) = struct.unpack_from(">Q", data, position + 8)
            header = 16
        elif size == 0:
            size = end - position
        yield kind.decode("latin-1"), position + header, position + size
        position += size


def _child(data: bytes, start: int, end: int, kind: str) -> tuple[int, int]:
    for found, body, stop in _boxes(data, start, end):
        if found == kind:
            return body, stop
    raise AssertionError(f"no {kind} box")


def mp4_tracks(path: Path) -> tuple[list[str], list[Track]]:
    """Top-level box types and the tracks of an MP4 file."""
    data = path.read_bytes()
    top = [kind for kind, _, _ in _boxes(data, 0, len(data))]
    moov = _child(data, 0, len(data), "moov")
    tracks = []
    for kind, body, end in _boxes(data, *moov):
        if kind != "trak":
            continue
        tkhd, _ = _child(data, body, end, "tkhd")
        enabled = bool(data[tkhd + 3] & 0x1)
        mdia = _child(data, body, end, "mdia")
        mdhd, _ = _child(data, *mdia, "mdhd")
        offset = 20 if data[mdhd] == 0 else 32
        (packed,) = struct.unpack_from(">H", data, mdhd + offset)
        language = "".join(chr(((packed >> shift) & 0x1F) + 0x60) for shift in (10, 5, 0))
        hdlr, _ = _child(data, *mdia, "hdlr")
        handler = data[hdlr + 8 : hdlr + 12].decode("latin-1")
        minf = _child(data, *mdia, "minf")
        stbl = _child(data, *minf, "stbl")
        stsd, _ = _child(data, *stbl, "stsd")
        entry = data[stsd + 12 : stsd + 16].decode("latin-1")
        flags = None
        if entry == "tx3g":
            (flags,) = struct.unpack_from(">I", data, stsd + 24)
        tracks.append(Track(handler, enabled, entry, language, flags))
    return top, tracks


FORCED = 0x40000000


# --------------------------------------------------------------------------
# Core: requesting copies


def test_the_jobs_are_registered() -> None:
    assert "framehall.media.streaming.copy_jobs" in JOB_MODULES
    assert (COPY.name, COPY.queue, COPY.max_attempts) == ("media.download", "copies", 2)
    assert COPY.personal
    assert not COPY.cancellable  # Backend's downloads own them
    assert (COPY_SWEEP.name, COPY_SWEEP.queue) == ("media.download.sweep", "transcode")
    assert COPY_SWEEP.every is not None


async def test_a_copy_is_queued_once_for_all_its_downloads(
    films: Films, sessions: Sessions, settings: Settings, create_user: UserFactory
) -> None:
    anna = (await create_user("anna")).id
    ben = (await create_user("ben")).id
    first = await request(sessions, settings, films.hevc, Q.LOW, anna)
    assert not first.ready
    assert (first.size_bytes, first.etag, first.omitted_subtitles) == (None, None, ())
    assert len(first.key) == 32
    joined = await request(sessions, settings, films.hevc, Q.LOW, ben)
    assert (joined.key, joined.job_id) == (first.key, first.job_id)

    [job] = await _copy_jobs(sessions)
    assert job.id == first.job_id
    assert (job.queue, job.state, job.created_by_user_id) == ("copies", JobState.QUEUED, anna)
    assert job.idempotency_key == f"download:{first.key}"
    payload = CopyPayload.model_validate(job.payload)
    assert (payload.key, payload.plan.quality) == (first.key, Q.LOW)
    assert payload.version_id == (await _version(sessions, films.hevc)).id

    other = await request(sessions, settings, films.hevc, Q.MEDIUM, anna)
    assert other.key != first.key
    assert other.job_id != first.job_id
    assert len(await _copy_jobs(sessions)) == 2


async def test_copies_per_account_and_server_are_limited(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    create_user: UserFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(copy_jobs, "COPY_JOBS_PER_ACCOUNT", 1)
    monkeypatch.setattr(copy_jobs, "COPY_JOBS_PER_SERVER", 2)
    anna = (await create_user("anna")).id
    ben = (await create_user("ben")).id
    carl = (await create_user("carl")).id
    first = await request(sessions, settings, films.hevc, Q.LOW, anna)
    with pytest.raises(CopiesBusyError):
        await request(sessions, settings, films.hevc, Q.MEDIUM, anna)
    # Joining a queued copy is always possible.
    assert (await request(sessions, settings, films.hevc, Q.LOW, ben)).job_id == first.job_id
    await request(sessions, settings, films.hevc, Q.MEDIUM, ben)
    with pytest.raises(CopiesBusyError):
        await request(sessions, settings, films.long, Q.LOW, carl)
    assert len(await _copy_jobs(sessions)) == 2

    # Finished copies no longer count.
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == first.job_id)
            .values(state=JobState.SUCCEEDED, finished_at=datetime.now(UTC))
        )
        await db.commit()
    await request(sessions, settings, films.long, Q.LOW, carl)
    with pytest.raises(CopiesBusyError):  # the server has two again
        await request(sessions, settings, films.long, Q.MEDIUM, anna)


async def test_copies_that_cannot_be_made(
    films: Films, sessions: Sessions, settings: Settings, anna: uuid.UUID
) -> None:
    vp9_only = ClientCapabilities(
        containers=("mp4",), video_codecs=(VideoCodecSupport(codec="vp9"),)
    )
    with pytest.raises(CopyNotPossibleError, match="plays no video codec"):
        await request(sessions, settings, films.hevc, Q.LOW, anna, vp9_only)
    version = await _version(sessions, films.hevc)
    async with sessions() as db:
        await db.execute(
            update(MediaVersion)
            .where(MediaVersion.id == version.id)
            .values(analysis_state=AnalysisState.PENDING, analysis=None)
        )
        await db.commit()
    with pytest.raises(CopyNotPossibleError, match="not analysed"):
        await request(sessions, settings, films.hevc, Q.LOW, anna)
    assert await _copy_jobs(sessions) == []


# --------------------------------------------------------------------------
# the transcode worker: making copies


async def test_making_a_copy_with_subtitles(
    films: Films, sessions: Sessions, settings: Settings, anna: uuid.UUID, reporter: Reporter
) -> None:
    queued = await request(sessions, settings, films.hevc, Q.LOW, anna)
    assert queued.job_id is not None
    result = await run_copy_job(sessions, settings, queued.job_id)
    key = queued.key
    assert result.skipped is None
    assert result.size_bytes is not None
    assert result.size_bytes > 0

    published = find_copy(transcode_root(settings), key)
    assert published is not None
    assert published.size_bytes == result.size_bytes
    assert reporter.reports() == [("ready", key, published.size_bytes, published.etag)]
    assert reporter.calls[0] == ("wanted", key)
    fractions = [call[2] for call in reporter.calls if call[0] == "progress"]
    assert fractions == sorted(fractions)
    assert all(0 <= fraction <= 0.99 for fraction in fractions)
    assert _cache_names(settings) == [key]  # no work folder is left

    path = transcode_root(settings) / COPY_FOLDER / key / COPY_FILE
    assert stat.S_IMODE(path.stat().st_mode) == stat.S_IRUSR | stat.S_IWUSR
    top, tracks = mp4_tracks(path)
    assert top.index("moov") < top.index("mdat")  # plays while it downloads
    assert tracks == [
        Track("vide", True, "hvc1", "und", None),
        Track("soun", True, "mp4a", "eng", None),
        Track("soun", False, "mp4a", "deu", None),  # FFmpeg writes the ISO 639-2/T code
        # Shown only when chosen; the forced one when the audio's language fits.
        Track("sbtl", False, "tx3g", "eng", 0),
        Track("sbtl", False, "tx3g", "deu", FORCED),
    ]

    # Shared by accounts: no tag of the file (titles) comes along.
    data = path.read_bytes()
    for tag in (b"FRAMEHALL HEVC sample", b"English 5.1", b"Deutsch", b"Opening"):
        assert tag not in data

    # The next download of the same copy is ready at once.
    again = await request(sessions, settings, films.hevc, Q.LOW, anna)
    assert again == CopyRequest(
        key=key,
        ready=True,
        size_bytes=published.size_bytes,
        etag=published.etag,
        omitted_subtitles=(),
    )
    assert len(await _copy_jobs(sessions)) == 1
    opened = open_download_copy(transcode_root(settings), key)
    assert opened is not None
    with opened:
        assert (opened.size, opened.etag) == (published.size_bytes, published.etag)


@pytest.mark.parametrize(
    ("film", "quality", "video_entry"),
    [
        ("short", Q.COMPATIBLE, "avc1"),  # H.264 that fits: copied
        ("hevc", Q.COMPATIBLE, "avc1"),  # HEVC: made H.264
        ("long", Q.LOW, "hvc1"),  # H.264: made HEVC
    ],
)
async def test_copies_in_each_codec(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
    reporter: Reporter,
    film: str,
    quality: CopyQuality,
    video_entry: str,
) -> None:
    queued = await request(sessions, settings, getattr(films, film), quality, anna)
    assert queued.job_id is not None
    result = await run_copy_job(sessions, settings, queued.job_id)
    assert result.skipped is None
    _, tracks = mp4_tracks(transcode_root(settings) / COPY_FOLDER / queued.key / COPY_FILE)
    assert [track.entry for track in tracks if track.handler == "vide"] == [video_entry]
    assert {track.entry for track in tracks if track.handler == "soun"} == {"mp4a"}
    assert reporter.reports()[-1][0] == "ready"


async def test_copies_nobody_wants_are_not_made(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
    reporter: Reporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued = await request(sessions, settings, films.long, Q.LOW, anna)
    assert queued.job_id is not None
    reporter.wants = set()
    result = await run_copy_job(sessions, settings, queued.job_id)
    assert result == CopyResult(skipped="unwanted")
    assert _cache_names(settings) == []
    assert reporter.reports() == []

    # Downloads deleted while FFmpeg runs: it stops at the next check.
    monkeypatch.setattr(copy_jobs, "COPY_CHECK_SECONDS", 0.0)
    reporter.wants = None
    reporter.unwanted_after = 1
    reporter.calls.clear()
    second = await request(sessions, settings, films.long, Q.MEDIUM, anna)
    assert second.job_id is not None
    result = await run_copy_job(sessions, settings, second.job_id)
    assert result == CopyResult(skipped="unwanted")
    assert [call[0] for call in reporter.calls] == ["wanted", "wanted"]
    assert _cache_names(settings) == []


async def test_a_changed_file_is_not_copied(
    films: Films, sessions: Sessions, settings: Settings, anna: uuid.UUID, reporter: Reporter
) -> None:
    queued = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert queued.job_id is not None
    version = await _version(sessions, films.short)
    async with sessions() as db:
        await db.execute(
            update(MediaVersion).where(MediaVersion.id == version.id).values(size_bytes=1)
        )
        await db.commit()
    result = await run_copy_job(sessions, settings, queued.job_id)
    assert result == CopyResult(skipped="file_changed")
    assert reporter.reports() == [("failed", queued.key, "file_changed")]
    assert _cache_names(settings) == []


async def test_failed_copies(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
    reporter: Reporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_: object, **__: object) -> None:
        msg = "FFmpeg failed with exit status 1"
        raise TranscodeError(msg)

    monkeypatch.setattr(copy_jobs, "stream_ffmpeg", broken)
    queued = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert queued.job_id is not None
    with pytest.raises(PermanentJobError) as failed:
        await run_copy_job(sessions, settings, queued.job_id)
    assert failed.value.code == "media_transcode_failed"
    assert reporter.reports() == [("failed", queued.key, "media_transcode_failed")]
    assert _cache_names(settings) == []  # the work folder is gone

    # Not tried again for an hour.
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == queued.job_id)
            .values(state=JobState.FAILED, finished_at=datetime.now(UTC))
        )
        await db.commit()
    with pytest.raises(CopyFailedError):
        await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == queued.job_id)
            .values(finished_at=datetime.now(UTC) - copy_jobs.COPY_FAILURE_PAUSE)
        )
        await db.commit()
    again = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert again.job_id not in (None, queued.job_id)


async def test_copies_that_take_too_long_or_fail_unexpectedly(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
    reporter: Reporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(*_: object, **__: object) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(copy_jobs, "stream_ffmpeg", slow)
    monkeypatch.setattr(copy_jobs, "COPY_RUN_LIMIT", timedelta(seconds=0.2))
    queued = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert queued.job_id is not None
    with pytest.raises(PermanentJobError) as failed:
        await run_copy_job(sessions, settings, queued.job_id)
    assert failed.value.code == "copy_timeout"
    assert reporter.reports() == [("failed", queued.key, "copy_timeout")]
    assert _cache_names(settings) == []

    # Anything else: tried again, and reported once no attempt is left.
    def broken(*_: object, **__: object) -> None:
        msg = "unexpected"
        raise RuntimeError(msg)

    monkeypatch.setattr(copy_jobs, "build_copy_command", broken)
    payload = CopyPayload.model_validate((await job_row(sessions, queued.job_id)).payload)
    reporter.calls.clear()
    for attempt, reported in ((1, []), (2, [("failed", queued.key, "copy_failed")])):
        context = job_context(sessions, settings, COPY)
        context.job_id = queued.job_id
        context.attempt, context.max_attempts = attempt, 2
        with pytest.raises(RuntimeError):
            await COPY.call(payload, context)
        assert reporter.reports() == reported
        assert _cache_names(settings) == []


async def test_a_copy_needs_free_space(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
    reporter: Reporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(copy_jobs, "COPY_SPACE_MARGIN", 2**62)
    queued = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert queued.job_id is not None
    with pytest.raises(PermanentJobError) as failed:
        await run_copy_job(sessions, settings, queued.job_id)
    assert failed.value.code == "copy_no_space"
    assert reporter.reports() == [("failed", queued.key, "copy_no_space")]


async def test_the_jobs_view_does_not_say_who_downloads_what(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
) -> None:
    """Security DC-1: like playback, a copy is one person's business."""
    queued = await request(sessions, settings, films.hevc, Q.LOW, anna)
    response = await client.get("/api/v1/jobs", headers=admin)
    assert response.status_code == 200, response.text
    [job] = [job for job in response.json()["items"] if job["id"] == str(queued.job_id)]
    assert job["type"] == "media.download"
    assert job["references"] == {}
    assert job["created_by_user_id"] is None
    version = await _version(sessions, films.hevc)
    assert str(version.id) not in json.dumps(job)
    assert str(anna) not in json.dumps(job)


async def test_without_bitrates_the_file_size_is_the_estimate(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
    reporter: Reporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security DC-2: the space check and FFmpeg's size limit always apply."""
    version = await _version(sessions, films.short)
    monkeypatch.setattr(copy_jobs, "estimated_copy_bytes", lambda *_: None)
    limits: list[int] = []
    build = build_copy_command

    def recording(*args: Any, **options: Any) -> Any:
        limits.append(options["max_file_bytes"])
        return build(*args, **options)

    monkeypatch.setattr(copy_jobs, "build_copy_command", recording)
    needed = version.size_bytes * copy_jobs.COPY_SPACE_FACTOR + copy_jobs.COPY_SPACE_MARGIN
    monkeypatch.setattr(copy_jobs, "free_bytes", lambda _: needed - 1)
    first = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert first.job_id is not None
    with pytest.raises(PermanentJobError) as failed:
        await run_copy_job(sessions, settings, first.job_id)
    assert failed.value.code == "copy_no_space"
    assert limits == []

    monkeypatch.setattr(copy_jobs, "free_bytes", lambda _: needed)
    monkeypatch.setattr(copy_jobs, "COPY_MIN_SIZE_LIMIT", 1)
    second = await request(sessions, settings, films.short, Q.MEDIUM, anna)
    assert second.job_id is not None
    await run_copy_job(sessions, settings, second.job_id)
    assert limits == [version.size_bytes * copy_jobs.COPY_SIZE_LIMIT_FACTOR]


async def test_ffmpeg_stops_a_copy_at_the_size_limit(
    films: Films,
    sessions: Sessions,
    settings: Settings,
    anna: uuid.UUID,
    reporter: Reporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(copy_jobs, "_size_limit", lambda _: 4096)
    queued = await request(sessions, settings, films.long, Q.LOW, anna)
    assert queued.job_id is not None
    with pytest.raises(PermanentJobError) as failed:
        await run_copy_job(sessions, settings, queued.job_id)
    # FFmpeg ends without an error; the copy is too short.
    assert failed.value.code == "copy_invalid"
    assert reporter.reports() == [("failed", queued.key, "copy_invalid")]
    assert _cache_names(settings) == []


async def test_copies_are_made_without_a_reporter(
    films: Films, sessions: Sessions, settings: Settings, anna: uuid.UUID
) -> None:
    queued = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert queued.job_id is not None
    result = await run_copy_job(sessions, settings, queued.job_id)
    assert result.size_bytes is not None
    assert _cache_names(settings) == [queued.key]
    # A second job for the same copy finds it published.
    payload = CopyPayload.model_validate((await job_row(sessions, queued.job_id)).payload)
    again = await run_job(sessions, settings, COPY, payload)
    assert again == CopyResult(size_bytes=result.size_bytes, skipped="published")


# --------------------------------------------------------------------------
# the cache


def _plant(settings: Settings, name: str, age: float = 0.0) -> Path:
    folder = transcode_root(settings) / COPY_FOLDER / name
    folder.mkdir(parents=True)
    (folder / COPY_FILE).write_bytes(b"copy")
    if age:
        then = datetime.now(UTC).timestamp() - age
        os.utime(folder, (then, then))
    return folder


async def test_the_sweep_keeps_the_copies_downloads_use(
    sessions: Sessions, settings: Settings, tmp_path: Path
) -> None:
    wanted, unwanted, linked = "a" * 32, "b" * 32, "c" * 32
    _plant(settings, wanted, age=86400)
    _plant(settings, unwanted, age=86400)
    _plant(settings, f".work-{uuid.uuid4()}")  # a running job
    old_work = _plant(settings, f".work-{uuid.uuid4()}", age=14 * 3600)
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / COPY_FILE).write_bytes(b"not ours")
    (transcode_root(settings) / COPY_FOLDER / linked).symlink_to(target)
    (transcode_root(settings) / COPY_FOLDER / "notes").write_text("left alone")

    # Without Backend's reporter nothing says what is wanted: copies stay.
    swept = await run_job(sessions, settings, COPY_SWEEP, CopySweepPayload())
    assert swept == CopySweepResult(removed=1)
    assert not old_work.exists()
    assert len(_cache_names(settings)) == 5

    found = Reporter(wants={wanted})
    set_copy_reporter(found)
    try:
        swept = await run_job(sessions, settings, COPY_SWEEP, CopySweepPayload())
    finally:
        set_copy_reporter(None)
    assert swept == CopySweepResult(removed=2)
    names = _cache_names(settings)
    assert wanted in names
    assert unwanted not in names
    assert linked not in names
    assert "notes" in names
    assert (target / COPY_FILE).read_bytes() == b"not ours"  # the link was not followed


def test_copies_are_opened_without_following_links(settings: Settings, tmp_path: Path) -> None:
    root = transcode_root(settings)
    key = "d" * 32
    assert open_download_copy(root, key) is None  # no cache yet
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / COPY_FILE).write_bytes(b"secret")
    (root / COPY_FOLDER).mkdir(parents=True)
    (root / COPY_FOLDER / key).symlink_to(target)
    with pytest.raises(MediaPathError):
        open_download_copy(root, key)
    (root / COPY_FOLDER / key).unlink()
    (root / COPY_FOLDER / key).mkdir()
    assert open_download_copy(root, key) is None
    (root / COPY_FOLDER / key / COPY_FILE).symlink_to(target / COPY_FILE)
    with pytest.raises(MediaPathError):
        open_download_copy(root, key)
    # A hard link to a file elsewhere (the copy has a second name).
    (root / COPY_FOLDER / key / COPY_FILE).unlink()
    os.link(target / COPY_FILE, root / COPY_FOLDER / key / COPY_FILE)
    with pytest.raises(MediaPathError, match="one name"):
        open_download_copy(root, key)
    (target / "other").unlink(missing_ok=True)
    os.unlink(target / COPY_FILE)  # now its only name is below the cache
    opened = open_download_copy(root, key)
    assert opened is not None
    with opened:
        assert os.read(opened.fd, 16) == b"secret"
    with pytest.raises(ValueError, match="invalid"):
        open_download_copy(root, "../" + key)

    # The downloads folder swapped for a link.
    (root / COPY_FOLDER).rename(tmp_path / "moved")
    (root / COPY_FOLDER).symlink_to(tmp_path / "moved")
    with pytest.raises(MediaPathError):
        open_download_copy(root, key)
    assert find_copy_or_error(root, key) == "MediaPathError"


def find_copy_or_error(root: Path, key: str) -> str:
    try:
        find_copy(root, key)
    except MediaPathError as exc:
        return type(exc).__name__
    return "found"


async def test_the_sweep_removes_a_link_in_place_of_its_folder(
    sessions: Sessions, settings: Settings, tmp_path: Path
) -> None:
    root = transcode_root(settings)
    outside = tmp_path / "outside"
    key_folder = outside / ("f" * 32)
    key_folder.mkdir(parents=True)
    (key_folder / COPY_FILE).write_bytes(b"not ours")
    root.mkdir(parents=True, exist_ok=True)
    (root / COPY_FOLDER).symlink_to(outside)
    set_copy_reporter(Reporter(wants=set()))
    try:
        swept = await run_job(sessions, settings, COPY_SWEEP, CopySweepPayload())
    finally:
        set_copy_reporter(None)
    assert swept == CopySweepResult(removed=1)  # the link itself
    assert not (root / COPY_FOLDER).exists()
    assert (key_folder / COPY_FILE).read_bytes() == b"not ours"


async def test_the_first_published_copy_stays(
    films: Films, sessions: Sessions, settings: Settings, anna: uuid.UUID, tmp_path: Path
) -> None:
    queued = await request(sessions, settings, films.short, Q.COMPATIBLE, anna)
    assert queued.job_id is not None
    await run_copy_job(sessions, settings, queued.job_id)
    root = transcode_root(settings)
    made = root / COPY_FOLDER / queued.key / COPY_FILE
    first = find_copy(root, queued.key)

    job_id = uuid.uuid4()
    work = copy_work_directory(root, job_id)
    shutil.copyfile(made, work / COPY_FILE)
    assert publish_copy(root, queued.key, job_id, []) == first
    assert _cache_names(settings) == [queued.key]

    # A copy FFmpeg did not write, or with other tracks than planned.
    empty = copy_work_directory(root, job_id)
    with pytest.raises(MediaError, match="wrote no download copy"):
        publish_copy(root, "e" * 32, job_id, [])
    (empty / COPY_FILE).write_bytes(b"")
    with pytest.raises(MediaError, match="empty"):
        publish_copy(root, "e" * 32, job_id, [])
    other = tmp_path / "other.mp4"
    shutil.copyfile(made, other)
    with other.open("r+b") as file, pytest.raises(MediaError):
        mark_subtitle_tracks(file.fileno(), [False])
    not_mp4 = tmp_path / "not.mp4"
    not_mp4.write_bytes(b"\0\0\0\x08free" * 4)
    with not_mp4.open("r+b") as file, pytest.raises(MediaError):
        mark_subtitle_tracks(file.fileno(), [])
