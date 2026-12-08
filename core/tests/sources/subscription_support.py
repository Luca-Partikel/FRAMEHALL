"""A fake YouTube channel and helpers that run the subscription cycle.

The worker's part (``subscriptions.service.run_cycle``) runs as it does in
production. The downloader is played by :class:`Monitors`: it runs the
real ``sources.monitor`` handler code against the fake channel, or writes a
job's result directly, as a compromised downloader could.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.db.roles import SUBSCRIPTIONS_ROLE
from framehall.jobs.models import Job, JobState
from framehall.sources import NetworkRules, ProviderRegistry
from framehall.sources.egress import EgressProxy
from framehall.sources.errors import ItemUnavailableError
from framehall.sources.jobs import monitor
from framehall.sources.providers import BUILTIN_PROVIDERS
from framehall.sources.providers.youtube import YouTubeProvider
from framehall.sources.providers.youtube.runner import DownloadResult, RunnerSettings
from framehall.sources.settings import SourcesSettings
from framehall.sources.store import PostgresProviderStateStore
from framehall.sources.subscriptions import service
from framehall.sources.subscriptions.jobtypes import MONITOR, MonitorPayload
from framehall.sources.tables import SourceSubscription, SourceSubscriptionItem
from tests.job_roles import as_role
from tests.sources.conftest import FakeResolver
from tests.sources.youtube_data import video

Sessions = async_sessionmaker[AsyncSession]
PLAYLIST_ID = "PLsubscriptionTest01"
PLAYLIST_URL = f"https://www.youtube.com/playlist?list={PLAYLIST_ID}"


def video_id(number: int) -> str:
    return f"sub{number:08d}"


def published(day: int) -> datetime:
    return datetime(2026, 11, day, 12, tzinfo=UTC)


@dataclass
class Channel:
    """The fake YouTube: a playlist's entries and each video's state."""

    title: str = "Lectures"
    entries: list[str] = field(default_factory=list)
    dates: dict[str, int] = field(default_factory=dict)
    availability: dict[str, str] = field(default_factory=dict)
    removed: set[str] = field(default_factory=set)
    calls: list[str] = field(default_factory=list)

    def add(self, *numbers: int) -> None:
        for number in numbers:
            identifier = video_id(number)
            self.entries.append(identifier)
            self.dates.setdefault(identifier, number)

    def extract(self, url: str, *, items: tuple[int, int] | None = None) -> dict[str, Any]:
        if items is not None:
            self.calls.append("list")
            start, end = items
            return {
                "_type": "playlist",
                "id": PLAYLIST_ID,
                "title": self.title,
                "entries": [
                    {
                        "_type": "url",
                        "ie_key": "Youtube",
                        "id": identifier,
                        "url": f"https://www.youtube.com/watch?v={identifier}",
                        "title": f"Lecture {identifier}",
                        "timestamp": int(published(self.dates[identifier]).timestamp()),
                    }
                    for identifier in self.entries[start - 1 : end]
                ],
            }
        identifier = url.rsplit("=", 1)[-1]
        self.calls.append(identifier)
        if identifier in self.removed:
            raise ItemUnavailableError("removed")
        return video(
            id=identifier,
            title=f"Lecture {identifier}",
            webpage_url=f"https://www.youtube.com/watch?v={identifier}",
            timestamp=int(published(self.dates.get(identifier, 1)).timestamp()),
            availability=self.availability.get(identifier, "public"),
            license=None,
        )

    def download(self, url: str, **options: Any) -> DownloadResult:
        raise AssertionError("the subscription tests download nothing")

    def provider_class(self) -> type[YouTubeProvider]:
        channel = self

        def factory(proxy: EgressProxy, settings: RunnerSettings) -> Channel:
            return channel

        class ChannelYouTube(YouTubeProvider):
            runner_factory = staticmethod(factory)

        return ChannelYouTube


async def make_registry(
    sessions: Sessions, resolver: FakeResolver, channel: Channel
) -> ProviderRegistry:
    """The built-in providers with YouTube on the fake channel, as stored."""
    registry = ProviderRegistry(
        PostgresProviderStateStore(sessions), resolver=resolver, network_rules=NetworkRules()
    )
    registry.register(channel.provider_class())
    for cls in BUILTIN_PROVIDERS:
        if cls.info.id != "youtube":
            registry.register(cls)
    await registry.load()
    return registry


async def enable_youtube(sessions: Sessions, resolver: FakeResolver, channel: Channel) -> None:
    registry = await make_registry(sessions, resolver, channel)
    await registry.configure("youtube", {})
    await registry.enable("youtube")


@dataclass
class Monitors:
    """Plays the downloader for ``sources.monitor`` jobs."""

    sessions: Sessions
    resolver: FakeResolver
    channel: Channel

    async def waiting(self) -> list[Job]:
        async with self.sessions() as db:
            return list(
                await db.scalars(
                    select(Job)
                    .where(Job.type == MONITOR.name, Job.state == JobState.QUEUED)
                    .order_by(Job.created_at)
                )
            )

    async def run(self) -> int:
        """Run every waiting monitor job and store its result; returns how many."""
        jobs = await self.waiting()
        registry = await make_registry(self.sessions, self.resolver, self.channel)
        for job in jobs:
            payload = MonitorPayload.model_validate(job.payload)
            result = await monitor(payload, registry)
            await self.finish(job.id, result.model_dump(mode="json"))
        return len(jobs)

    async def finish(
        self,
        job_id: uuid.UUID,
        result: Any = None,
        *,
        state: JobState = JobState.SUCCEEDED,
        error: dict[str, Any] | None = None,
    ) -> None:
        async with self.sessions() as db:
            await db.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(
                    state=state,
                    result=result,
                    error=error,
                    attempts=1,
                    lease_owner=None,
                    lease_expires_at=None,
                    finished_at=func.now(),
                )
            )
            await db.commit()

    async def write_raw(self, job_id: uuid.UUID, raw_json: str) -> None:
        async with self.sessions() as db:
            await db.execute(
                text(
                    "UPDATE jobs SET state = 'succeeded', result = CAST(:raw AS jsonb),"
                    " attempts = 1, finished_at = now() WHERE id = :id"
                ),
                {"raw": raw_json, "id": job_id},
            )
            await db.commit()


@dataclass
class Cycle:
    """Runs the worker's cycle with Core's registry."""

    sessions: Sessions
    resolver: FakeResolver
    channel: Channel
    settings: Settings
    config: SourcesSettings
    monitors: Monitors

    async def once(self) -> service.CycleReport:
        # As in production: the cycle's own database role (Security CONT-06).
        sessions = as_role(self.sessions, SUBSCRIPTIONS_ROLE)
        registry = await make_registry(sessions, self.resolver, self.channel)
        async with sessions() as db:
            report = await service.run_cycle(db, registry, self.settings, self.config)
            await db.commit()
        return report

    async def settle(self, rounds: int = 10) -> None:
        """Cycle and run monitor jobs until nothing is left to do."""
        for _ in range(rounds):
            await self.once()
            if not await self.monitors.run():
                return
        raise AssertionError("the subscription did not settle")

    async def check_due(self, subscription_id: uuid.UUID) -> None:
        """Time passes: the next check is due."""
        async with self.sessions() as db:
            await db.execute(
                update(SourceSubscription)
                .where(SourceSubscription.id == subscription_id)
                .values(next_check_at=func.now())
            )
            await db.commit()

    async def items(self, subscription_id: uuid.UUID) -> dict[str, SourceSubscriptionItem]:
        async with self.sessions() as db:
            rows = await db.scalars(
                select(SourceSubscriptionItem).where(
                    SourceSubscriptionItem.subscription_id == subscription_id
                )
            )
            return {row.external_id: row for row in rows}

    async def subscription(self, subscription_id: uuid.UUID) -> SourceSubscription:
        async with self.sessions() as db:
            row = await db.get(SourceSubscription, subscription_id)
            assert row is not None
            return row


@pytest.fixture
def channel(resolver: FakeResolver) -> Channel:
    resolver.answers["www.youtube.com"] = ["142.250.185.78"]
    channel = Channel()
    channel.add(1, 2, 3)
    return channel


@pytest.fixture
def monitors(sessions: Sessions, resolver: FakeResolver, channel: Channel) -> Monitors:
    return Monitors(sessions, resolver, channel)


@pytest.fixture
async def cycle(
    sessions: Sessions,
    resolver: FakeResolver,
    channel: Channel,
    settings: Settings,
    sources_config: SourcesSettings,
    monitors: Monitors,
) -> Cycle:
    await enable_youtube(sessions, resolver, channel)
    return Cycle(sessions, resolver, channel, settings, sources_config, monitors)
