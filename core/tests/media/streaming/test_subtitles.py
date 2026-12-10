"""Subtitles of playback sessions: WebVTT conversion on the transcode worker, served by Core."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select, update

from framehall.config import Settings
from framehall.jobs.models import Job, JobState
from framehall.jobs.types import PermanentJobError
from framehall.library.models import MediaVersion
from framehall.media import TranscodeError
from framehall.media.streaming import jobs as stream_jobs
from framehall.media.streaming import router as stream_router
from framehall.media.streaming.jobs import (
    SUBTITLE_PRIORITY,
    SUBTITLES,
    SWEEP,
    SubtitlesBusyError,
    SubtitlesFailedError,
    SubtitlesPayload,
    SubtitlesResult,
    SweepPayload,
    SweepResult,
)
from framehall.media.streaming.router import SLOTS
from framehall.media.streaming.streams import transcode_root
from framehall.media.streaming.subtitles import (
    TIMESTAMP_MAP,
    publish_subtitles,
    subtitle_key,
    subtitles_converted,
    work_directory,
)
from framehall.playback.ending import end_sessions
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from framehall.users.models import User
from tests.accounts import UserFactory
from tests.media.streaming.conftest import (
    Films,
    job_row,
    run_stream_job,
    run_subtitles_job,
    select_profile,
    session_row,
    start_session,
)
from tests.playback.conftest import Sessions, job_context, run_job

STREAM_HEADERS = {"referrer-policy": "no-referrer", "x-content-type-options": "nosniff"}


@pytest.fixture
def quick_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requests give up after a second and a half instead of thirty."""
    monkeypatch.setattr(stream_router, "MAX_WAIT_SECONDS", 1.5)


def _base(url: str) -> str:
    return url.rsplit("/", 1)[0]


async def _version(sessions: Sessions, item_id: uuid.UUID) -> MediaVersion:
    async with sessions() as db:
        found = await db.scalar(select(MediaVersion).where(MediaVersion.item_id == item_id))
        assert found is not None
        return found


async def _account(sessions: Sessions, username: str = "anna") -> uuid.UUID:
    async with sessions() as db:
        found = await db.scalar(select(User.id).where(User.username == username))
        assert found is not None
        return found


async def _end_sessions(sessions: Sessions) -> None:
    async with sessions() as db:
        await end_sessions(db, PlaybackSession.state != PlaybackState.ENDED, EndedReason.STOPPED)
        await db.commit()


async def _subtitle_jobs(sessions: Sessions) -> list[Job]:
    async with sessions() as db:
        return list(
            await db.scalars(select(Job).where(Job.type == SUBTITLES.name).order_by(Job.id))
        )


async def test_hls_sessions_offer_their_text_subtitles(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.hevc))
    assert (body["mode"], body["delivery"]) == ("transcode", "hls")
    assert [(entry["index"], entry["format"]) for entry in body["subtitles"]] == [
        (3, "webvtt"),
        (4, "webvtt"),
    ]
    base = _base(body["url"])
    assert body["subtitles"][0]["url"] == f"{base}/subtitles/3.vtt"

    # The conversion is queued with the session, a few seconds after its run.
    version = await _version(sessions, films.hevc)
    [job] = await _subtitle_jobs(sessions)
    assert (job.queue, job.priority, job.state) == ("transcode", -10, JobState.QUEUED)
    assert job.created_by_user_id == await _account(sessions)
    assert job.payload == {"version_id": str(version.id), "key": subtitle_key(version.fingerprint)}
    assert job.run_after > datetime.now(UTC)

    row = await session_row(sessions, body["id"])
    await run_stream_job(sessions, settings, row.transcode_job_id)  # type: ignore[arg-type]
    master = await client.get(f"{base}/master.m3u8")
    assert master.status_code == 200
    renditions = [
        line
        for line in master.text.splitlines()
        if line.startswith("#EXT-X-MEDIA:TYPE=SUBTITLES")  # audio renditions come first
    ]
    assert renditions == [
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="en",LANGUAGE="en",'
        'DEFAULT=NO,AUTOSELECT=NO,FORCED=NO,URI="subtitles/3.m3u8"',
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="Deutsch (forced)",LANGUAGE="de",'
        'DEFAULT=NO,AUTOSELECT=YES,FORCED=YES,URI="subtitles/4.m3u8"',
    ]
    assert 'SUBTITLES="subs"' in master.text

    playlist = await client.get(f"{base}/subtitles/3.m3u8")
    assert playlist.status_code == 200
    assert playlist.headers["content-type"] == "application/vnd.apple.mpegurl"
    lines = playlist.text.splitlines()
    assert lines[-2:] == ["3.vtt", "#EXT-X-ENDLIST"]
    assert lines[5].startswith("#EXTINF:2.")
    assert len(await _subtitle_jobs(sessions)) == 1  # the playlist found the queued job

    result = await run_subtitles_job(sessions, settings, job.id)
    assert (result.streams, result.skipped) == ([3, 4], None)

    english = await client.get(f"{base}/subtitles/3.vtt")
    assert english.status_code == 200
    assert english.headers["content-type"] == "text/vtt; charset=utf-8"
    for name, value in STREAM_HEADERS.items():
        assert english.headers[name] == value
    # Cue times are on the file's timeline made to start at 0 (it starts at -0.021 s).
    assert english.text == (
        f"WEBVTT\n{TIMESTAMP_MAP}\n\n"
        "00:00.021 --> 00:01.021\nHello from FRAMEHALL.\n\n"
        "00:01.021 --> 00:02.021\nYour Personal Cinema.\n"
    )
    head = await client.head(f"{base}/subtitles/3.vtt")
    assert (head.status_code, head.content) == (200, b"")
    assert head.headers["content-length"] == str(len(english.content))
    german = await client.get(f"{base}/subtitles/4.vtt")
    assert "Grüße von FRAMEHALL." in german.text
    assert (await client.get(f"{base}/subtitles/4.m3u8")).status_code == 200
    assert len(await _subtitle_jobs(sessions)) == 1  # converted: nothing queued
    assert SLOTS.open(uuid.UUID(body["id"])) == 0

    for name in ("0.vtt", "1.m3u8", "9.vtt", "3.srt", "3.VTT", "٣.vtt", "03x.vtt"):
        refused = await client.get(f"{base}/subtitles/{name}")
        assert refused.status_code == 404, name
        assert refused.json()["code"] == "stream_not_found"


async def test_players_that_draw_subtitles_leave_them_out_of_hls(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client,
        viewer,
        sessions,
        settings,
        item_id=str(films.hevc),
        request={"subtitle_renditions": False},
    )
    assert [entry["index"] for entry in body["subtitles"]] == [3, 4]  # still listed
    row = await session_row(sessions, body["id"])
    await run_stream_job(sessions, settings, row.transcode_job_id)  # type: ignore[arg-type]
    base = _base(body["url"])
    master = await client.get(f"{base}/master.m3u8")
    assert master.status_code == 200
    assert "TYPE=SUBTITLES" not in master.text
    assert "SUBTITLES" not in master.text
    [job] = await _subtitle_jobs(sessions)
    await run_subtitles_job(sessions, settings, job.id)
    assert (await client.get(f"{base}/subtitles/3.vtt")).status_code == 200


async def test_direct_play_subtitles_wait_for_their_conversion(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    quick_wait: None,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.subs))
    assert (body["mode"], body["delivery"]) == ("direct_play", "file")
    assert [entry["index"] for entry in body["subtitles"]] == [2]
    assert await _subtitle_jobs(sessions) == []  # only HLS sessions convert ahead
    base = _base(body["url"])
    assert (await client.get(f"{base}/subtitles/2.m3u8")).status_code == 404

    started = time.monotonic()
    waiting = await client.get(f"{base}/subtitles/2.vtt")
    assert waiting.status_code == 503
    assert waiting.json()["code"] == "stream_not_ready"
    assert waiting.headers["retry-after"] == "2"
    assert time.monotonic() - started >= 1.4
    [job] = await _subtitle_jobs(sessions)
    assert job.run_after <= datetime.now(UTC)  # asked for: no delay
    again = await client.get(f"{base}/subtitles/2.vtt")
    assert again.status_code == 503
    assert len(await _subtitle_jobs(sessions)) == 1  # the same job

    result = await run_subtitles_job(sessions, settings, job.id)
    assert result.streams == [2]
    served = await client.get(f"{base}/subtitles/2.vtt")
    assert served.status_code == 200
    assert "Hello from FRAMEHALL." in served.text
    assert served.text.startswith(f"WEBVTT\n{TIMESTAMP_MAP}\n")
    assert SLOTS.open(uuid.UUID(body["id"])) == 0


async def test_a_waiting_subtitle_request_ended_by_a_newer_one_is_busy(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    quick_wait: None,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.subs))
    session_id = uuid.UUID(body["id"])
    # Not converted yet: the request waits for the conversion.
    waiting = asyncio.create_task(client.get(f"{_base(body['url'])}/subtitles/2.vtt"))
    for _ in range(500):  # until it holds its slot
        if SLOTS.open(session_id):
            break
        await asyncio.sleep(0.01)
    assert SLOTS.open(session_id) == 1
    newer = [SLOTS.take(session_id) for _ in range(stream_router.REQUESTS_PER_SESSION)]
    answer = await asyncio.wait_for(waiting, timeout=1.0)  # before its own wait ends
    assert answer.status_code == 503
    assert answer.json()["code"] == "stream_busy"
    for slot in newer:
        slot.release()
    assert SLOTS.open(session_id) == 0


async def test_failed_conversions(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stream_router, "MAX_WAIT_SECONDS", 6.0)
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.subs))
    base = _base(body["url"])
    version = await _version(sessions, films.subs)
    key = subtitle_key(version.fingerprint)
    cache = transcode_root(settings)

    # A conversion that ends without a result (the library folder was not
    # available): the waiting request answers 404 once the job is over.
    waiting = asyncio.create_task(client.get(f"{base}/subtitles/2.vtt"))
    jobs: list[Job] = []
    for _ in range(100):
        jobs = await _subtitle_jobs(sessions)
        if jobs:
            break
        await asyncio.sleep(0.05)
    [job] = jobs
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(state=JobState.FAILED, finished_at=datetime.now(UTC))
        )
        await db.commit()
    started = time.monotonic()
    answer = await waiting
    assert answer.status_code == 404
    assert answer.json()["code"] == "stream_not_found"
    assert time.monotonic() - started < 3  # not the whole wait

    # Not repeated for an hour (Security SB-1): refused at once, nothing queued.
    account = await _account(sessions)
    started = time.monotonic()
    paused = await client.get(f"{base}/subtitles/2.vtt")
    assert paused.status_code == 404
    assert time.monotonic() - started < 1
    with pytest.raises(SubtitlesFailedError):
        await stream_jobs_request(sessions, version, account)
    assert len(await _subtitle_jobs(sessions)) == 1
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(finished_at=datetime.now(UTC) - stream_jobs.SUBTITLE_FAILURE_PAUSE)
        )
        await db.commit()

    # FFmpeg cannot read the subtitles: none is offered until the file changes.
    async def broken(*_: object, **__: object) -> None:
        msg = "FFmpeg failed with exit status 1"
        raise TranscodeError(msg)

    monkeypatch.setattr(stream_jobs, "run_ffmpeg", broken)
    second = await stream_jobs_request(sessions, version, account)
    assert second != job.id  # the first one is over, and an hour old
    with pytest.raises(PermanentJobError) as failed:
        await run_subtitles_job(sessions, settings, second)
    assert failed.value.code == "media_transcode_failed"
    assert subtitles_converted(cache, version.id, key)
    started = time.monotonic()
    refused = await client.get(f"{base}/subtitles/2.vtt")
    assert refused.status_code == 404
    assert time.monotonic() - started < 1  # at once, without waiting
    assert len(await _subtitle_jobs(sessions)) == 2  # nothing queued again
    assert os.listdir(cache / "subtitles" / str(version.id)) == [key]


async def stream_jobs_request(
    sessions: Sessions, version: MediaVersion, account_id: uuid.UUID
) -> uuid.UUID:
    async with sessions() as db:
        job_id = await stream_jobs.request_subtitles(db, version, account_id=account_id)
        await db.commit()
    return job_id


async def test_conversions_that_have_nothing_to_do(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    short = await _version(sessions, films.short)
    subs = await _version(sessions, films.subs)
    context = job_context(sessions, settings, SUBTITLES)

    async def convert(payload: SubtitlesPayload) -> SubtitlesResult:
        result = await SUBTITLES.call(payload, context)
        assert isinstance(result, SubtitlesResult)
        return result

    no_text = await convert(
        SubtitlesPayload(version_id=short.id, key=subtitle_key(short.fingerprint))
    )
    assert no_text.skipped == "no_text_subtitles"
    changed = await convert(SubtitlesPayload(version_id=subs.id, key=subtitle_key("0:0")))
    assert changed.skipped == "file_changed"
    missing = await convert(SubtitlesPayload(version_id=uuid.uuid4(), key=subtitle_key("0:0")))
    assert missing.skipped == "file_changed"

    payload = SubtitlesPayload(version_id=subs.id, key=subtitle_key(subs.fingerprint))
    unwatched = await convert(payload)  # no live session plays the file (Security SB-1)
    assert unwatched.skipped == "no_session"
    await start_session(client, viewer, sessions, settings, item_id=str(films.subs))
    first = await convert(payload)
    assert first.streams == [2]
    await _end_sessions(sessions)  # converted already: that is checked first
    context = job_context(sessions, settings, SUBTITLES)
    second = await convert(payload)
    assert second.skipped == "converted"


async def test_a_conversion_outside_the_media_folders_is_refused(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    await start_session(client, viewer, sessions, settings, item_id=str(films.subs))
    subs = await _version(sessions, films.subs)
    elsewhere = settings.model_copy(update={"media_roots": [settings.data_dir / "elsewhere"]})
    with pytest.raises(PermanentJobError) as refused:
        await SUBTITLES.call(
            SubtitlesPayload(version_id=subs.id, key=subtitle_key(subs.fingerprint)),
            job_context(sessions, elsewhere, SUBTITLES),
        )
    assert refused.value.code == "media_root_unavailable"
    assert not subtitles_converted(
        transcode_root(settings), subs.id, subtitle_key(subs.fingerprint)
    )


async def test_the_sweep_removes_subtitles_of_deleted_and_changed_files(
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    cache = transcode_root(settings)
    subs = await _version(sessions, films.subs)
    deleted = uuid.uuid4()
    job = uuid.uuid4()
    for version_id, key in (
        (subs.id, subtitle_key(subs.fingerprint)),
        (deleted, subtitle_key("1:1")),
    ):
        (work_directory(cache, version_id, job) / "2.vtt").write_bytes(b"WEBVTT\n\n")
        publish_subtitles(cache, version_id, key, job, [2])
    stale = cache / "subtitles" / str(subs.id) / subtitle_key("0:0")
    stale.mkdir()
    old = time.time() - 600
    os.utime(cache / "subtitles" / str(deleted), (old, old))

    result = await run_job(sessions, settings, SWEEP, SweepPayload())

    assert isinstance(result, SweepResult)
    assert result.removed == 2
    assert not (cache / "subtitles" / str(deleted)).exists()
    assert not stale.exists()
    assert subtitles_converted(cache, subs.id, subtitle_key(subs.fingerprint))


async def test_job_rows_of_conversions(
    sessions: Sessions, films: Films, settings: Settings, viewer: dict[str, str]
) -> None:
    """One conversion per state of a file is queued at a time."""
    subs = await _version(sessions, films.subs)
    account = await _account(sessions)
    first = await stream_jobs_request(sessions, subs, account)
    again = await stream_jobs_request(sessions, subs, account)
    assert first == again
    job = await job_row(sessions, first)
    assert job.idempotency_key == f"subtitles:{subs.id}:{subtitle_key(subs.fingerprint)}"
    assert job.max_attempts == 2
    assert (job.priority, job.created_by_user_id) == (SUBTITLE_PRIORITY, account)


async def test_replacing_sessions_queues_one_conversion_per_account(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security SB-1: start, ask for subtitles, drop the request, start the next file."""
    monkeypatch.setattr(stream_router, "MAX_WAIT_SECONDS", 0.3)
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.subs))
    assert (body["mode"], body["delivery"]) == ("direct_play", "file")
    assert (await client.get(f"{_base(body['url'])}/subtitles/2.vtt")).status_code == 503
    [queued] = await _subtitle_jobs(sessions)
    assert queued.created_by_user_id == await _account(sessions)

    last = body["id"]
    for item in (films.hevc, films.subs) * 3:
        started = await start_session(
            client, viewer, sessions, settings, item_id=str(item), replaces=last
        )
        last = started["id"]
        base = _base(started["url"])
        index = started["subtitles"][0]["index"]
        if started["delivery"] == "hls":  # the playlist leaves the decision to the file
            assert (await client.get(f"{base}/subtitles/{index}.m3u8")).status_code == 200
        waiting = await client.get(f"{base}/subtitles/{index}.vtt")
        assert waiting.status_code == 503
        assert waiting.json()["code"] == "stream_not_ready"
    assert [job.id for job in await _subtitle_jobs(sessions)] == [queued.id]

    # Once the conversion is over, the account's next file is converted.
    result = await run_subtitles_job(sessions, settings, queued.id)
    assert result.streams == [2]  # the last session plays it
    async with sessions() as db:  # as the worker records it
        await db.execute(
            update(Job)
            .where(Job.id == queued.id)
            .values(state=JobState.SUCCEEDED, finished_at=datetime.now(UTC))
        )
        await db.commit()
    hevc = await start_session(
        client, viewer, sessions, settings, item_id=str(films.hevc), replaces=last
    )
    assert hevc["delivery"] == "hls"
    assert len(await _subtitle_jobs(sessions)) == 2  # queued with the session


async def test_conversions_are_limited_per_server(
    sessions: Sessions, create_user: UserFactory
) -> None:
    accounts = [(await create_user(name)).id for name in ("anna", "bert", "carl", "dora")]
    versions = [MediaVersion(id=uuid.uuid4(), size_bytes=1, mtime_ns=n) for n in range(4)]
    first = await stream_jobs_request(sessions, versions[0], accounts[0])
    with pytest.raises(SubtitlesBusyError):  # one per account
        await stream_jobs_request(sessions, versions[1], accounts[0])
    second = await stream_jobs_request(sessions, versions[1], accounts[1])
    with pytest.raises(SubtitlesBusyError):  # two per server
        await stream_jobs_request(sessions, versions[2], accounts[2])
    # Joining a queued conversion adds no work: always possible.
    assert await stream_jobs_request(sessions, versions[0], accounts[2]) == first

    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id.in_([first, second]))
            .values(state=JobState.SUCCEEDED, finished_at=datetime.now(UTC))
        )
        await db.commit()
    # Requests at the same moment are counted one after the other.
    outcomes = await asyncio.gather(
        *(
            stream_jobs_request(sessions, version, account)
            for version, account in zip(versions[1:], accounts[1:], strict=True)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, uuid.UUID) for outcome in outcomes) == 2
    assert sum(isinstance(outcome, SubtitlesBusyError) for outcome in outcomes) == 1
    assert len(await _subtitle_jobs(sessions)) == 4


async def test_a_conversion_stops_once_no_session_plays_the_file(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stream_jobs, "SUBTITLE_CHECK_SECONDS", 0.1)
    stopped = asyncio.Event()

    async def endless(*_: object, **__: object) -> None:
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()

    monkeypatch.setattr(stream_jobs, "run_ffmpeg", endless)
    await select_profile(client, viewer)
    await start_session(client, viewer, sessions, settings, item_id=str(films.subs))
    version = await _version(sessions, films.subs)
    job_id = await stream_jobs_request(sessions, version, await _account(sessions))
    running = asyncio.create_task(run_subtitles_job(sessions, settings, job_id))
    await asyncio.sleep(0.5)
    assert not running.done()  # a session plays the file: the conversion goes on

    await _end_sessions(sessions)
    result = await asyncio.wait_for(running, timeout=3)
    assert result.skipped == "no_session"
    assert stopped.is_set()  # FFmpeg was stopped
    cache = transcode_root(settings)
    assert os.listdir(cache / "subtitles" / str(version.id)) == []  # no work folder left
    assert not subtitles_converted(cache, version.id, subtitle_key(version.fingerprint))


async def test_ffmpeg_stops_writing_a_subtitle_file_at_the_size_limit(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security SB-3: a huge text track cannot fill the cache before the size check."""
    monkeypatch.setattr(stream_jobs, "MAX_SUBTITLE_BYTES", 40)
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.hevc))
    [job] = await _subtitle_jobs(sessions)
    result = await run_subtitles_job(sessions, settings, job.id)
    assert result.streams == [3, 4]  # published: Core's own limit is not lowered here
    english = await client.get(f"{_base(body['url'])}/subtitles/3.vtt")
    assert english.status_code == 200
    assert "Hello from FRAMEHALL." in english.text
    assert "Your Personal Cinema." not in english.text  # FFmpeg stopped after the first cue
