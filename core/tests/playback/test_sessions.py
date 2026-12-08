"""Playback sessions: start, limits, ending, progress and stop (``/api/v1/playback``)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.auth.rate_limit import RateLimitedError, RateLimiter
from framehall.config import Settings
from framehall.events.types import PLAYBACK_SESSION_ENDED
from framehall.jobs.models import Job, JobState
from framehall.jobs.service import enqueue
from framehall.library.jobs import KEYFRAMES, KeyframesPayload, KeyframesResult
from framehall.library.models import MediaVersion, MediaVersionKeyframes
from framehall.media import SegmentPlan, fixed_segment_plan
from framehall.playback import service as playback_service
from framehall.playback.ending import end_stale_sessions
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from framehall.playback.tokens import (
    STREAM_MISSES_PER_CLIENT,
    resolve_stream,
    resolve_stream_request,
)
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, login
from tests.playback.conftest import (
    HEVC_PLAYER,
    Movies,
    RecordingPublisher,
    Sessions,
    from_hints,
    news,
    run_job,
    select_profile,
    start,
)


async def _row(sessions: Sessions, session_id: str | uuid.UUID) -> PlaybackSession:
    async with sessions() as db:
        return await db.get_one(PlaybackSession, uuid.UUID(str(session_id)))


def _token(url: str) -> tuple[uuid.UUID, str]:
    parts = url.split("/")
    assert parts[:4] == ["", "api", "v1", "stream"]
    return uuid.UUID(parts[4]), parts[5]


async def test_a_direct_play_session(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    profile_id = await select_profile(client, viewer)
    response = await start(client, viewer, item_id=str(movies.hook), start_seconds=0.5)
    assert response.status_code == 201, response.text
    body = response.json()
    # Without capabilities: the baseline plays the MP4 (H.264, AAC) directly.
    assert (body["mode"], body["delivery"]) == ("direct_play", "file")
    assert body["version_id"] == str(movies.hook_mp4)
    assert body["reasons"] == []
    assert body["decision"]["mode"] == "direct_play"
    assert body["start_seconds"] == 0.5
    session_id, token = _token(body["url"])
    assert str(session_id) == body["id"]
    assert body["url"].endswith("/file.mp4")
    assert token.startswith("fhp_")
    assert len(token) == 47

    row = await _row(sessions, session_id)
    # Only the hash is stored (ST-2), bound to the profile and sign-in session.
    assert row.token_hash == hashlib.sha256(token.encode()).digest()
    assert token not in repr(row.__dict__)
    assert str(row.profile_id) == profile_id
    assert row.state == PlaybackState.ACTIVE
    assert row.plan is None
    assert row.output_dir is None
    duration = body["duration_seconds"]
    lifetime = row.expires_at - row.created_at
    assert timedelta(hours=4) < lifetime <= timedelta(hours=4, seconds=duration + 5)

    async with sessions() as db:
        assert (await resolve_stream(db, session_id, token)) is not None
        wrong = "fhp_" + "A" * 43
        assert await resolve_stream(db, session_id, wrong) is None
        assert await resolve_stream(db, uuid.uuid4(), token) is None
        assert await resolve_stream(db, session_id, token[:-1]) is None


async def test_versions_modes_and_plans(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    sessions: Sessions,
    settings: Settings,
    db_engine: AsyncEngine,
) -> None:
    await select_profile(client, viewer)
    started: list[uuid.UUID] = []

    async def starter(db: Any, session: PlaybackSession) -> uuid.UUID:
        started.append(session.id)
        job = await enqueue(
            db, KEYFRAMES, KeyframesPayload(version_id=session.version_id, file_fingerprint="x")
        )
        return job.id

    playback_service.set_run_starter(starter)

    # The baseline cannot decode HEVC: the Matroska version is transcoded into HLS.
    response = await start(
        client, viewer, item_id=str(movies.hook), version_id=str(movies.hook_mkv)
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["mode"], body["delivery"]) == ("transcode", "hls")
    assert body["url"].endswith("/master.m3u8")
    codes = {reason["code"] for reason in body["reasons"]}
    assert "video_codec_unsupported" in codes
    # Text subtitles of the file (SRT and the forced ASS) as WebVTT.
    subtitles = body["subtitles"]
    assert [(s["language"], s["forced"], s["format"]) for s in subtitles] == [
        ("eng", False, "webvtt"),
        ("deu", True, "webvtt"),
    ]
    base = body["url"].rsplit("/", 1)[0]
    assert subtitles[0]["url"] == f"{base}/subtitles/{subtitles[0]['index']}.vtt"
    row = await _row(sessions, body["id"])
    assert row.state == PlaybackState.STARTING
    assert row.output_dir == body["id"]
    assert row.plan is not None
    assert row.plan["segment_seconds"] == 6
    assert started == [row.id]
    assert row.transcode_job_id is not None

    # A player that decodes HEVC gets the version that needs the least work.
    response = await start(client, viewer, item_id=str(movies.hook), capabilities=HEVC_PLAYER)
    assert response.json()["mode"] == "direct_play"  # the MP4 still wins
    # Copying the Matroska video needs its keyframes: they are read first.
    response = await start(
        client,
        viewer,
        item_id=str(movies.hook),
        version_id=str(movies.hook_mkv),
        capabilities=HEVC_PLAYER,
    )
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "playback_preparing"
    assert response.headers["Retry-After"] == "5"
    async with sessions() as db:
        version = await db.get_one(MediaVersion, movies.hook_mkv)
        job = await db.scalar(
            select(Job).where(
                Job.type == KEYFRAMES.name,
                Job.idempotency_key == f"keyframes:{version.id}:{version.fingerprint}",
            )
        )
        assert job is not None
        assert job.state == JobState.QUEUED
        fingerprint = version.fingerprint
    result = await run_job(
        sessions,
        settings,
        KEYFRAMES,
        KeyframesPayload(version_id=movies.hook_mkv, file_fingerprint=fingerprint),
    )
    assert isinstance(result, KeyframesResult)
    assert result.stored
    response = await start(
        client,
        viewer,
        item_id=str(movies.hook),
        version_id=str(movies.hook_mkv),
        capabilities=HEVC_PLAYER,
    )
    assert response.status_code == 201, response.text
    assert response.json()["mode"] in {"remux", "direct_stream"}
    row = await _row(sessions, response.json()["id"])
    async with sessions() as db:
        keyframes = await db.get_one(MediaVersionKeyframes, movies.hook_mkv)
    assert row.plan is not None
    assert row.plan["starts"][0] == pytest.approx(keyframes.times[0], abs=0.5)

    # Stored keyframes of an earlier file are not used.
    async with sessions() as db:
        await db.execute(
            update(MediaVersion).where(MediaVersion.id == movies.hook_mkv).values(mtime_ns=1)
        )
        await db.commit()
    response = await start(
        client,
        viewer,
        item_id=str(movies.hook),
        version_id=str(movies.hook_mkv),
        capabilities=HEVC_PLAYER,
    )
    assert response.json()["code"] == "playback_preparing"


async def test_copied_video_with_dense_keyframes_is_transcoded(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A copied segment is one open file per keyframe piece: a file needing
    more pieces per segment than the cap is planned as a transcode of the
    same version, with a fixed plan (Security RN-1)."""
    await select_profile(client, viewer)
    async with sessions() as db:
        fingerprint = (await db.get_one(MediaVersion, movies.hook_mkv)).fingerprint
    result = await run_job(
        sessions,
        settings,
        KEYFRAMES,
        KeyframesPayload(version_id=movies.hook_mkv, file_fingerprint=fingerprint),
    )
    assert isinstance(result, KeyframesResult)
    assert result.stored
    monkeypatch.setattr(playback_service, "MAX_PIECES_PER_SEGMENT", 0)

    response = await start(
        client,
        viewer,
        item_id=str(movies.hook),
        version_id=str(movies.hook_mkv),
        capabilities=HEVC_PLAYER,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["mode"], body["delivery"]) == ("transcode", "hls")
    assert [reason["code"] for reason in body["reasons"]].count("video_keyframes_too_dense") == 1
    assert body["decision"]["video"]["action"] == "transcode"
    row = await _row(sessions, body["id"])
    assert row.version_id == movies.hook_mkv
    assert row.mode.value == "transcode"
    assert row.decision["video"]["action"] == "transcode"
    assert row.plan is not None
    assert SegmentPlan.model_validate(row.plan) == fixed_segment_plan(body["duration_seconds"], 6)


async def test_refusals(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    create_user: UserFactory,
) -> None:
    # Watch progress and playback belong to a profile.
    response = await start(client, viewer, item_id=str(movies.hook))
    assert (response.status_code, response.json()["code"]) == (409, "profile_required")
    await select_profile(client, viewer)
    cases: list[tuple[dict[str, Any], int, str]] = [
        ({"item_id": str(uuid.uuid4())}, 404, "item_not_found"),
        ({"item_id": str(movies.library_id)}, 404, "item_not_found"),
        ({"item_id": str(movies.hook), "version_id": str(uuid.uuid4())}, 404, "version_not_found"),
        (
            {"item_id": str(movies.alien), "version_id": str(movies.hook_mp4)},
            404,
            "version_not_found",
        ),
        (
            {"item_id": str(movies.hook), "request": {"audio_stream_index": 9}},
            422,
            "playback_stream_not_found",
        ),
        ({"item_id": str(movies.hook), "start_seconds": -1}, 422, "validation_error"),
        ({"item_id": str(movies.hook), "unknown": 1}, 422, "validation_error"),
        (
            {"item_id": str(movies.hook), "capabilities": {"containers": [], "hls": False}},
            422,
            "playback_not_possible",
        ),
    ]
    for body, status, code in cases:
        response = await start(client, viewer, **body)
        assert (response.status_code, response.json()["code"]) == (status, code), body
    response = await start(
        client, viewer, item_id=str(movies.hook), capabilities={"containers": [], "hls": False}
    )
    assert response.json()["reasons"]  # why nothing works
    assert {"code", "stream_index", "message"} <= set(response.json()["reasons"][0])

    # A child account never sees the film rated 16: the same 404 as a missing item.
    await create_user("kim", role=UserRole.CHILD)
    child = bearer((await login(client, "kim"))["access_token"])
    await select_profile(client, child)
    response = await start(client, child, item_id=str(movies.alien))
    assert (response.status_code, response.json()["code"]) == (404, "item_not_found")
    assert (await start(client, child, item_id=str(movies.hook))).status_code == 404  # unrated

    assert (await start(client, {}, item_id=str(movies.hook))).status_code == 401


async def test_limits(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    admin: dict[str, str],
    movies: Movies,
    sessions: Sessions,
) -> None:
    await select_profile(client, viewer)
    ids = []
    for _ in range(playback_service.MAX_SESSIONS_PER_ACCOUNT):
        response = await start(client, viewer, item_id=str(movies.hook))
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])
    response = await start(client, viewer, item_id=str(movies.hook))
    assert (response.status_code, response.json()["code"]) == (429, "playback_session_limit")
    # Changing the audio track replaces a session instead.
    response = await start(client, viewer, item_id=str(movies.hook), replaces=ids[0])
    assert response.status_code == 201, response.text
    old = await _row(sessions, ids[0])
    assert (old.state, old.ended_reason) == (PlaybackState.ENDED, EndedReason.REPLACED)
    # Another account's session cannot be replaced: the limit still applies.
    await select_profile(client, admin)
    other = (await start(client, admin, item_id=str(movies.hook))).json()["id"]
    response = await start(client, viewer, item_id=str(movies.hook), replaces=other)
    assert response.status_code == 429
    assert (await _row(sessions, other)).state == PlaybackState.ACTIVE

    # Transcodes are limited per server; Direct Play is not.
    for session_id in ids[1:]:
        assert (
            await client.delete(f"/api/v1/playback/sessions/{session_id}", headers=viewer)
        ).status_code == 204
    transcode = {"item_id": str(movies.hook), "version_id": str(movies.hook_mkv)}
    for _ in range(playback_service.MAX_TRANSCODES):
        assert (await start(client, viewer, **transcode)).status_code == 201
    response = await start(client, admin, **transcode)
    assert (response.status_code, response.json()["code"]) == (503, "transcode_capacity")
    assert response.headers["Retry-After"] == "30"
    assert (await start(client, admin, item_id=str(movies.hook))).status_code == 201


async def test_switching_profile_or_signing_out_ends_sessions(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    movies: Movies,
    sessions: Sessions,
    publisher: RecordingPublisher,
    db_engine: AsyncEngine,
) -> None:
    await select_profile(client, admin)
    response = await client.post(
        "/api/v1/profiles",
        json={"display_name": "Kind", "is_child": True, "max_age_rating": 6},
        headers=admin,
    )
    assert response.status_code == 201, response.text

    body = (await start(client, admin, item_id=str(movies.hook))).json()
    session_id, token = _token(body["url"])
    await select_profile(client, admin, "Kind")  # ST-5
    row = await _row(sessions, session_id)
    assert (row.state, row.ended_reason) == (PlaybackState.ENDED, EndedReason.PROFILE_CHANGED)
    async with sessions() as db:
        assert await resolve_stream(db, session_id, token) is None
    response = await client.post(
        f"/api/v1/playback/sessions/{session_id}/progress",
        json={"position_seconds": 1, "state": "playing"},
        headers=admin,
    )
    assert (response.status_code, response.json()["code"]) == (410, "playback_session_ended")
    assert response.json()["reason"] == "profile_changed"

    # Signing out ends the sessions of that sign-in and cancels their runs (ST-4).
    await select_profile(client, admin, "Adam")
    job_id: uuid.UUID | None = None

    async def starter(db: Any, session: PlaybackSession) -> uuid.UUID:
        nonlocal job_id
        job = await enqueue(
            db, KEYFRAMES, KeyframesPayload(version_id=session.version_id, file_fingerprint="y")
        )
        job_id = job.id
        return job.id

    playback_service.set_run_starter(starter)
    body = (
        await start(client, admin, item_id=str(movies.hook), version_id=str(movies.hook_mkv))
    ).json()
    session_id, token = _token(body["url"])
    assert (await client.post("/api/v1/auth/logout", headers=admin)).status_code == 204
    row = await _row(sessions, session_id)
    assert (row.state, row.ended_reason) == (PlaybackState.ENDED, EndedReason.SIGNED_OUT)
    async with sessions() as db:
        job = await db.get_one(Job, job_id)
        assert job.state == JobState.CANCELLED
        assert await resolve_stream(db, session_id, token) is None


async def test_a_stricter_profile_limit_ends_its_sessions(
    client: httpx.AsyncClient, admin: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    profile_id = await select_profile(client, admin)
    alien = (await start(client, admin, item_id=str(movies.alien))).json()
    url = f"/api/v1/profiles/{profile_id}"
    response = await client.patch(url, json={"max_age_rating": 12}, headers=admin)
    assert response.status_code == 200, response.text
    row = await _row(sessions, alien["id"])
    assert (row.state, row.ended_reason) == (PlaybackState.ENDED, EndedReason.PROFILE_CHANGED)
    # A looser limit leaves what plays alone.
    hook = (await start(client, admin, item_id=str(movies.hook))).json()
    response = await client.patch(url, json={"max_age_rating": 18}, headers=admin)
    assert response.status_code == 200, response.text
    assert (await _row(sessions, hook["id"])).state == PlaybackState.ACTIVE


async def test_ended_event_goes_to_the_sign_in_session(
    db_engine: AsyncEngine,
    sessions: Sessions,
    publisher: RecordingPublisher,
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
) -> None:
    from framehall.playback.ending import end_for_profile

    await select_profile(client, viewer)
    body = (await start(client, viewer, item_id=str(movies.hook))).json()
    row = await _row(sessions, body["id"])
    async with sessions() as db:
        ended = await end_for_profile(db, row.profile_id)
        await db.commit()
    assert [session.id for session in ended] == [row.id]
    [event] = [e for e in publisher.events if e.type == PLAYBACK_SESSION_ENDED]
    assert event.data == {"session_id": row.id, "reason": "profile_changed"}
    assert event.audience.sessions == frozenset({row.auth_session_id})
    # The transcoder's sweep ends sessions too: Core makes the same event from
    # its hint, reading the row (Security CONT-06).
    [rebuilt] = await from_hints(db_engine, "transcode", [event])
    assert news(rebuilt) == news(event)


async def test_progress_and_stop(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    admin: dict[str, str],
    movies: Movies,
    sessions: Sessions,
) -> None:
    await select_profile(client, viewer)
    body = (await start(client, viewer, item_id=str(movies.hook))).json()
    url = f"/api/v1/playback/sessions/{body['id']}"
    before = (await _row(sessions, body["id"])).last_request_at
    response = await client.post(
        f"{url}/progress", json={"position_seconds": 1.5, "state": "paused"}, headers=viewer
    )
    assert response.status_code == 204, response.text
    row = await _row(sessions, body["id"])
    assert (row.position_seconds, row.player_state) == (1.5, "paused")
    assert row.last_request_at >= before
    item = (await client.get(f"/api/v1/items/{movies.hook}", headers=viewer)).json()
    assert item["progress"]["position_seconds"] == 1.5

    for bad in ({"position_seconds": -1, "state": "playing"}, {"position_seconds": 1}):
        assert (await client.post(f"{url}/progress", json=bad, headers=viewer)).status_code == 422
    # Another account's session does not exist for this caller.
    await select_profile(client, admin)
    assert (await client.delete(url, headers=admin)).status_code == 404
    response = await client.post(
        f"{url}/progress", json={"position_seconds": 2, "state": "playing"}, headers=admin
    )
    assert response.status_code == 404

    assert (await client.delete(url, headers=viewer)).status_code == 204
    row = await _row(sessions, body["id"])
    assert (row.state, row.ended_reason) == (PlaybackState.ENDED, EndedReason.STOPPED)
    assert (await client.delete(url, headers=viewer)).status_code == 204  # already stopped
    response = await client.post(
        f"{url}/progress", json={"position_seconds": 2, "state": "playing"}, headers=viewer
    )
    assert (response.status_code, response.json()["reason"]) == (410, "stopped")


async def test_stale_sessions_end(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    await select_profile(client, viewer)
    ids = [(await start(client, viewer, item_id=str(movies.hook))).json()["id"] for _ in range(3)]
    expired, idle, fresh = (uuid.UUID(value) for value in ids)
    now = datetime.now(UTC)
    async with sessions() as db:
        await db.execute(
            update(PlaybackSession)
            .where(PlaybackSession.id == expired)
            .values(created_at=now - timedelta(hours=9), expires_at=now - timedelta(seconds=1))
        )
        await db.execute(
            update(PlaybackSession)
            .where(PlaybackSession.id == idle)
            .values(last_request_at=now - timedelta(minutes=31))
        )
        await db.commit()
        ended = {session.id: session.reason for session in await end_stale_sessions(db)}
        await db.commit()
    assert ended == {expired: EndedReason.EXPIRED, idle: EndedReason.IDLE}
    assert (await _row(sessions, fresh)).state == PlaybackState.ACTIVE
    response = await client.post(
        f"/api/v1/playback/sessions/{idle}/progress",
        json={"position_seconds": 1, "state": "playing"},
        headers=viewer,
    )
    assert response.json()["reason"] == "idle"


async def test_stream_misses_are_limited_per_client(
    app: Any,
    movies: Movies,
    sessions: Sessions,
    client: httpx.AsyncClient,
    viewer: dict[str, str],
) -> None:
    await select_profile(client, viewer)
    body = (await start(client, viewer, item_id=str(movies.hook))).json()
    session_id, token = _token(body["url"])
    limiter: RateLimiter = app.state.rate_limiter
    async with sessions() as db:
        assert await resolve_stream_request(db, limiter, "1.2.3.4", session_id, token)
        for _ in range(STREAM_MISSES_PER_CLIENT.attempts):
            assert await resolve_stream_request(db, limiter, "1.2.3.4", session_id, "fhp_x") is None
        with pytest.raises(RateLimitedError):
            await resolve_stream_request(db, limiter, "1.2.3.4", session_id, "fhp_x")
        # A valid token is still served: other devices behind the same address keep
        # playing while one player retries an ended session (Security PB-2).
        assert await resolve_stream_request(db, limiter, "1.2.3.4", session_id, token)
        # Another client's misses are counted on their own.
        assert await resolve_stream_request(db, limiter, "5.6.7.8", session_id, "fhp_x") is None


async def test_resolve_checks_the_sign_in_on_every_request(
    client: httpx.AsyncClient, admin: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    """Even before a session row is ended, its stream stops with its sign-in (ST-4, ST-5)."""
    from framehall.auth.models import AuthSession
    from framehall.profiles.models import Profile

    await select_profile(client, admin)
    body = (await start(client, admin, item_id=str(movies.hook))).json()
    session_id, token = _token(body["url"])
    row = await _row(sessions, session_id)
    now = datetime.now(UTC)
    async with sessions() as db:
        other = Profile(user_id=row.account_id, display_name="Zweit")
        db.add(other)
        await db.flush()
        other_id = other.id
        await db.commit()
    changes: list[tuple[type[Any], dict[str, Any]]] = [
        (AuthSession, {"profile_id": other_id}),
        (AuthSession, {"revoked_at": now, "revoked_reason": "logout"}),
        (AuthSession, {"refresh_expires_at": now - timedelta(seconds=1)}),
        (PlaybackSession, {"last_request_at": now - timedelta(minutes=31)}),
        (
            PlaybackSession,
            {"created_at": now - timedelta(hours=9), "expires_at": now - timedelta(seconds=1)},
        ),
    ]
    for model, values in changes:
        async with sessions() as db:
            target = row.auth_session_id if model is AuthSession else row.id
            originals = {name: getattr(await db.get_one(model, target), name) for name in values}
            await db.execute(update(model).where(model.id == target).values(**values))
            assert await resolve_stream(db, session_id, token) is None, values
            await db.execute(update(model).where(model.id == target).values(**originals))
            assert await resolve_stream(db, session_id, token) is not None
            await db.commit()
