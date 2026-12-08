"""Playback tests: a scanned movie library with real generated media files."""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.events.bus import PUBLISHER, Audience, Event
from framehall.events.hints import HintResolver, hints_for
from framehall.jobs.service import enqueue
from framehall.jobs.types import JobContext, JobType, Progress
from framehall.library.jobs import SCAN, ScanPayload
from framehall.library.models import Library, LibraryKind, LibraryRoot, MediaItem, MediaVersion
from framehall.library.scan import run_scan
from framehall.playback import service as playback_service
from tests.fixtures.media import CATALOG, MediaFixtureCache
from tests.library.conftest import admin as admin
from tests.library.conftest import clean_state as clean_state
from tests.library.conftest import create_user as create_user
from tests.library.conftest import media_cache as media_cache
from tests.library.conftest import media_dir as media_dir
from tests.library.conftest import media_tools as media_tools
from tests.library.conftest import settings as settings
from tests.library.conftest import viewer as viewer

Sessions = async_sessionmaker[AsyncSession]

# A player that decodes HEVC and AC-3 but plays only MP4 files: the Matroska
# version is remuxed into HLS (video and audio copied).
HEVC_PLAYER: dict[str, Any] = {
    "containers": ["mp4"],
    "video_codecs": [{"codec": "h264"}, {"codec": "hevc"}],
    "audio_codecs": [{"codec": "aac"}, {"codec": "ac3", "max_channels": 6}],
}

NFO_ALIEN = b"""<?xml version="1.0" encoding="UTF-8"?>
<movie><title>Alien</title><year>1979</year><mpaa>DE:16</mpaa></movie>
"""


class RecordingPublisher:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def submit(self, events: Any) -> None:
        self.events.extend(events)


@pytest.fixture
def publisher() -> RecordingPublisher:
    return RecordingPublisher()


@pytest.fixture
def sessions(db_engine: AsyncEngine, publisher: RecordingPublisher) -> Sessions:
    return create_sessionmaker(db_engine, info={PUBLISHER: publisher})


async def from_hints(db_engine: AsyncEngine, queue: str, events: Iterable[Event]) -> list[Event]:
    """The events Core makes from the hints that ``events`` become in a job of
    ``queue`` (framehall.events.hints): job processes never publish events."""
    delivered: list[Event] = []
    resolver = HintResolver(create_sessionmaker(db_engine), delivered.append)
    try:
        for event in events:
            for hint_queue, hint in hints_for(event, queue):
                assert resolver.receive(hint_queue, json.dumps(hint))
        await resolver.flush()
    finally:
        await resolver.close()
    return delivered


def news(event: Event) -> tuple[str, Any, Audience]:
    """What a socket learns from ``event``: type, data and audience."""
    return event.type, event.envelope()["data"], event.audience


def job_context(sessions: Sessions, settings: Settings, job_type: JobType[Any]) -> JobContext:
    async def report(_: Progress) -> None:
        return None

    return JobContext(
        job_id=uuid.uuid4(),
        job_type=job_type.name,
        attempt=1,
        max_attempts=1,
        sessions=sessions,
        _report=report,
        _settings=lambda: settings,
    )


async def run_job[P: BaseModel](
    sessions: Sessions, settings: Settings, job_type: JobType[P], payload: P
) -> Any:
    return await job_type.call(payload, job_context(sessions, settings, job_type))


async def scan(
    sessions: Sessions, settings: Settings, library_id: uuid.UUID, *, full: bool = False
) -> None:
    """Run a scan job as the worker would (the library points at a real job)."""
    payload = ScanPayload(library_id=library_id, full=full)
    async with sessions() as db:
        job = await enqueue(db, SCAN, payload)
        await db.commit()
    context = job_context(sessions, settings, SCAN)
    context.job_id = job.id
    await run_scan(payload, context)


@dataclass(frozen=True)
class Movies:
    library_id: uuid.UUID
    hook: uuid.UUID  # rated 0 by nothing: unrated, two versions (MP4 H.264, MKV HEVC)
    hook_mp4: uuid.UUID
    hook_mkv: uuid.UUID
    alien: uuid.UUID  # DE:16, one MP4 version


@pytest.fixture
def sample(media_cache: MediaFixtureCache) -> Callable[[str, Path], Path]:
    fixtures = {fixture.name: fixture for fixture in CATALOG}

    def place(name: str, target: Path) -> Path:
        source = media_cache.ensure(fixtures[name])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        return target

    return place


@pytest.fixture
async def movies(
    sessions: Sessions,
    settings: Settings,
    media_dir: Path,
    sample: Callable[[str, Path], Path],
) -> Movies:
    root = media_dir / "Filme"
    sample("h264_aac_mp4", root / "Hook (1991)" / "Hook (1991).mp4")
    sample("hevc_multi_mkv", root / "Hook (1991)" / "Hook (1991) - 2160p.mkv")
    sample("h264_aac_mp4", root / "Alien (1979)" / "Alien (1979).mp4")
    (root / "Alien (1979)" / "Alien (1979).nfo").write_bytes(NFO_ALIEN)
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
        versions = {
            version.file_name: version.id for version in await db.scalars(select(MediaVersion))
        }
    return Movies(
        library_id=library_id,
        hook=items["Hook"],
        hook_mp4=versions["Hook (1991).mp4"],
        hook_mkv=versions["Hook (1991) - 2160p.mkv"],
        alien=items["Alien"],
    )


@pytest.fixture(autouse=True)
def no_run_starter() -> Iterator[None]:
    playback_service.set_run_starter(None)
    yield
    playback_service.set_run_starter(None)


async def select_profile(
    client: httpx.AsyncClient, headers: dict[str, str], name: str | None = None
) -> str:
    profiles = (await client.get("/api/v1/profiles", headers=headers)).json()["items"]
    chosen = next(p for p in profiles if name is None or p["display_name"] == name)
    response = await client.post(
        f"/api/v1/profiles/{chosen['id']}/select", json={}, headers=headers
    )
    assert response.status_code == 200, response.text
    return str(chosen["id"])


async def start(client: httpx.AsyncClient, headers: dict[str, str], **body: Any) -> httpx.Response:
    return await client.post("/api/v1/playback/sessions", json=body, headers=headers)
