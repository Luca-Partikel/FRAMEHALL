"""Small providers used to test the provider interface and registry."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field, SecretStr

from framehall.sources import (
    Capability,
    CollectionKind,
    CollectionPage,
    DownloadOutcome,
    DownloadRequest,
    DownloadRules,
    ItemKind,
    ItemReference,
    NetworkScope,
    Provider,
    ProviderConfig,
    ProviderInfo,
    RemoteItem,
    RightsBasis,
    SelfTestCheck,
    UrlPolicy,
    ValidatedUrl,
)
from framehall.sources.transfer import ProgressCallback

PUBLISHED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


class VideoSiteConfig(ProviderConfig):
    api_key: SecretStr
    page_size: int = Field(default=50, ge=1, le=500)


class VideoSiteProvider(Provider):
    """A remote site with videos and playlists; downloads need a rights basis."""

    info = ProviderInfo(
        id="video-site",
        name="Video site",
        description="Test provider for a video platform.",
        capabilities=frozenset(
            {
                Capability.RESOLVE_ITEM,
                Capability.LIST_PLAYLIST,
                Capability.MONITOR,
                Capability.DOWNLOAD,
                Capability.EXTERNAL_LINK,
            }
        ),
        url_policy=UrlPolicy(schemes=frozenset({"https"}), hosts=frozenset({"videos.example.com"})),
        download_rules=DownloadRules(
            rights_bases=frozenset({RightsBasis.RIGHTS_HOLDER, RightsBasis.WRITTEN_PERMISSION})
        ),
        config_model=VideoSiteConfig,
        terms_url="https://videos.example.com/terms",
        limitations=("No members-only videos.",),
    )

    def handles(self, url: ValidatedUrl) -> bool:
        return url.path.startswith(("/watch", "/playlist"))

    async def resolve_item(self, url: ValidatedUrl) -> RemoteItem:
        return RemoteItem(
            provider_id=self.info.id,
            external_id=url.query.removeprefix("v="),
            kind=ItemKind.VIDEO,
            title="A video",
            url=url.url,
            published_at=PUBLISHED,
        )

    async def list_playlist(
        self, url: ValidatedUrl, *, cursor: str | None = None
    ) -> CollectionPage:
        return CollectionPage(
            provider_id=self.info.id,
            external_id="pl1",
            kind=CollectionKind.PLAYLIST,
            title="A playlist",
            url=url.url,
            entries=(ItemReference(external_id="v1", url="https://videos.example.com/watch?v=v1"),),
        )

    async def fetch(
        self,
        request: DownloadRequest,
        directory: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        target = directory / "download.mp4"
        target.write_bytes(b"video")
        return DownloadOutcome(path=target, size_bytes=5, resumed=False, content_type=None)

    async def self_test(self) -> Sequence[SelfTestCheck]:
        assert isinstance(self.config, VideoSiteConfig)
        ok = self.config.api_key.get_secret_value() != "revoked"
        return [SelfTestCheck("api_key", passed=ok, detail="" if ok else "key rejected")]


class LinkOnlyProvider(Provider):
    """A broadcaster whose terms allow no downloads: metadata and links only."""

    info = ProviderInfo(
        id="link-only",
        name="Link only",
        description="Test provider without downloads.",
        capabilities=frozenset({Capability.RESOLVE_ITEM, Capability.EXTERNAL_LINK}),
        url_policy=UrlPolicy(hosts=frozenset({"media.example.org"})),
        enabled_by_default=True,
    )

    def handles(self, url: ValidatedUrl) -> bool:
        return True

    async def resolve_item(self, url: ValidatedUrl) -> RemoteItem:
        return RemoteItem(
            provider_id=self.info.id,
            external_id="x",
            kind=ItemKind.VIDEO,
            title="A programme",
            url=url.url,
        )


class AnyPublicUrlProvider(Provider):
    """Accepts any public URL, like the direct URL provider (WP-S4)."""

    info = ProviderInfo(
        id="any-url",
        name="Any URL",
        description="Test provider for direct URLs.",
        capabilities=frozenset({Capability.RESOLVE_ITEM, Capability.DOWNLOAD}),
        url_policy=UrlPolicy(schemes=frozenset({"https", "http"}), ports=None),
        download_rules=DownloadRules(rights_bases=frozenset({RightsBasis.RIGHTS_HOLDER})),
    )

    def handles(self, url: ValidatedUrl) -> bool:
        return True

    async def resolve_item(self, url: ValidatedUrl) -> RemoteItem:
        return RemoteItem(
            provider_id=self.info.id,
            external_id=url.url,
            kind=ItemKind.VIDEO,
            title=url.path,
            url=url.url,
        )

    async def fetch(
        self,
        request: DownloadRequest,
        directory: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        raise NotImplementedError


class LanProvider(AnyPublicUrlProvider):
    info = ProviderInfo(
        id="lan",
        name="LAN",
        description="Test provider for the local network.",
        capabilities=frozenset({Capability.RESOLVE_ITEM, Capability.DOWNLOAD}),
        url_policy=UrlPolicy(
            schemes=frozenset({"https", "http"}), ports=None, network_scope=NetworkScope.LOCAL
        ),
        download_rules=DownloadRules(own_storage=True),
    )


class BrokenSelfTestProvider(LinkOnlyProvider):
    info = ProviderInfo(
        id="broken",
        name="Broken",
        description="Self-test raises.",
        capabilities=frozenset({Capability.RESOLVE_ITEM}),
        url_policy=UrlPolicy(hosts=frozenset({"broken.example.com"})),
    )

    async def self_test(self) -> Sequence[SelfTestCheck]:
        raise RuntimeError("backend exploded with secret=abc")


class SlowSelfTestProvider(LinkOnlyProvider):
    info = ProviderInfo(
        id="slow",
        name="Slow",
        description="Self-test hangs.",
        capabilities=frozenset({Capability.RESOLVE_ITEM}),
        url_policy=UrlPolicy(hosts=frozenset({"slow.example.com"})),
    )

    async def self_test(self) -> Sequence[SelfTestCheck]:
        import asyncio

        await asyncio.sleep(10)
        return []
