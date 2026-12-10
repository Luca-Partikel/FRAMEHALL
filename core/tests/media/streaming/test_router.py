"""``/api/v1/stream/...``: Direct Play files, HLS playlists, init segments and segments."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, update
from structlog.testing import capture_logs

from framehall.config import Settings
from framehall.jobs.models import Job, JobState
from framehall.media import (
    MediaRoot,
    MediaTools,
    OpenMediaFile,
    PieceKind,
    open_media_file,
    run_tool,
)
from framehall.media.streaming import router as stream_router
from framehall.media.streaming.jobs import STREAM, StreamPayload
from framehall.media.streaming.router import SLOTS
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from tests.media.streaming.conftest import (
    NO_DIRECT_PLAY,
    SMALLER,
    Films,
    job_row,
    run_stream_job,
    select_profile,
    session_row,
    start_session,
)
from tests.playback.conftest import Sessions

TIME_LIMIT = 120.0
STREAM_HEADERS = {
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
}


def _base(url: str) -> str:
    return url.rsplit("/", 1)[0]


def _assert_stream_headers(response: httpx.Response, cache: str) -> None:
    for name, value in STREAM_HEADERS.items():
        assert response.headers[name] == value
    assert response.headers["cache-control"] == cache
    assert "access-control-allow-origin" not in response.headers


@pytest.fixture
def quick_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requests give up after a second and a half instead of thirty, and a run
    is in reach for 5 seconds of media (the fixture is shorter than the 120
    seconds a copy run is waited for)."""
    monkeypatch.setattr(stream_router, "MAX_WAIT_SECONDS", 1.5)
    monkeypatch.setattr(
        stream_router, "REACH_SECONDS", {PieceKind.GOP: 5.0, PieceKind.SEGMENT: 5.0}
    )


async def test_direct_play_serves_the_file(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.short))
    assert (body["mode"], body["delivery"]) == ("direct_play", "file")
    url = body["url"]
    original = (films.root / "Short (2001)" / "Short (2001).mp4").read_bytes()

    # No headers at all: the token in the path is the credential.
    whole = await client.get(url)
    assert whole.status_code == 200
    assert whole.content == original
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["accept-ranges"] == "bytes"
    _assert_stream_headers(whole, "private")
    part = await client.get(url, headers={"range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.content == original[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(original)}"
    head = await client.head(url)
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["content-length"] == str(len(original))
    cached = await client.get(url, headers={"if-none-match": whole.headers["etag"]})
    assert cached.status_code == 304
    assert SLOTS.open(uuid.UUID(body["id"])) == 0
    assert (await client.post(url)).status_code == 405


async def test_every_refusal_is_the_same_404(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.short))
    base = _base(body["url"])
    session_id, token = base.split("/")[-2:]
    other = await start_session(
        client, viewer, sessions, settings, item_id=str(films.hevc)
    )  # an HLS session of the same account
    refusals = [
        f"{base}/master.m3u8",  # a file session has no playlists
        f"{base}/segment_00000.m4s",
        f"{base}/subtitles/2.vtt",
        f"{base}/anything",
        base.replace(token, "fhp_" + "A" * 43) + "/file.mp4",
        base.replace(token, token[:-1]) + "/file.mp4",
        base.replace(session_id, str(uuid.uuid4())) + "/file.mp4",
        base.replace(session_id, "not-a-session") + "/file.mp4",
        f"{_base(other['url'])}/file.mkv",  # the other session is HLS
        f"{_base(other['url'])}/segment_00001.m4s",  # outside its plan
        f"{_base(other['url'])}/segment_x.m4s",
        f"{_base(other['url'])}/segment_\u0660.m4s",  # Arabic-Indic 0 (Security SR-2)
        f"{_base(other['url'])}/segment_\uff10.m4s",  # fullwidth 0
        "/api/v1/stream/",
    ]
    for url in refusals:
        response = await client.get(url)
        assert response.status_code == 404, url
        assert response.json()["code"] == "stream_not_found", url
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
    # The session itself still plays.
    assert (await client.get(body["url"])).status_code == 200


async def test_a_changed_file_ends_the_session(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.short))
    path = films.root / "Short (2001)" / "Short (2001).mp4"
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
    assert (await client.get(body["url"])).status_code == 404
    row = await session_row(sessions, body["id"])
    assert (row.state, row.ended_reason) == (PlaybackState.ENDED, EndedReason.FILE_CHANGED)


async def test_requests_keep_the_session_alive_every_30_seconds(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.short))
    session_id = uuid.UUID(body["id"])

    async def set_last_request(seconds_ago: int) -> datetime:
        moment = datetime.now(UTC) - timedelta(seconds=seconds_ago)
        async with sessions() as db:
            await db.execute(
                update(PlaybackSession)
                .where(PlaybackSession.id == session_id)
                .values(last_request_at=moment)
            )
            await db.commit()
        return moment

    recent = await set_last_request(10)
    await client.head(body["url"])
    assert (await session_row(sessions, session_id)).last_request_at == recent
    old = await set_last_request(40)
    await client.head(body["url"])
    assert (await session_row(sessions, session_id)).last_request_at > old + timedelta(seconds=35)


async def test_a_full_session_ends_its_stillest_request_for_a_new_one(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.short))
    session_id = uuid.UUID(body["id"])
    held = [SLOTS.take(session_id) for _ in range(stream_router.REQUESTS_PER_SESSION)]
    for slot in held:
        slot.watch.moved()
    # The third request still sends bytes; the first went still longest ago.
    held[2].watch.moved_at -= 1000
    held[0].watch.moved_at -= 600
    held[1].watch.moved_at -= 30
    with capture_logs() as logs:
        newest = await client.get(body["url"], headers={"Range": "bytes=0-99"})
    assert newest.status_code == 206
    assert [slot.ended for slot in held] == [False, False, True, False, False, False]
    with pytest.raises(stream_router.StreamBusyError):
        held[2].check()
    ended = [entry for entry in logs if entry["event"] == "stream_request_ended"]
    assert len(ended) == 1
    assert ended[0]["session_id"] == str(session_id)
    assert ended[0]["idle_seconds"] >= 1000
    # The ended request counts until it lets go of its files.
    assert SLOTS.open(session_id) == stream_router.REQUESTS_PER_SESSION
    held[2].release()
    held[2].release()
    assert SLOTS.open(session_id) == stream_router.REQUESTS_PER_SESSION - 1
    held.append(SLOTS.take(session_id))
    # Full again: the next one ends the request that is now stillest.
    assert (await client.get(body["url"], headers={"Range": "bytes=0-9"})).status_code == 206
    assert held[0].ended
    for slot in held:
        slot.release()
    assert SLOTS.open(session_id) == 0


async def test_a_session_whose_ended_requests_hang_is_busy(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    """Ended requests that have not let go yet still count: never more than twice the cap."""
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.short))
    session_id = uuid.UUID(body["id"])
    limit = stream_router.REQUESTS_PER_SESSION
    first = [SLOTS.take(session_id) for _ in range(limit)]
    # Each new request ends one of the first ones; none of those lets go.
    second = [SLOTS.take(session_id) for _ in range(limit)]
    assert all(slot.ended for slot in first)
    assert not any(slot.ended for slot in second)
    assert SLOTS.open(session_id) == 2 * limit
    with capture_logs() as logs:
        busy = await client.get(body["url"])
    assert busy.status_code == 503
    assert busy.json()["code"] == "stream_busy"
    assert busy.headers["retry-after"] == "1"
    assert [entry["event"] for entry in logs if entry["event"].startswith("stream_")] == [
        "stream_session_busy"
    ]
    assert not any(slot.ended for slot in second)
    first.pop().release()
    assert (await client.get(body["url"])).status_code == 200
    for slot in (*first, *second):
        slot.release()
    assert SLOTS.open(session_id) == 0


async def test_a_waiting_request_ended_by_a_newer_one_is_busy(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    quick_wait: None,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request=NO_DIRECT_PLAY
    )
    session_id = uuid.UUID(body["id"])
    # No run has written segment 4: the request waits for its pieces.
    waiting = asyncio.create_task(client.get(f"{_base(body['url'])}/segment_00004.m4s"))
    for _ in range(500):  # until it holds its slot
        if SLOTS.open(session_id):
            break
        await asyncio.sleep(0.01)
    assert SLOTS.open(session_id) == 1
    others = [SLOTS.take(session_id) for _ in range(stream_router.REQUESTS_PER_SESSION - 1)]
    newest = SLOTS.take(session_id)  # the waiting request went still longest ago
    answer = await asyncio.wait_for(waiting, timeout=1.0)  # before its own wait ends
    assert answer.status_code == 503
    assert answer.json()["code"] == "stream_busy"
    assert not any(slot.ended for slot in (*others, newest))
    for slot in (*others, newest):
        slot.release()
    assert SLOTS.open(session_id) == 0


def _end_on_open(session_id: uuid.UUID) -> list[stream_router._Slot]:
    """Newer requests fill the session: the request that is opening its files is ended."""
    return [SLOTS.take(session_id) for _ in range(stream_router.REQUESTS_PER_SESSION)]


async def test_a_file_request_ended_while_it_opens_the_file_is_busy(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.short))
    session_id = uuid.UUID(body["id"])
    opened: list[OpenMediaFile] = []
    newer: list[stream_router._Slot] = []

    def open_and_end(path: Path, roots: list[MediaRoot]) -> OpenMediaFile:
        file = open_media_file(path, roots)
        opened.append(file)
        newer.extend(_end_on_open(session_id))
        return file

    monkeypatch.setattr(stream_router, "open_media_file", open_and_end)
    busy = await client.get(body["url"])
    assert busy.status_code == 503
    assert busy.json()["code"] == "stream_busy"
    assert [file.closed for file in opened] == [True]
    for slot in newer:
        slot.release()
    assert SLOTS.open(session_id) == 0


async def test_a_segment_request_ended_while_it_opens_the_pieces_is_busy(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request=NO_DIRECT_PLAY
    )
    session_id = uuid.UUID(body["id"])
    row = await session_row(sessions, body["id"])
    assert row.transcode_job_id is not None
    await run_stream_job(sessions, settings, row.transcode_job_id)
    base = _base(body["url"])
    assert (await client.get(f"{base}/segment_00000.m4s")).status_code == 200
    opened: list[OpenMediaFile] = []
    newer: list[stream_router._Slot] = []
    original = stream_router._Waiter.pieces

    async def pieces_and_end(waiter: stream_router._Waiter, pieces: range) -> list[OpenMediaFile]:
        files = await original(waiter, pieces)
        opened.extend(files)
        newer.extend(_end_on_open(session_id))
        return files

    monkeypatch.setattr(stream_router._Waiter, "pieces", pieces_and_end)
    busy = await client.get(f"{base}/segment_00000.m4s")
    assert busy.status_code == 503
    assert busy.json()["code"] == "stream_busy"
    assert opened
    assert all(file.closed for file in opened)
    for slot in newer:
        slot.release()
    assert SLOTS.open(session_id) == 0


async def _decode(tools: MediaTools, directory: Path) -> float:
    """Decode a served HLS stream from its playlist; returns its duration."""
    decoded = await run_tool(
        [
            tools.ffmpeg,
            "-v",
            "error",
            "-allowed_extensions",
            "ALL",
            "-i",
            str(directory / "video.m3u8"),
            "-f",
            "null",
            "-",
        ],
        time_limit=TIME_LIMIT,
    )
    assert decoded.returncode == 0, decoded.stderr
    probed = await run_tool(
        [
            tools.ffprobe,
            "-v",
            "error",
            "-allowed_extensions",
            "ALL",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(directory / "video.m3u8"),
        ],
        time_limit=TIME_LIMIT,
    )
    assert probed.returncode == 0, probed.stderr
    return float(probed.stdout.strip())


async def _save_stream(
    client: httpx.AsyncClient, base: str, directory: Path, segments: int
) -> None:
    await asyncio.to_thread(directory.mkdir)
    for name in ("video.m3u8", "init.mp4", *(f"segment_{n:05d}.m4s" for n in range(segments))):
        response = await client.get(f"{base}/{name}")
        assert response.status_code == 200, (name, response.text)
        (directory / name).write_bytes(response.content)


async def test_a_remuxed_stream_from_start_to_end(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request=NO_DIRECT_PLAY
    )
    assert (body["mode"], body["delivery"]) == ("remux", "hls")
    base = _base(body["url"])
    row = await session_row(sessions, body["id"])
    assert row.state == PlaybackState.STARTING
    job = await job_row(sessions, row.transcode_job_id)
    assert (job.type, job.queue, job.payload) == (
        STREAM.name,
        "transcode",
        {"session_id": body["id"], "piece": 0},
    )
    assert job.priority == 10  # copy runs go first

    playlist = await client.get(f"{base}/video.m3u8")
    assert playlist.status_code == 200
    assert playlist.headers["content-type"] == "application/vnd.apple.mpegurl"
    _assert_stream_headers(playlist, "private, no-store")
    assert playlist.text.count("#EXTINF:") == 5  # keyframe plan 0, 7, 13, 25, 25.5
    assert '#EXT-X-MAP:URI="init.mp4"' in playlist.text

    result = await run_stream_job(sessions, settings, job.id)
    assert (result.run, result.first, result.skipped) == (0, 0, None)
    row = await session_row(sessions, body["id"])
    assert row.state == PlaybackState.ACTIVE
    assert row.video_encoder is None  # copied

    master = await client.get(f"{base}/master.m3u8")
    assert master.status_code == 200
    _assert_stream_headers(master, "private, no-store")
    assert 'CODECS="avc1.' in master.text
    assert "mp4a.40.2" in master.text
    assert "RESOLUTION=160x90" in master.text
    assert master.text.strip().endswith("video.m3u8")
    init = await client.get(f"{base}/init.mp4")
    assert init.status_code == 200
    assert init.headers["content-type"] == "video/mp4"
    _assert_stream_headers(init, "private")
    segment = await client.get(f"{base}/segment_00001.m4s")
    assert segment.status_code == 200
    assert segment.headers["content-length"] == str(len(segment.content))
    assert "accept-ranges" not in segment.headers
    head = await client.head(f"{base}/segment_00001.m4s")
    assert (head.status_code, head.content) == (200, b"")
    assert head.headers["content-length"] == segment.headers["content-length"]

    served = tmp_path / "served"
    await _save_stream(client, base, served, 5)
    assert await _decode(media_tools, served) == pytest.approx(32.0, abs=0.1)
    assert SLOTS.open(uuid.UUID(body["id"])) == 0


async def test_a_seek_starts_another_run(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    media_tools: MediaTools,
    tmp_path: Path,
    quick_wait: None,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request=NO_DIRECT_PLAY
    )
    base = _base(body["url"])
    first_job = (await session_row(sessions, body["id"])).transcode_job_id

    # Segment 3 starts at keyframe 5 (25 s), out of reach of the queued run at 0.
    waited = await client.get(f"{base}/segment_00003.m4s")
    assert waited.status_code == 503
    assert waited.json()["code"] == "stream_not_ready"
    assert waited.headers["retry-after"] == "2"
    row = await session_row(sessions, body["id"])
    seek_job = await job_row(sessions, row.transcode_job_id)
    assert seek_job.id != first_job
    assert seek_job.payload["piece"] == 5
    assert (await job_row(sessions, first_job)).state == JobState.CANCELLED
    # Asking again waits for that run instead of starting another one.
    assert (await client.get(f"{base}/segment_00004.m4s")).status_code == 503
    assert (await session_row(sessions, body["id"])).transcode_job_id == seek_job.id

    result = await run_stream_job(sessions, settings, seek_job.id)
    assert (result.run, result.first) == (0, 4)  # one keyframe early
    for number in (3, 4):
        assert (await client.get(f"{base}/segment_{number:05d}.m4s")).status_code == 200
    # Segment 2 is keyframe 4 alone: the seek run's warm-up piece, never served.
    # Seeking back to it, and then to the start, starts a run each time.
    for number, piece in ((2, 4), (0, 0)):
        assert (await client.get(f"{base}/segment_{number:05d}.m4s")).status_code == 503
        row = await session_row(sessions, body["id"])
        back = await job_row(sessions, row.transcode_job_id)
        assert back.payload["piece"] == piece
        await run_stream_job(sessions, settings, back.id)

    # The stream is served from three runs and plays like one.
    stream = Path(settings.data_dir) / "transcode" / body["id"]
    assert sorted(path.name for path in stream.iterdir()) == [
        "init.mp4",
        "run_0000",
        "run_0001",
        "run_0002",
    ]
    served = tmp_path / "served"
    await _save_stream(client, base, served, 5)
    assert await _decode(media_tools, served) == pytest.approx(32.0, abs=0.1)


async def test_a_transcoded_stream(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    media_tools: MediaTools,
    tmp_path: Path,
    quick_wait: None,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request=SMALLER
    )
    assert (body["mode"], body["delivery"]) == ("transcode", "hls")
    base = _base(body["url"])
    row = await session_row(sessions, body["id"])
    job = await job_row(sessions, row.transcode_job_id)
    assert job.payload["piece"] == 0
    assert job.priority == 0
    playlist = await client.get(f"{base}/video.m3u8")
    assert playlist.text.count("#EXTINF:") == 6  # 32 s in 6-second segments

    # A seek to 26 s starts the encoder at segment 4: every segment of it is valid.
    assert (await client.get(f"{base}/segment_00004.m4s")).status_code == 503
    seek = await job_row(sessions, (await session_row(sessions, body["id"])).transcode_job_id)
    assert seek.payload["piece"] == 4
    result = await run_stream_job(sessions, settings, seek.id)
    assert (result.run, result.first) == (0, 4)
    row = await session_row(sessions, body["id"])
    assert row.state == PlaybackState.ACTIVE
    assert row.video_encoder == {"codec": "h264", "acceleration": "none", "device": None}
    assert (await client.get(f"{base}/segment_00004.m4s")).status_code == 200
    master = await client.get(f"{base}/master.m3u8")
    assert 'CODECS="avc1.' in master.text

    assert (await client.get(f"{base}/segment_00000.m4s")).status_code == 503
    start_job = await job_row(sessions, (await session_row(sessions, body["id"])).transcode_job_id)
    assert start_job.payload["piece"] == 0
    await run_stream_job(sessions, settings, start_job.id)
    served = tmp_path / "served"
    await _save_stream(client, base, served, 6)
    assert await _decode(media_tools, served) == pytest.approx(32.0, abs=0.2)


async def test_a_session_starting_later_starts_its_run_there(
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
        item_id=str(films.long),
        request=NO_DIRECT_PLAY,
        start_seconds=26.0,
    )
    job = await job_row(sessions, (await session_row(sessions, body["id"])).transcode_job_id)
    # Plan 0, 7, 13, 25, 25.5: 26 s plays in segment 4, which starts at keyframe 6.
    assert job.payload["piece"] == 6
    assert StreamPayload.model_validate(job.payload).piece == 6


async def test_requests_of_one_seek_share_a_run(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    quick_wait: None,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request=NO_DIRECT_PLAY
    )
    base = _base(body["url"])
    # Segments 3 and 4 start at keyframes 5 and 6 (25 s and 25.5 s): a player
    # that asks for both at once after a seek gets one run, at keyframe 5.
    answers = await asyncio.gather(
        client.get(f"{base}/segment_00004.m4s"), client.get(f"{base}/segment_00003.m4s")
    )
    assert [answer.status_code for answer in answers] == [503, 503]
    async with sessions() as db:
        jobs = list(await db.scalars(select(Job).where(Job.type == STREAM.name)))
    live = [job for job in jobs if not job.state.is_final]
    assert [job.payload["piece"] for job in live] == [5]
    row = await session_row(sessions, body["id"])
    assert row.transcode_job_id == live[0].id


async def test_a_segment_of_too_many_pieces_is_refused(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Planning transcodes copied video with dense keyframes; a segment that
    still needs more pieces than the cap is refused before any file opens."""
    monkeypatch.setattr(stream_router, "MAX_PIECES_PER_SEGMENT", 0)
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.long), request=NO_DIRECT_PLAY
    )
    base = _base(body["url"])
    async with sessions() as db:
        jobs_before = len((await db.scalars(select(Job.id))).all())

    with capture_logs() as logs:
        segment = await client.get(f"{base}/segment_00000.m4s")

    assert segment.status_code == 404
    assert segment.json()["code"] == "stream_not_found"
    assert [entry["event"] for entry in logs] == ["stream_segment_too_dense"]
    assert logs[0]["segment"] == 0
    assert logs[0]["pieces"] >= 1
    assert SLOTS.open(uuid.UUID(body["id"])) == 0
    async with sessions() as db:
        assert len((await db.scalars(select(Job.id))).all()) == jobs_before


async def _decode_playlist(tools: MediaTools, playlist: Path) -> tuple[str, float]:
    """Decode one served media playlist; returns its stream type and duration."""
    decoded = await run_tool(
        [tools.ffmpeg, "-v", "error", "-allowed_extensions", "ALL", "-i", str(playlist),
         "-f", "null", "-"],
        time_limit=TIME_LIMIT,
    )  # fmt: skip
    assert decoded.returncode == 0, decoded.stderr
    probed = await run_tool(
        [tools.ffprobe, "-v", "error", "-allowed_extensions", "ALL", "-show_entries",
         "stream=codec_type:format=duration", "-of", "csv=p=0", str(playlist)],
        time_limit=TIME_LIMIT,
    )  # fmt: skip
    assert probed.returncode == 0, probed.stderr
    # ffprobe lists the playlist's streams once more as its program's.
    kinds = {line for line in probed.stdout.decode().split() if not line[0].isdigit()}
    durations = [line for line in probed.stdout.decode().split() if line[0].isdigit()]
    assert len(kinds) == 1, probed.stdout
    return kinds.pop(), float(durations[0])


async def test_every_audio_stream_is_a_rendition(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
    media_tools: MediaTools,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One run writes every audio stream; each URL serves one track of its pieces."""
    await select_profile(client, viewer)
    body = await start_session(client, viewer, sessions, settings, item_id=str(films.hevc))
    assert body["delivery"] == "hls"
    base = _base(body["url"])
    row = await session_row(sessions, body["id"])
    # The fixture: AC-3 5.1 (eng, default) as stream 1, AAC stereo (ger) as stream 2.
    assert row.decision["audio"]["stream_index"] == 1
    assert [plan["stream_index"] for plan in row.decision["audio_renditions"]] == [2]
    await run_stream_job(sessions, settings, (await job_row(sessions, row.transcode_job_id)).id)

    master = (await client.get(f"{base}/master.m3u8")).text
    media = [line for line in master.splitlines() if line.startswith("#EXT-X-MEDIA:TYPE=AUDIO")]
    # Names are the streams' titles; the AC-3 stream is encoded as AAC stereo.
    assert media == [
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="English 5.1",LANGUAGE="en",DEFAULT=YES,'
        'AUTOSELECT=YES,CHANNELS="2",URI="audio/1.m3u8"',
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Deutsch Stereo",LANGUAGE="de",DEFAULT=NO,'
        'AUTOSELECT=YES,CHANNELS="2",URI="audio/2.m3u8"',
    ]
    variant = next(line for line in master.splitlines() if line.startswith("#EXT-X-STREAM-INF"))
    assert 'AUDIO="audio"' in variant
    codecs = variant.split('CODECS="')[1].split('"')[0].split(",")
    assert codecs[0].startswith("avc1.")
    assert codecs[1:] == ["mp4a.40.2"]  # both AAC: listed once

    audio_playlist = (await client.get(f"{base}/audio/2.m3u8")).text
    assert '#EXT-X-MAP:URI="2/init.mp4"' in audio_playlist
    assert "2/segment_00000.m4s" in audio_playlist
    for path in ("audio/3.m3u8", "audio/0.m3u8", "audio/x.m3u8", "audio/2/init.m4s",
                 "audio/9/init.mp4", "audio/2/segment_00009.m4s"):  # fmt: skip
        assert (await client.get(f"{base}/{path}")).status_code == 404, path

    served = tmp_path / "served"
    (served / "audio" / "1").mkdir(parents=True)
    (served / "audio" / "2").mkdir()
    names = ["video.m3u8", "init.mp4", "segment_00000.m4s"]
    for index in (1, 2):
        names += [f"audio/{index}.m3u8", f"audio/{index}/init.mp4",
                  f"audio/{index}/segment_00000.m4s"]  # fmt: skip
    for name in names:
        response = await client.get(f"{base}/{name}")
        assert response.status_code == 200, (name, response.text)
        assert response.headers["content-length"] == str(len(response.content))
        (served / name).write_bytes(response.content)
    head = await client.head(f"{base}/audio/2/segment_00000.m4s")
    assert (head.status_code, head.content) == (200, b"")
    assert head.headers["content-length"] == str(
        (served / "audio" / "2" / "segment_00000.m4s").stat().st_size
    )

    for playlist, expected in (
        ("video.m3u8", "video"),
        ("audio/1.m3u8", "audio"),
        ("audio/2.m3u8", "audio"),
    ):
        kind, duration = await _decode_playlist(media_tools, served / playlist)
        assert kind == expected
        assert duration == pytest.approx(2.0, abs=0.1)

    # Cutting holds a bounded number of bytes in memory: past it, the stream 404.
    monkeypatch.setattr(stream_router, "_MAX_SEGMENT_HEADER_BYTES", 16)
    with capture_logs() as logs:
        refused = await client.get(f"{base}/audio/2/segment_00000.m4s")
    assert refused.status_code == 404
    assert [entry["event"] for entry in logs] == ["stream_piece_unreadable"]
    assert SLOTS.open(uuid.UUID(body["id"])) == 0


async def test_audio_renditions_can_be_turned_off(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    films: Films,
    sessions: Sessions,
    settings: Settings,
) -> None:
    await select_profile(client, viewer)
    body = await start_session(
        client, viewer, sessions, settings, item_id=str(films.hevc),
        request={"audio_renditions": False},
    )  # fmt: skip
    base = _base(body["url"])
    row = await session_row(sessions, body["id"])
    assert row.decision["audio_renditions"] == []
    await run_stream_job(sessions, settings, (await job_row(sessions, row.transcode_job_id)).id)
    master = (await client.get(f"{base}/master.m3u8")).text
    assert "TYPE=AUDIO" not in master
    assert 'AUDIO="audio"' not in master
    assert (await client.get(f"{base}/audio/1.m3u8")).status_code == 404
