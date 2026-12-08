"""The ``library.keyframes`` job, and sessions ended by a password change."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx
from sqlalchemy import func, select, update

from framehall.config import Settings
from framehall.jobs.models import Job, JobState
from framehall.library.jobs import KEYFRAMES, KeyframesPayload, KeyframesResult
from framehall.library.models import MediaVersion, MediaVersionKeyframes
from framehall.media import KeyframeSource
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from tests.accounts import PASSWORD, bearer, login
from tests.playback.conftest import (
    HEVC_PLAYER,
    Movies,
    Sessions,
    run_job,
    scan,
    select_profile,
    start,
)


async def _keyframe_jobs(sessions: Sessions) -> dict[uuid.UUID, Job]:
    async with sessions() as db:
        jobs = await db.scalars(select(Job).where(Job.type == KEYFRAMES.name))
        return {uuid.UUID(job.payload["version_id"]): job for job in jobs}


async def _run(
    sessions: Sessions, settings: Settings, payload: KeyframesPayload
) -> KeyframesResult:
    result = await run_job(sessions, settings, KEYFRAMES, payload)
    assert isinstance(result, KeyframesResult)
    return result


async def test_the_scan_queues_keyframes_and_the_job_stores_them(
    movies: Movies, sessions: Sessions, settings: Settings, media_dir: Path
) -> None:
    # Every analysed version with video gets a job, keyed by its file.
    jobs = await _keyframe_jobs(sessions)
    async with sessions() as db:
        versions = {v.id: v for v in await db.scalars(select(MediaVersion))}
    assert set(jobs) == set(versions)
    for version_id, job in jobs.items():
        fingerprint = versions[version_id].fingerprint
        assert job.idempotency_key == f"keyframes:{version_id}:{fingerprint}"
        assert job.queue == "media"

    mkv = versions[movies.hook_mkv]
    payload = KeyframesPayload(version_id=mkv.id, file_fingerprint=mkv.fingerprint)
    result = await _run(sessions, settings, payload)
    assert result.stored
    assert result.keyframes >= 1
    async with sessions() as db:
        stored = await db.get_one(MediaVersionKeyframes, mkv.id)
        assert stored.file_fingerprint == mkv.fingerprint
        assert stored.source in {KeyframeSource.INDEX, KeyframeSource.PACKETS}
        assert stored.times == sorted(stored.times)
        assert set(stored.stream_starts) >= {"0"}
    assert (await _run(sessions, settings, payload)).skipped == "already_stored"

    # Nothing is read for a removed version, a changed file or a root outside
    # the media folders.
    gone = KeyframesPayload(version_id=uuid.uuid4(), file_fingerprint="1:1")
    assert (await _run(sessions, settings, gone)).skipped == "version_gone"
    old = KeyframesPayload(version_id=mkv.id, file_fingerprint="1:1")
    assert (await _run(sessions, settings, old)).skipped == "file_changed"
    mp4 = versions[movies.hook_mp4]
    elsewhere = settings.model_copy(update={"media_roots": [media_dir / "nowhere"]})
    result = await _run(
        sessions,
        elsewhere,
        KeyframesPayload(version_id=mp4.id, file_fingerprint=mp4.fingerprint),
    )
    assert result.skipped == "root_unavailable"


async def test_a_replaced_file_drops_its_keyframes(
    movies: Movies, sessions: Sessions, settings: Settings, media_dir: Path
) -> None:
    async with sessions() as db:
        mkv = await db.get_one(MediaVersion, movies.hook_mkv)
    await _run(
        sessions,
        settings,
        KeyframesPayload(version_id=mkv.id, file_fingerprint=mkv.fingerprint),
    )
    path = media_dir / "Filme" / "Hook (1991)" / "Hook (1991) - 2160p.mkv"
    os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    await scan(sessions, settings, movies.library_id)
    async with sessions() as db:
        assert await db.get(MediaVersionKeyframes, mkv.id) is None
        changed = await db.get_one(MediaVersion, mkv.id)
    jobs = await _keyframe_jobs(sessions)
    assert jobs[mkv.id].idempotency_key == f"keyframes:{mkv.id}:{changed.fingerprint}"
    assert changed.fingerprint != mkv.fingerprint


async def test_a_failed_keyframe_read_is_not_queued_again(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    sessions: Sessions,
    settings: Settings,
) -> None:
    """Security PB-3: a player following Retry-After does not queue a full read
    of the file every few seconds once a read has failed."""
    await select_profile(client, viewer)

    async def play() -> httpx.Response:
        return await start(
            client,
            viewer,
            item_id=str(movies.hook),
            version_id=str(movies.hook_mkv),
            capabilities=HEVC_PLAYER,
        )

    async def reads() -> list[Job]:
        async with sessions() as db:
            return list(
                await db.scalars(
                    select(Job)
                    .where(
                        Job.type == KEYFRAMES.name,
                        Job.payload["version_id"].astext == str(movies.hook_mkv),
                    )
                    .order_by(Job.created_at)
                )
            )

    async def finish(state: JobState, **values: object) -> None:
        async with sessions() as db:
            await db.execute(
                update(Job)
                .where(Job.id == (await reads())[-1].id)
                .values(state=state, finished_at=func.now(), **values)
            )
            await db.commit()

    assert (await play()).json()["code"] == "playback_preparing"
    assert len(await reads()) == 1
    # A read that is still to come is waited for; a cancelled one is queued again.
    await finish(JobState.CANCELLED)
    assert (await play()).json()["code"] == "playback_preparing"
    assert len(await reads()) == 2

    # The read fails for good: starting again answers that and queues nothing.
    await finish(JobState.FAILED, error={"type": "invalid_data", "message": "unreadable"})
    for _ in range(3):
        response = await play()
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "keyframes_unavailable"
    assert len(await reads()) == 2

    # A normal scan leaves the unchanged file alone; scanning everything again
    # (an administrator's full scan) queues one more read, which is waited for.
    await scan(sessions, settings, movies.library_id)
    assert len(await reads()) == 2
    await scan(sessions, settings, movies.library_id, full=True)
    assert len(await reads()) == 3
    assert (await play()).json()["code"] == "playback_preparing"
    assert len(await reads()) == 3


async def test_a_password_change_ends_the_other_sign_ins_sessions(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    await select_profile(client, viewer)
    playing = (await start(client, viewer, item_id=str(movies.hook))).json()
    second = bearer((await login(client, "anna", device_name="Phone"))["access_token"])
    response = await client.post(
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": "a brand new passphrase 42"},
        headers=second,
    )
    assert response.status_code == 204, response.text
    async with sessions() as db:
        row = await db.get_one(PlaybackSession, uuid.UUID(playing["id"]))
    assert (row.state, row.ended_reason) == (PlaybackState.ENDED, EndedReason.SIGNED_OUT)
