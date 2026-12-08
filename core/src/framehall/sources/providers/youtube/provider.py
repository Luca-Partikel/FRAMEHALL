"""YouTube provider: videos, playlists and channels through yt-dlp.

Decisions (docs/sources/PROVIDERS.md section 3): disabled by default;
metadata, monitoring and links to YouTube for every source; downloads only
when the administrator has recorded a rights basis for the source ("I am the
uploader" or "I have written permission"). No cookies, no logins, no age-gate
or geo bypass.

Every yt-dlp run gets its own :class:`EgressProxy` built from the provider's
URL policy as the registry filled it in, narrowed to YouTube's and Google's
hosts on HTTPS, so yt-dlp reaches nothing else.
"""

from __future__ import annotations

import asyncio
import shutil
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar, Final, Protocol

from pydantic import Field

from framehall.sources.capabilities import (
    Capability,
    DownloadRules,
    RightsBasis,
    decide_download,
)
from framehall.sources.egress import EgressProxy, open_connection
from framehall.sources.errors import (
    DownloadNotPermittedError,
    InvalidCursorError,
    ItemUnavailableError,
)
from framehall.sources.http import FetchError, FetchFailure
from framehall.sources.models import (
    CollectionKind,
    CollectionPage,
    MediaFormat,
    RemoteItem,
    SubtitleTrack,
)
from framehall.sources.numbers import parse_decimal
from framehall.sources.paths import PathRejectedError, PathRejection, safe_filename
from framehall.sources.provider import (
    DownloadRequest,
    Provider,
    ProviderConfig,
    ProviderInfo,
    SelfTestCheck,
)
from framehall.sources.providers.youtube import mapping
from framehall.sources.providers.youtube.links import (
    VIDEO_ID,
    LinkKind,
    YouTubeLink,
    parse_link,
    video_url,
)
from framehall.sources.providers.youtube.runner import (
    DownloadResult,
    ProgressCallback,
    RunnerSettings,
    YtDlpRunner,
    check_unexpanded,
    remove_staging,
    staging_directory,
)
from framehall.sources.transfer import DownloadOutcome
from framehall.sources.urls import UrlPolicy, ValidatedUrl

_MIB: Final = 1024 * 1024
MAX_POSITION: Final = 100_000
MAX_STEM_BYTES: Final = 200
FETCH_STEM: Final = "download"
_COLLECTION_KINDS: Final = {
    LinkKind.PLAYLIST: CollectionKind.PLAYLIST,
    LinkKind.CHANNEL: CollectionKind.CHANNEL,
}
"""Name of the finished file in a download manager work directory."""
EGRESS_HOSTS: Final = frozenset(
    {
        "youtube.com",
        "youtu.be",
        "youtube-nocookie.com",
        "googlevideo.com",
        "ytimg.com",
        "ggpht.com",
        "googleapis.com",
        "googleusercontent.com",
        "google.com",
    }
)
"""Hosts yt-dlp may connect to for YouTube (API, player, media, images)."""


class Runner(Protocol):
    def extract(self, url: str, *, items: tuple[int, int] | None = None) -> dict[str, Any]: ...

    def download(
        self,
        url: str,
        *,
        directory: Path,
        key: str,
        stem: str,
        format_spec: str,
        max_bytes: int,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> DownloadResult: ...


class RunnerFactory(Protocol):
    def __call__(self, proxy: EgressProxy, settings: RunnerSettings) -> Runner: ...


def _default_runner(proxy: EgressProxy, settings: RunnerSettings) -> Runner:
    return YtDlpRunner(proxy.url, settings, refusal=lambda: proxy.stats.last_refusal)


class YouTubeConfig(ProviderConfig):
    page_size: int = Field(default=50, ge=1, le=200)
    """Entries per playlist or channel page."""
    max_height: int = Field(default=1080, ge=144, le=4320)
    """Highest video resolution to download."""
    max_file_size_mib: int = Field(default=51_200, ge=1, le=2_097_152)
    # The deno and FFmpeg executables come from server configuration
    # (``ProviderContext.tools``), never from provider settings (review Y-2).


class YouTubeProvider(Provider):
    info = ProviderInfo(
        id="youtube",
        name="YouTube",
        description="Videos, playlists and channels on YouTube, read with yt-dlp.",
        capabilities=frozenset(
            {
                Capability.RESOLVE_ITEM,
                Capability.LIST_PLAYLIST,
                Capability.LIST_CHANNEL,
                Capability.MONITOR,
                Capability.LIST_FORMATS,
                Capability.SUBTITLES,
                Capability.EXTERNAL_LINK,
                Capability.DOWNLOAD,
            }
        ),
        url_policy=UrlPolicy(
            schemes=frozenset({"https", "http"}),
            hosts=frozenset({"youtube.com", "youtu.be", "youtube-nocookie.com"}),
            ports=frozenset({80, 443}),
        ),
        download_rules=DownloadRules(
            rights_bases=frozenset({RightsBasis.RIGHTS_HOLDER, RightsBasis.WRITTEN_PERMISSION})
        ),
        config_model=YouTubeConfig,
        enabled_by_default=False,
        terms_url="https://www.youtube.com/static?template=terms",
        limitations=(
            "Downloads only with a rights basis recorded for the source "
            "(own uploads or written permission); YouTube's terms forbid other downloads.",
            "No logins or cookies: private, members-only and age-restricted videos stay "
            "unavailable; geo-blocking is never bypassed.",
            "Live streams and premieres are not downloaded.",
            "YouTube changes often; yt-dlp must be kept up to date and needs deno for "
            "YouTube's JavaScript challenges.",
        ),
    )

    runner_factory: ClassVar[RunnerFactory] = staticmethod(_default_runner)

    @property
    def settings(self) -> YouTubeConfig:
        if not isinstance(self.config, YouTubeConfig):
            raise TypeError("YouTubeProvider needs a YouTubeConfig")
        return self.config

    @property
    def egress_policy(self) -> UrlPolicy:
        """What yt-dlp may connect to: HTTPS to YouTube's and Google's hosts."""
        return replace(
            self.url_policy,
            schemes=frozenset({"https"}),
            ports=frozenset({443}),
            hosts=EGRESS_HOSTS,
        )

    def handles(self, url: ValidatedUrl) -> bool:
        return parse_link(url) is not None

    def valid_external_id(self, external_id: str) -> bool:
        return VIDEO_ID.fullmatch(external_id) is not None

    def collection_kind(self, url: ValidatedUrl) -> CollectionKind | None:
        link = parse_link(url)
        if link is None:
            return None
        return _COLLECTION_KINDS.get(link.kind)

    def is_item_url(self, url: ValidatedUrl, external_id: str) -> bool:
        link = parse_link(url)
        return link is not None and link.kind is LinkKind.VIDEO and link.key == external_id

    def _runner_settings(self) -> RunnerSettings:
        cache = None
        if self.context.state_directory is not None:
            cache = self.context.state_directory / self.info.id / "cache"
        tools = self.context.tools
        return RunnerSettings(js_runtime=tools.deno, ffmpeg=tools.ffmpeg, cache_directory=cache)

    def _ffmpeg(self) -> Path | None:
        return self.context.tools.ffmpeg or _which("ffmpeg")

    def _proxy(self) -> EgressProxy:
        connector = self.context.egress_connector or open_connection
        return EgressProxy(
            self.egress_policy,
            resolver=self.context.resolver,
            connector=connector,
            upstream=self.context.egress_gateway,
        )

    async def _extract(self, url: str, *, items: tuple[int, int] | None = None) -> dict[str, Any]:
        async with self._proxy() as proxy:
            runner = self.runner_factory(proxy, self._runner_settings())
            return await asyncio.to_thread(runner.extract, url, items=items)

    @staticmethod
    def _link(url: ValidatedUrl, kind: LinkKind) -> YouTubeLink:
        link = parse_link(url)
        if link is None or link.kind is not kind:
            raise ItemUnavailableError(f"not_a_{kind.value}")
        return link

    # Items

    async def resolve_item(self, url: ValidatedUrl) -> RemoteItem:
        link = self._link(url, LinkKind.VIDEO)
        return await self._item(link.key)

    async def _item(self, external_id: str) -> RemoteItem:
        info = await self._video_info(external_id)
        return self._to_item(info)

    async def _video_info(self, external_id: str) -> dict[str, Any]:
        if not VIDEO_ID.fullmatch(external_id):
            raise ItemUnavailableError("invalid_id")
        info = await self._extract(video_url(external_id))
        if mapping.video_id(info) != external_id:
            raise FetchError(FetchFailure.PROTOCOL)
        return info

    def _to_item(self, info: dict[str, Any]) -> RemoteItem:
        try:
            return mapping.item_from_info(self.info.id, info)
        except ValueError:
            raise FetchError(FetchFailure.PROTOCOL) from None

    async def list_formats(self, item: RemoteItem) -> list[MediaFormat]:
        return mapping.formats_from_info(await self._video_info(item.external_id))

    async def list_subtitles(self, item: RemoteItem) -> list[SubtitleTrack]:
        return mapping.subtitles_from_info(await self._video_info(item.external_id))

    # Listings

    def _position(self, cursor: str | None) -> int:
        if cursor is None:
            return 1
        position = parse_decimal(cursor, max_digits=6)
        if position is None or not 1 <= position <= MAX_POSITION:
            raise InvalidCursorError
        return position

    async def _listing(
        self, link: YouTubeLink, kind: CollectionKind, cursor: str | None
    ) -> CollectionPage:
        start = self._position(cursor)
        size = self.settings.page_size
        url = link.canonical_url
        info = await self._extract(url, items=(start, start + size))
        return mapping.page_from_info(
            self.info.id, info, kind=kind, url=url, start=start, page_size=size
        )

    async def list_playlist(
        self, url: ValidatedUrl, *, cursor: str | None = None
    ) -> CollectionPage:
        link = self._link(url, LinkKind.PLAYLIST)
        return await self._listing(link, CollectionKind.PLAYLIST, cursor)

    async def list_channel(self, url: ValidatedUrl, *, cursor: str | None = None) -> CollectionPage:
        link = self._link(url, LinkKind.CHANNEL)
        return await self._listing(link, CollectionKind.CHANNEL, cursor)

    # Downloads

    def format_spec(self, *, merge: bool) -> str:
        """yt-dlp format selection: up to ``max_height``, plain protocols, no DRM.

        yt-dlp already drops formats marked as DRM-protected; formats marked
        as possibly protected (``maybe``) are left out here as well.
        """
        height = self.settings.max_height
        plain = "[protocol~='^(https|m3u8_native|http_dash_segments)$'][has_drm!=?maybe]"
        single = f"b[height<=?{height}]{plain}"
        if not merge:
            return single
        return f"bv*[height<=?{height}]{plain}+ba{plain}/{single}"

    async def download(
        self,
        external_id: str,
        directory: Path,
        *,
        rights_basis: RightsBasis | None,
        filename: str | None = None,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download a video into ``directory``.

        ``rights_basis`` is the basis the administrator recorded for the
        source. The permission is checked here as well, so a caller cannot
        skip it.
        """
        info = await self._video_info(external_id)
        item = self._to_item(info)
        decision = decide_download(
            capabilities=self.info.capabilities,
            rules=self.info.download_rules,
            item=item,
            rights_basis=rights_basis,
            now=self.context.clock(),
        )
        if not decision.permitted:
            raise DownloadNotPermittedError(decision.reason.value)
        if mapping.is_live(info):
            raise FetchError(FetchFailure.NOT_MEDIA)
        check_unexpanded(directory)
        stem = file_stem(filename or f"{item.title} [{external_id}]")
        _refuse_existing(directory, stem)
        ffmpeg = self._ffmpeg()
        cancel = threading.Event()
        async with self._proxy() as proxy:
            runner = self.runner_factory(proxy, self._runner_settings())
            try:
                result = await asyncio.to_thread(
                    runner.download,
                    video_url(external_id),
                    directory=directory,
                    key=external_id,
                    stem=stem,
                    format_spec=self.format_spec(merge=ffmpeg is not None),
                    max_bytes=self.settings.max_file_size_mib * _MIB,
                    progress=progress,
                    cancel=cancel,
                )
            except asyncio.CancelledError:
                cancel.set()
                raise
        return DownloadOutcome(
            path=result.path, size_bytes=result.size_bytes, resumed=False, content_type=None
        )

    async def fetch(
        self,
        request: DownloadRequest,
        directory: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download manager entry point: the video as ``download.<ext>``."""
        return await self.download(
            request.external_id,
            directory,
            rights_basis=request.rights_basis,
            filename=FETCH_STEM,
            progress=progress,
        )

    async def discard_partial(self, external_id: str, directory: Path) -> None:
        """Delete the partial files of an abandoned download (its staging directory).

        The download manager calls this when a download is cancelled or
        removed, so no ``framehall-<hex>`` directory is left behind.
        """
        check_unexpanded(directory)
        await asyncio.to_thread(remove_staging, staging_directory(directory, external_id))

    # Self-test

    async def self_test(self) -> list[SelfTestCheck]:
        checks = [_version_check()]
        deno = self.context.tools.deno or _which("deno")
        checks.append(
            SelfTestCheck(
                "javascript_runtime",
                deno is not None and deno.is_file(),
                "deno found" if deno is not None else "deno not found; most formats will fail",
            )
        )
        ffmpeg = self._ffmpeg()
        checks.append(
            SelfTestCheck(
                "ffmpeg",
                ffmpeg is not None and ffmpeg.is_file(),
                "found" if ffmpeg is not None else "not found; only single-file formats",
            )
        )
        async with self._proxy() as proxy:
            checks.append(SelfTestCheck("egress_proxy", proxy.port is not None, "listening"))
        return checks


def _which(name: str) -> Path | None:
    found = shutil.which(name)
    return Path(found) if found else None


def _version_check() -> SelfTestCheck:
    from yt_dlp.version import __version__  # type: ignore[import-untyped]

    return SelfTestCheck("yt_dlp", True, f"yt-dlp {__version__}")


def file_stem(name: str) -> str:
    """A safe file name without extension, at most 200 bytes.

    The stem never passes through yt-dlp (review Y-1); it is only the name
    the finished file is moved to, so ``$``, ``%`` and braces are plain text.
    """
    return safe_filename(name, fallback="download", max_bytes=MAX_STEM_BYTES, has_extension=False)


def _refuse_existing(directory: Path, stem: str) -> None:
    """FRAMEHALL never reuses or replaces a finished file ``<stem>.<ext>``.

    Partial files of an interrupted download stay in its staging directory
    and are resumed.
    """
    prefix = f"{stem}."
    try:
        names = [entry.name for entry in directory.iterdir()]
    except FileNotFoundError:
        raise PathRejectedError(PathRejection.NOT_FOUND) from None
    for name in names:
        rest = name[len(prefix) :] if name.startswith(prefix) else ""
        if rest and "." not in rest:
            raise PathRejectedError(PathRejection.ALREADY_EXISTS)
