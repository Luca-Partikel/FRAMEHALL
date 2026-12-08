"""Source Manager settings and the provider state store in PostgreSQL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.sources import NetworkRules, ProviderRegistry, ProviderState
from framehall.sources.errors import SecretStorageUnavailableError
from framehall.sources.settings import SourcesSettings
from framehall.sources.store import PostgresProviderStateStore
from framehall.sources.tables import SourceProvider
from tests.sources.fakes import AnyPublicUrlProvider, VideoSiteProvider

NOW = datetime(2026, 12, 8, 7, 0, tzinfo=UTC)
Sessions = async_sessionmaker[AsyncSession]


def test_settings_defaults_follow_the_data_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings.model_validate(
        {"database_url": "postgresql+asyncpg://x@localhost/x", "data_dir": "/srv/fh"}
    )
    config = SourcesSettings()
    assert config.downloads_directory(settings) == Path("/srv/fh/downloads")
    assert config.state_directory(settings) == Path("/srv/fh/sources")
    assert config.import_roots == []
    assert config.queue_limits.max_running == 3
    assert config.queue_limits.time_limit == timedelta(hours=6)
    assert config.retry_policy.max_attempts == 5
    assert config.storage_policy.min_free_percent == 2


def test_settings_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "FRAMEHALL_SOURCES_IMPORT_ROOTS", "/srv/framehall/media/Downloads, /mnt/nas/Mediathek"
    )
    monkeypatch.setenv("FRAMEHALL_SOURCES_DENO_PATH", "/usr/local/bin/deno")
    monkeypatch.setenv("FRAMEHALL_SOURCES_MAX_RUNNING", "2")
    config = SourcesSettings()
    assert config.import_roots == [
        Path("/srv/framehall/media/Downloads"),
        Path("/mnt/nas/Mediathek"),
    ]
    assert config.tools.deno == Path("/usr/local/bin/deno")
    assert config.queue_limits.max_running == 2


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FRAMEHALL_SOURCES_IMPORT_ROOTS", "relative/path"),
        ("FRAMEHALL_SOURCES_IMPORT_ROOTS", "/srv/$HOME/x"),
        ("FRAMEHALL_SOURCES_DOWNLOADS_DIR", "~/downloads"),
        ("FRAMEHALL_SOURCES_FFMPEG_PATH", "ffmpeg"),
        ("FRAMEHALL_SOURCES_MAX_RUNNING", "0"),
    ],
)
def test_settings_refuse_unsafe_values(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        SourcesSettings()


async def test_store_saves_and_loads_provider_state(sessions: Sessions) -> None:
    store = PostgresProviderStateStore(sessions)
    assert await store.load_all() == {}
    await store.save(ProviderState("any-url", enabled=True, config=None, updated_at=NOW))
    await store.save(
        ProviderState(
            "any-url", enabled=False, config={"allow_local_network": True}, updated_at=NOW
        )
    )
    loaded = await store.load_all()
    assert loaded == {
        "any-url": ProviderState(
            "any-url", enabled=False, config={"allow_local_network": True}, updated_at=NOW
        )
    }
    async with sessions() as db:
        assert len(list(await db.scalars(select(SourceProvider)))) == 1


async def test_store_refuses_secrets_and_the_registry_keeps_its_state(sessions: Sessions) -> None:
    store = PostgresProviderStateStore(sessions)
    with pytest.raises(SecretStorageUnavailableError):
        await store.save(
            ProviderState(
                "video-site",
                enabled=True,
                config={"api_key": "k"},
                updated_at=NOW,
                has_secrets=True,
            )
        )
    registry = ProviderRegistry(store, network_rules=NetworkRules(), clock=lambda: NOW)
    registry.register(VideoSiteProvider)
    registry.register(AnyPublicUrlProvider)
    with pytest.raises(SecretStorageUnavailableError):
        await registry.configure("video-site", {"api_key": "k-123"})
    status = registry.status("video-site")
    assert not status.configured
    assert not status.enabled
    assert await store.load_all() == {}


async def test_registry_state_survives_a_restart(sessions: Sessions) -> None:
    def fresh() -> ProviderRegistry:
        registry = ProviderRegistry(
            PostgresProviderStateStore(sessions), network_rules=NetworkRules(), clock=lambda: NOW
        )
        registry.register(AnyPublicUrlProvider)
        return registry

    first = fresh()
    await first.load()
    await first.enable("any-url")
    second = fresh()
    await second.load()
    assert second.status("any-url").enabled
    await second.disable("any-url")
    third = fresh()
    await third.load()
    assert not third.status("any-url").enabled
