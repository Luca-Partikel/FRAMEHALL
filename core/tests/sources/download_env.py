"""A download manager test environment: real PostgreSQL, faked internet.

Direct URLs on ``videos.example.com`` are served by ``FakeServer``; DNS is
the ``FakeResolver`` of ``tests/sources/conftest.py``.
"""

from __future__ import annotations

import ipaddress
import stat
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.jobs.types import JobContext, Progress
from framehall.library.models import Library, LibraryKind, LibraryRoot
from framehall.sources import NetworkRules, ProviderRegistry
from framehall.sources.downloads.jobtypes import DOWNLOAD
from framehall.sources.providers import BUILTIN_PROVIDERS
from framehall.sources.settings import SourcesSettings
from framehall.sources.store import PostgresProviderStateStore
from tests.sources.conftest import FakeResolver
from tests.sources.fake_http import FakeServer, media_file

Sessions = async_sessionmaker[AsyncSession]
BODY = bytes(range(256)) * 40  # 10 KiB
FILM_URL = "https://videos.example.com/films/Heat%20(1995).mp4"
OTHER_URL = "https://videos.example.com/films/Ronin.mp4"


def fake_server() -> FakeServer:
    server = FakeServer()
    server.route("videos.example.com", "/films/Heat%20(1995).mp4", media_file(BODY))
    server.route("videos.example.com", "/films/Ronin.mp4", media_file(BODY[:5000]))
    for number in range(1, 6):
        server.route("videos.example.com", f"/films/{number}.mp4", media_file(BODY[:100]))
    return server


@dataclass
class DownloadEnv:
    settings: Settings
    config: SourcesSettings
    sessions: Sessions
    server: FakeServer
    resolver: FakeResolver
    registry: ProviderRegistry
    progress: list[Progress] = field(default_factory=list)

    @property
    def downloads(self) -> Path:
        return self.config.downloads_directory(self.settings)

    @property
    def import_root(self) -> Path:
        return self.config.import_roots[0]

    def context(self, job_id: uuid.UUID, sessions: Sessions | None = None) -> JobContext:
        async def report(value: Progress) -> None:
            self.progress.append(value)

        return JobContext(
            job_id=job_id,
            job_type=DOWNLOAD.name,
            attempt=1,
            max_attempts=1,
            sessions=sessions or self.sessions,
            _report=report,
            _settings=lambda: self.settings,
        )

    async def add_library(self, root: Path) -> uuid.UUID:
        async with self.sessions() as db:
            library = Library(name=f"Downloads {uuid.uuid4().hex[:6]}", kind=LibraryKind.VIDEOS)
            db.add(library)
            await db.flush()
            db.add(LibraryRoot(library_id=library.id, path=str(root)))
            await db.commit()
            return library.id


async def make_env(
    settings: Settings,
    sessions: Sessions,
    resolver: FakeResolver,
    tmp_path: Path,
    *,
    configure: Callable[[dict[str, object]], None] | None = None,
) -> DownloadEnv:
    media = tmp_path / "media" / "Downloads"
    media.mkdir(parents=True, exist_ok=True)
    downloads = tmp_path / "data" / "downloads"
    downloads.mkdir(parents=True)
    for folder in (media, downloads):  # as the installer creates them, whatever the umask
        folder.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)
    values: dict[str, object] = {"downloads_dir": downloads, "import_roots": [media]}
    if configure is not None:
        configure(values)
    config = SourcesSettings.model_validate(values)
    server = fake_server()
    registry = await make_registry(sessions, resolver, server)
    await registry.enable("direct-url")
    return DownloadEnv(settings, config, sessions, server, resolver, registry)


async def make_registry(
    sessions: Sessions, resolver: FakeResolver, server: FakeServer
) -> ProviderRegistry:
    """The built-in providers with their stored settings, on the fake internet."""
    rules = NetworkRules(local_networks=frozenset({ipaddress.ip_network("192.168.1.0/24")}))
    registry = ProviderRegistry(
        PostgresProviderStateStore(sessions),
        resolver=resolver,
        network_rules=rules,
        http_transport=server.transport,
    )
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    await registry.load()
    return registry
