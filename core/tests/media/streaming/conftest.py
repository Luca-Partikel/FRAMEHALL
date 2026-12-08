"""Streaming tests: a scanned library, real playback sessions and the transcode worker's jobs."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from framehall.config import Settings
from framehall.jobs.models import Job, JobState
from framehall.library.jobs import KEYFRAMES, KeyframesPayload
from framehall.library.models import Library, LibraryKind, LibraryRoot, MediaItem
from framehall.media.streaming import jobs as stream_jobs
from framehall.media.streaming.jobs import (
    STREAM,
    SUBTITLES,
    StreamPayload,
    StreamResult,
    SubtitlesPayload,
    SubtitlesResult,
)
from framehall.media.streaming.streams import forget_keyframes
from framehall.playback import service as playback_service
from framehall.playback.models import PlaybackSession
from tests.playback.conftest import Sessions, job_context, run_job, scan, select_profile, start
from tests.playback.conftest import admin as admin
from tests.playback.conftest import clean_state as clean_state
from tests.playback.conftest import create_user as create_user
from tests.playback.conftest import media_cache as media_cache
from tests.playback.conftest import media_dir as media_dir
from tests.playback.conftest import media_tools as media_tools
from tests.playback.conftest import publisher as publisher
from tests.playback.conftest import sample as sample
from tests.playback.conftest import sessions as sessions
from tests.playback.conftest import settings as settings
from tests.playback.conftest import viewer as viewer

# Plays MP4 with H.264 and AAC directly; asked not to, it gets the file remuxed.
NO_DIRECT_PLAY: dict[str, Any] = {"allow_direct_play": False}
# Below the 90 lines of the 32-second fixture: it is transcoded.
SMALLER: dict[str, Any] = {"max_height": 72}


@dataclass(frozen=True)
class Films:
    short: uuid.UUID  # 2 s, H.264 and AAC in MP4: Direct Play
    long: uuid.UUID  # 32 s, H.264 with B-frames, keyframes at 0, 3.2, 5.98, 7, 13, 25, ...
    hevc: uuid.UUID  # 2 s, HEVC in Matroska with SRT (3) and forced ASS (4): transcoded
    subs: uuid.UUID  # 2 s, H.264 and AAC in M4V with mov_text (2): Direct Play
    root: Path


@pytest.fixture
async def films(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> Films:
    root = media_dir / "Filme"
    sample("h264_aac_mp4", root / "Short (2001)" / "Short (2001).mp4")
    sample("h264_bframes_gop_mp4", root / "Long (2002)" / "Long (2002).mp4")
    sample("hevc_multi_mkv", root / "Hevc (2003)" / "Hevc (2003).mkv")
    sample("h264_mov_text_m4v", root / "Subs (2004)" / "Subs (2004).m4v")
    async with sessions() as db:
        library = Library(name="Filme", kind=LibraryKind.MOVIES)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str(root)))
        await db.commit()
        library_id = library.id
    await scan(sessions, settings, library_id)
    async with sessions() as db:
        items = {
            item.title: item.id
            for item in await db.scalars(
                select(MediaItem).where(MediaItem.library_id == library_id)
            )
        }
    return Films(
        short=items["Short"],
        long=items["Long"],
        hevc=items["Hevc"],
        subs=items["Subs"],
        root=root,
    )


@pytest.fixture(autouse=True)
def stream_run_starter() -> Iterator[None]:
    """The stream jobs' run starter, as the API registers it."""
    forget_keyframes()
    playback_service.set_run_starter(stream_jobs.start_first_run)
    yield
    playback_service.set_run_starter(None)
    forget_keyframes()


async def start_session(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    sessions: Sessions,
    settings: Settings,
    **body: Any,
) -> dict[str, Any]:
    """Start a session; for copied video read the keyframes first, as the worker would."""
    response = await start(client, headers, **body)
    if response.status_code == 503 and response.json()["code"] == "playback_preparing":
        async with sessions() as db:
            jobs = list(await db.scalars(select(Job).where(Job.type == KEYFRAMES.name)))
        assert jobs
        for job in jobs:
            await run_job(
                sessions, settings, KEYFRAMES, KeyframesPayload.model_validate(job.payload)
            )
        response = await start(client, headers, **body)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def session_row(sessions: Sessions, session_id: str | uuid.UUID) -> PlaybackSession:
    async with sessions() as db:
        return await db.get_one(PlaybackSession, uuid.UUID(str(session_id)))


async def job_row(sessions: Sessions, job_id: uuid.UUID | None) -> Job:
    assert job_id is not None
    async with sessions() as db:
        return await db.get_one(Job, job_id)


async def run_stream_job(sessions: Sessions, settings: Settings, job_id: uuid.UUID) -> StreamResult:
    """Run a queued ``media.stream`` job as the transcode worker would."""
    job = await job_row(sessions, job_id)
    assert job.state == JobState.QUEUED, job.state
    context = job_context(sessions, settings, STREAM)
    context.job_id = job_id
    result = await STREAM.call(StreamPayload.model_validate(job.payload), context)
    assert isinstance(result, StreamResult)
    return result


async def run_subtitles_job(
    sessions: Sessions, settings: Settings, job_id: uuid.UUID
) -> SubtitlesResult:
    """Run a queued ``media.subtitles`` job as the transcode worker would."""
    job = await job_row(sessions, job_id)
    assert job.state == JobState.QUEUED, job.state
    context = job_context(sessions, settings, SUBTITLES)
    context.job_id = job_id
    result = await SUBTITLES.call(SubtitlesPayload.model_validate(job.payload), context)
    assert isinstance(result, SubtitlesResult)
    return result


__all__ = [
    "NO_DIRECT_PLAY",
    "SMALLER",
    "Films",
    "job_row",
    "run_stream_job",
    "run_subtitles_job",
    "select_profile",
    "session_row",
    "start_session",
]
