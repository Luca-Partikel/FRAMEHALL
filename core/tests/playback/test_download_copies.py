"""Downloads in transcoded qualities: copies made by the transcode worker (contract section 5)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from framehall.config import Settings
from framehall.events.types import DOWNLOAD_UPDATED
from framehall.jobs.models import Job, JobState
from framehall.media.copies import CopyQuality
from framehall.media.streaming.copy_cache import COPY_FILE, COPY_FOLDER, find_copy
from framehall.media.streaming.copy_jobs import (
    COPIES_LOCK,
    COPY,
    CopiesBusyError,
    CopyFailedError,
    CopyPayload,
    CopyResult,
    set_copy_reporter,
)
from framehall.media.streaming.streams import transcode_root
from framehall.offline import copies
from framehall.offline import service as downloads_service
from framehall.offline.copies import DownloadCopyReporter
from framehall.offline.models import DownloadQuality, DownloadState, OfflineDownload
from tests.media.streaming.conftest import Films
from tests.media.streaming.conftest import films as films
from tests.playback.conftest import (
    HEVC_PLAYER,
    RecordingPublisher,
    Sessions,
    from_hints,
    job_context,
    news,
    select_profile,
)

DOWNLOADS = "/api/v1/downloads"
VP9_ONLY: dict[str, Any] = {"containers": ["mp4"], "video_codecs": [{"codec": "vp9"}]}


@pytest.fixture(autouse=True)
def reporter() -> Iterator[DownloadCopyReporter]:
    """Backend's reporter, as importing framehall.offline.copies registers it."""
    found = DownloadCopyReporter()
    set_copy_reporter(found)
    yield found
    set_copy_reporter(None)


async def _create(
    client: httpx.AsyncClient, headers: dict[str, str], **body: Any
) -> httpx.Response:
    return await client.post(DOWNLOADS, json=body, headers=headers)


async def _row(sessions: Sessions, download_id: str) -> OfflineDownload:
    async with sessions() as db:
        return await db.get_one(OfflineDownload, uuid.UUID(download_id))


async def _copy_jobs(sessions: Sessions) -> list[Job]:
    async with sessions() as db:
        return list(await db.scalars(select(Job).where(Job.type == COPY.name).order_by(Job.id)))


async def _run_copy(sessions: Sessions, settings: Settings, job: Job) -> CopyResult:
    """Run a queued ``media.download`` job as the transcode worker would."""
    context = job_context(sessions, settings, COPY)
    context.job_id = job.id
    result = await COPY.call(CopyPayload.model_validate(job.payload), context)
    assert isinstance(result, CopyResult)
    return result


async def _finish_job(sessions: Sessions, job: Job, state: JobState) -> None:
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(state=state, finished_at=datetime.now(UTC) - timedelta(hours=2))
        )
        await db.commit()


async def test_a_copy_is_prepared_then_served_with_ranges(
    db_engine: AsyncEngine,
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    publisher: RecordingPublisher,
) -> None:
    profile_id = await select_profile(client, viewer)
    created = await _create(
        client,
        viewer,
        item_id=str(films.hevc),
        quality="low",
        capabilities=HEVC_PLAYER,
        device_name="Annas iPad",
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["quality"], body["state"], body["progress"]) == ("low", "preparing", 0.0)
    assert (body["size_bytes"], body["etag"], body["expires_at"]) == (None, None, None)
    assert (body["file_name"], body["content_type"]) == ("Hevc (2003).mp4", "video/mp4")
    assert (body["subtitles"], body["omitted_subtitles"], body["error_code"]) == ([], [], None)
    not_yet = await client.get(body["url"], headers=viewer)
    assert (not_yet.status_code, not_yet.json()["code"]) == (409, "download_not_ready")
    assert not_yet.json()["state"] == "preparing"
    # A copy whose job is still queued stays preparing.
    waiting = (await client.get(f"{DOWNLOADS}/{body['id']}", headers=viewer)).json()
    assert (waiting["state"], waiting["progress"]) == ("preparing", 0.0)

    [job] = await _copy_jobs(sessions)
    row = await _row(sessions, body["id"])
    assert job.idempotency_key == f"download:{row.copy_key}"
    assert row.copy_capabilities is not None
    result = await _run_copy(sessions, settings, job)
    assert result.skipped is None
    published = find_copy(transcode_root(settings), str(row.copy_key))
    assert published is not None

    # The worker's reports reached the profile's sockets.
    updates = [event for event in publisher.events if event.type == DOWNLOAD_UPDATED]
    # As hints from the copies queue, Core makes the latest of them from the row
    # (Security CONT-06).
    assert [news(event) for event in await from_hints(db_engine, "copies", updates)] == [
        news(updates[-1])
    ]
    assert updates[-1].data == {
        "download_id": uuid.UUID(body["id"]),
        "state": "ready",
        "progress": None,
    }
    assert updates[-1].audience.profiles == frozenset({uuid.UUID(profile_id)})
    assert all(event.data["state"] == "preparing" for event in updates[:-1])

    ready = (await client.get(f"{DOWNLOADS}/{body['id']}", headers=viewer)).json()
    assert (ready["state"], ready["progress"]) == ("ready", None)
    assert (ready["size_bytes"], ready["etag"]) == (published.size_bytes, published.etag)
    expires = datetime.fromisoformat(ready["expires_at"])
    assert timedelta(days=6, hours=23) < expires - datetime.now(UTC) <= timedelta(days=7)

    path = transcode_root(settings) / COPY_FOLDER / str(row.copy_key) / COPY_FILE
    data = path.read_bytes()
    whole = await client.get(body["url"], headers=viewer)
    assert whole.status_code == 200
    assert whole.content == data
    assert whole.headers["etag"] == published.etag
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["content-disposition"] == (
        "attachment; filename=\"Hevc (2003).mp4\"; filename*=UTF-8''Hevc%20%282003%29.mp4"
    )
    part = await client.get(
        body["url"], headers={**viewer, "Range": "bytes=10-", "If-Range": published.etag}
    )
    assert (part.status_code, part.content) == (206, data[10:])

    # Another device gets the same copy at once; no second job.
    other = await _create(
        client, viewer, item_id=str(films.hevc), quality="low", capabilities=HEVC_PLAYER
    )
    assert other.status_code == 201
    assert (other.json()["state"], other.json()["etag"]) == ("ready", published.etag)
    assert len(await _copy_jobs(sessions)) == 1

    # Deleting both downloads leaves the copy to the sweep.
    async with sessions() as db:
        assert await copies.DownloadCopyReporter().wanted_keys(db) == {row.copy_key}
    for download_id in (body["id"], other.json()["id"]):
        deleted = await client.delete(f"{DOWNLOADS}/{download_id}", headers=viewer)
        assert deleted.status_code == 204
    async with sessions() as db:
        assert await copies.DownloadCopyReporter().wanted_keys(db) == set()
        assert not await copies.DownloadCopyReporter().wanted(db, str(row.copy_key))


async def test_a_failed_copy_is_shown_and_asked_for_again(
    client: httpx.AsyncClient, viewer: dict[str, str], films: Films, sessions: Sessions
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(films.hevc), quality="medium")).json()
    key = str((await _row(sessions, body["id"])).copy_key)
    async with sessions() as db:
        assert await copies.copy_failed(db, key, "copy_no_space") == 1
        await db.commit()
    failed = (await client.get(f"{DOWNLOADS}/{body['id']}", headers=viewer)).json()
    assert (failed["state"], failed["error_code"], failed["progress"]) == (
        "failed",
        "copy_no_space",
        None,
    )
    refused = await client.get(body["url"], headers=viewer)
    assert (refused.status_code, refused.json()["state"]) == (409, "failed")

    # The same download again asks for the copy again (the job is still queued).
    again = await _create(client, viewer, item_id=str(films.hevc), quality="medium")
    assert again.status_code == 200
    assert (again.json()["id"], again.json()["state"]) == (body["id"], "preparing")
    assert again.json()["error_code"] is None

    # Within an hour of a failed job, asking again is refused.
    [job] = await _copy_jobs(sessions)
    async with sessions() as db:
        await copies.copy_failed(db, key, "copy_timeout")
        await db.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(state=JobState.FAILED, finished_at=datetime.now(UTC))
        )
        await db.commit()
    refused = await _create(client, viewer, item_id=str(films.hevc), quality="medium")
    assert (refused.status_code, refused.json()["code"]) == (409, "copy_failed")


@pytest.mark.parametrize(
    ("code", "shown"),
    [
        ("media_transcode_failed", "media_transcode_failed"),
        ("Copy Failed", "copy_failed"),
        ("x" * 65, "copy_failed"),
        ("", "copy_failed"),
        ("bad\ncode", "copy_failed"),
    ],
)
async def test_failure_codes_are_checked(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    code: str,
    shown: str,
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(films.hevc), quality="low")).json()
    key = str((await _row(sessions, body["id"])).copy_key)
    async with sessions() as db:
        await copies.copy_failed(db, key, code)
        await db.commit()
    assert (await _row(sessions, body["id"])).error_code == shown


async def test_the_end_of_a_copy_waits_for_downloads_being_created(
    client: httpx.AsyncClient, viewer: dict[str, str], films: Films, sessions: Sessions
) -> None:
    """``request_download_copy`` holds the lock until its caller commits; reports wait for it."""
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(films.hevc), quality="low")).json()
    key = str((await _row(sessions, body["id"])).copy_key)
    async with sessions() as holder:
        await holder.execute(select(func.pg_advisory_xact_lock(COPIES_LOCK)))

        async def ready(db: AsyncSession) -> int:
            return await copies.copy_ready(db, key, size_bytes=1, etag='"1-1"')

        async def failed(db: AsyncSession) -> int:
            return await copies.copy_failed(db, key, "copy_failed")

        for report in (ready, failed):
            async with sessions() as db:
                await db.execute(text("SET LOCAL lock_timeout = '200ms'"))
                with pytest.raises(DBAPIError, match="lock timeout"):
                    await report(db)
        await holder.rollback()
    assert (await _row(sessions, body["id"])).state == DownloadState.PREPARING


async def test_progress_is_stored_in_steps(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    publisher: RecordingPublisher,
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(films.hevc), quality="low")).json()
    key = str((await _row(sessions, body["id"])).copy_key)
    publisher.events.clear()
    async with sessions() as db:
        counts = [
            await copies.copy_progress(db, key, value)
            for value in (0.123, 0.124, float("nan"), float("inf"), 2.0, -1.0)
        ]
        await db.commit()
    assert counts == [1, 0, 0, 0, 1, 1]
    assert [event.data["progress"] for event in publisher.events] == [0.12, 1.0, 0.0]
    assert (await _row(sessions, body["id"])).progress == 0.0


async def test_a_download_that_missed_the_end_of_its_copy_is_settled(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    made = (await _create(client, viewer, item_id=str(films.hevc), quality="low")).json()
    lost = (await _create(client, viewer, item_id=str(films.short), quality="low")).json()
    hevc_job, short_job = await _copy_jobs(sessions)
    # The hevc copy is made while no reporter listens; the short one's job fails.
    set_copy_reporter(None)
    await _run_copy(sessions, settings, hevc_job)
    await _finish_job(sessions, hevc_job, JobState.SUCCEEDED)
    await _finish_job(sessions, short_job, JobState.FAILED)

    listed = (await client.get(DOWNLOADS, headers=viewer)).json()["items"]
    states = {item["id"]: (item["state"], item["error_code"]) for item in listed}
    assert states == {made["id"]: ("ready", None), lost["id"]: ("failed", "copy_failed")}
    one = (await client.get(f"{DOWNLOADS}/{made['id']}", headers=viewer)).json()
    assert one["etag"] is not None
    assert (await client.get(made["url"], headers=viewer)).status_code == 200


async def test_an_expired_copy_is_not_served_and_a_new_download_takes_it(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(films.hevc), quality="low")).json()
    [job] = await _copy_jobs(sessions)
    await _run_copy(sessions, settings, job)
    async with sessions() as db:
        await db.execute(
            update(OfflineDownload)
            .where(OfflineDownload.id == uuid.UUID(body["id"]))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()
        assert await DownloadCopyReporter().wanted_keys(db) == set()

    expired = (await client.get(f"{DOWNLOADS}/{body['id']}", headers=viewer)).json()
    assert expired["state"] == "expired"
    refused = await client.get(body["url"], headers=viewer)
    assert (refused.status_code, refused.json()["state"]) == (409, "expired")

    # While the copy is still there, a new download takes it at once.
    again = await _create(client, viewer, item_id=str(films.hevc), quality="low")
    assert again.status_code == 201
    assert again.json()["id"] != body["id"]
    assert again.json()["state"] == "ready"


async def test_requests_keep_a_copy_for_seven_more_days(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(films.hevc), quality="low")).json()
    [job] = await _copy_jobs(sessions)
    await _run_copy(sessions, settings, job)
    soon = datetime.now(UTC) + timedelta(hours=1)
    async with sessions() as db:
        await db.execute(
            update(OfflineDownload)
            .where(OfflineDownload.id == uuid.UUID(body["id"]))
            .values(expires_at=soon)
        )
        await db.commit()
    assert (await client.head(body["url"], headers=viewer)).status_code == 200
    row = await _row(sessions, body["id"])
    assert row.expires_at is not None
    assert row.expires_at > datetime.now(UTC) + timedelta(days=6, hours=23)


async def test_a_lost_copy_is_made_again(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = (
        await _create(
            client, viewer, item_id=str(films.hevc), quality="low", capabilities=HEVC_PLAYER
        )
    ).json()
    [job] = await _copy_jobs(sessions)
    await _run_copy(sessions, settings, job)
    await _finish_job(sessions, job, JobState.SUCCEEDED)
    row = await _row(sessions, body["id"])
    shutil.rmtree(transcode_root(settings) / COPY_FOLDER / str(row.copy_key))

    lost = await client.get(body["url"], headers=viewer)
    assert (lost.status_code, lost.json()["state"]) == (409, "preparing")
    first, second = await _copy_jobs(sessions)
    assert second.idempotency_key == first.idempotency_key
    assert second.state == JobState.QUEUED
    again = await _row(sessions, body["id"])
    # Asked for with the same capabilities, so it is the same copy.
    assert (again.state, again.copy_key) == (DownloadState.PREPARING, row.copy_key)
    await _run_copy(sessions, settings, second)
    assert (await client.get(body["url"], headers=viewer)).status_code == 200


async def test_copies_that_cannot_be_made_or_wait(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await select_profile(client, viewer)
    refused = await _create(
        client, viewer, item_id=str(films.hevc), quality="high", capabilities=VP9_ONLY
    )
    assert (refused.status_code, refused.json()["code"]) == (422, "copy_not_possible")

    async def busy(*_: Any, **__: Any) -> None:
        raise CopiesBusyError

    monkeypatch.setattr(downloads_service, "request_download_copy", busy)
    waiting = await _create(client, viewer, item_id=str(films.hevc), quality="high")
    assert (waiting.status_code, waiting.json()["code"]) == (429, "copies_busy")
    assert waiting.headers["retry-after"] == "300"

    async def failed(*_: Any, **__: Any) -> None:
        raise CopyFailedError

    monkeypatch.setattr(downloads_service, "request_download_copy", failed)
    again = await _create(client, viewer, item_id=str(films.hevc), quality="high")
    assert (again.status_code, again.json()["code"]) == (409, "copy_failed")
    listed = (await client.get(DOWNLOADS, headers=viewer)).json()["items"]
    assert listed == []


def test_the_reporter_is_registered_when_job_types_load() -> None:
    # A fresh process, as a worker starts: loading the job types registers it.
    script = (
        "from framehall.jobs.registry import load_job_types\n"
        "from framehall.media.streaming import copy_jobs\n"
        "load_job_types()\n"
        "print(type(copy_jobs._reporter).__name__)\n"
    )
    done = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, timeout=120
    )
    assert done.stdout.strip() == "DownloadCopyReporter"


def test_every_quality_but_original_is_a_copy_quality() -> None:
    assert {quality.value for quality in DownloadQuality} - {"original"} == {
        quality.value for quality in CopyQuality
    }


@pytest.mark.parametrize(
    ("quality", "key", "code"),
    [
        ("original", "0" * 32, None),  # the original has no copy
        ("low", None, None),  # a copy quality needs its key
        ("low", "G" * 32, None),
        ("low", "0" * 32, "Not A Code"),
    ],
)
async def test_the_table_refuses_downloads_without_a_proper_copy(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    quality: str,
    key: str | None,
    code: str | None,
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(films.hevc))).json()
    row = await _row(sessions, body["id"])
    async with sessions() as db:
        with pytest.raises(IntegrityError):
            await db.execute(
                insert(OfflineDownload).values(
                    account_id=row.account_id,
                    profile_id=row.profile_id,
                    item_id=row.item_id,
                    version_id=row.version_id,
                    quality=DownloadQuality(quality),
                    state=DownloadState.PREPARING,
                    copy_key=key,
                    error_code=code,
                )
            )
