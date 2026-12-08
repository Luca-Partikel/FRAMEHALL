"""MediathekView provider: the public broadcasters' programmes via the film list.

Two backends:

- ``filmlist`` (default): the server downloads the MediathekView film list
  (``liste.mediathekview.de``, or the list URL of an own MServer) and
  searches a local index. Searches never leave the server.
- ``mediathekviewweb``: searches go to the MediathekViewWeb API
  (``mediathekviewweb.de`` or an own instance); nothing is stored up front.

Downloads are private copies of items from ARD, ZDF, ARTE and 3sat and are
refused until the administrator confirms private use in the settings (project
owner's decision of 2026-12-08). Geo restrictions in the film list are
respected; DRM and geo-blocking are never bypassed.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Final
from urllib.parse import urlsplit

import structlog
from pydantic import Field, field_validator, model_validator

from framehall.sources.capabilities import Capability, DownloadRules, decide_download
from framehall.sources.errors import (
    DownloadNotPermittedError,
    InvalidCursorError,
    ItemNotFoundError,
    ProviderNotReadyError,
    SourceError,
)
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient, SafeResponse
from framehall.sources.media import kind_for_content_type, kind_for_extension
from framehall.sources.models import (
    Availability,
    ItemKind,
    MediaFormat,
    RemoteItem,
    SearchPage,
    SearchQuery,
    SubtitleTrack,
    check_remote_url,
)
from framehall.sources.numbers import parse_decimal
from framehall.sources.paths import safe_filename
from framehall.sources.provider import (
    DownloadRequest,
    Provider,
    ProviderConfig,
    ProviderContext,
    ProviderInfo,
    SelfTestCheck,
)
from framehall.sources.providers.mediathekview import index, web
from framehall.sources.providers.mediathekview.channels import (
    geo_allows,
    is_private_copy_channel,
    language_of,
)
from framehall.sources.providers.mediathekview.filmlist import (
    FilmEntry,
    FilmlistDecoder,
    FilmlistError,
    FilmlistParser,
)
from framehall.sources.transfer import (
    IDENTITY,
    DownloadOutcome,
    ProgressCallback,
    download_file,
)
from framehall.sources.urls import NetworkScope, UrlPolicy, ValidatedUrl, validate_url

log = structlog.get_logger(__name__)

DEFAULT_FILMLIST_URL: Final = "https://liste.mediathekview.de/Filmliste-akt.xz"
DEFAULT_WEB_URL: Final = "https://mediathekviewweb.de"
MAX_OFFSET: Final = 10_000
DECOMPRESSION_RATIO_LIMIT: Final = 16
_FEED_BYTES: Final = 1024 * 1024
_MIB: Final = 1024 * 1024
_ENTRY_ID: Final = re.compile(r"^[0-9a-f]{32}$")
_COUNTRY: Final = re.compile(r"^[A-Z]{2}$")


class Backend(StrEnum):
    FILMLIST = "filmlist"
    MEDIATHEKVIEWWEB = "mediathekviewweb"


class Quality(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HD = "hd"


def _check_http_url(value: str) -> str:
    check_remote_url(value)
    parts = urlsplit(value)
    if parts.query or parts.fragment:
        msg = "the URL must not have a query or fragment"
        raise ValueError(msg)
    return value


class MediathekViewConfig(ProviderConfig):
    backend: Backend = Backend.FILMLIST
    filmlist_url: str = DEFAULT_FILMLIST_URL
    """Film list to import: the official list or the list URL of an own MServer."""
    mediathekviewweb_url: str = DEFAULT_WEB_URL
    allow_local_network: bool = False
    """Reach an own MServer or MediathekViewWeb in the listed local networks."""
    extra_ports: frozenset[int] = Field(default=frozenset(), max_length=20)
    channels: frozenset[str] = Field(default=frozenset(), max_length=100)
    """Import only these channels (film list backend); empty imports all."""
    refresh_interval_hours: int = Field(default=6, ge=1, le=168)
    max_filmlist_size_mib: int = Field(default=512, ge=1, le=4096)
    max_filmlist_entries: int = Field(default=3_000_000, ge=1, le=10_000_000)
    page_size: int = Field(default=50, ge=1, le=web.MAX_PAGE_SIZE)
    server_country: str | None = None
    """ISO 3166-1 code of the server's location, to apply geo restrictions."""
    private_copy_confirmed_by: str | None = Field(default=None, min_length=1, max_length=100)
    private_copy_confirmed_at: datetime | None = None
    """Set by the administrator who confirms that copies are for private use."""
    max_file_size_mib: int = Field(default=51_200, ge=1, le=2_097_152)

    @field_validator("filmlist_url", "mediathekviewweb_url")
    @classmethod
    def _check_urls(cls, value: str) -> str:
        return _check_http_url(value)

    @field_validator("extra_ports")
    @classmethod
    def _check_ports(cls, ports: frozenset[int]) -> frozenset[int]:
        if any(not 1 <= port <= 65535 for port in ports):
            msg = "ports must be between 1 and 65535"
            raise ValueError(msg)
        return ports

    @field_validator("channels")
    @classmethod
    def _check_channels(cls, channels: frozenset[str]) -> frozenset[str]:
        if any(not 0 < len(name) <= 100 or not name.isprintable() for name in channels):
            msg = "channel names must be printable and at most 100 characters"
            raise ValueError(msg)
        return channels

    @field_validator("server_country")
    @classmethod
    def _check_country(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.upper()
        if not _COUNTRY.fullmatch(value):
            msg = "server_country must be a two-letter ISO 3166-1 code"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _check_confirmation(self) -> MediathekViewConfig:
        by, at = self.private_copy_confirmed_by, self.private_copy_confirmed_at
        if (by is None) != (at is None):
            msg = "private copy confirmation needs both who confirmed and when"
            raise ValueError(msg)
        if at is not None and at.utcoffset() is None:
            msg = "private_copy_confirmed_at must be timezone-aware"
            raise ValueError(msg)
        if at is not None and self.server_country is None:
            msg = "confirming private copies requires server_country"
            raise ValueError(msg)
        return self


@dataclass(frozen=True, slots=True)
class RefreshResult:
    updated: bool
    info: index.IndexInfo | None
    skipped_entries: int = 0


class MediathekViewProvider(Provider):
    info = ProviderInfo(
        id="mediathekview",
        name="MediathekView",
        description=(
            "Programmes of the public broadcasters (ARD, ZDF, ARTE, 3sat, ORF, SRF and "
            "others) from the MediathekView film list: search, subscriptions and links; "
            "private copies after the administrator's confirmation."
        ),
        capabilities=frozenset(
            {
                Capability.SEARCH,
                Capability.MONITOR,
                Capability.LIST_FORMATS,
                Capability.SUBTITLES,
                Capability.DOWNLOAD,
                Capability.EXTERNAL_LINK,
            }
        ),
        url_policy=UrlPolicy(schemes=frozenset({"https", "http"}), ports=frozenset({80, 443})),
        download_rules=DownloadRules(private_copy=True),
        config_model=MediathekViewConfig,
        terms_url="https://mediathekview.de/",
        attribution="Film list: MediathekView (https://mediathekview.de)",
        limitations=(
            "Takes no URLs; items are found by searching the film list.",
            "Private copies only for ARD, ZDF, ARTE and 3sat, and only after the "
            "administrator confirmed private use.",
            "Items offered only as streaming playlists (HLS) cannot be downloaded yet.",
            "MediathekViewWeb results carry no geo restriction; the broadcaster's "
            "servers refuse what is not available at the server's location.",
        ),
    )

    def __init__(self, config: ProviderConfig, context: ProviderContext | None = None) -> None:
        super().__init__(config, context)
        self._refresh_lock = asyncio.Lock()

    @property
    def settings(self) -> MediathekViewConfig:
        if not isinstance(self.config, MediathekViewConfig):
            raise TypeError("MediathekViewProvider needs a MediathekViewConfig")
        return self.config

    @property
    def url_policy(self) -> UrlPolicy:
        settings = self.settings
        base = super().url_policy
        scope = NetworkScope.LOCAL if settings.allow_local_network else NetworkScope.PUBLIC
        ports = (base.ports or frozenset()) | settings.extra_ports
        return replace(base, network_scope=scope, ports=ports)

    @property
    def private_copy_confirmed(self) -> bool:
        return self.settings.private_copy_confirmed_at is not None

    @property
    def has_index(self) -> bool:
        """Whether searches use the local index, which ``refresh`` imports."""
        return self.settings.backend is Backend.FILMLIST

    def handles(self, url: ValidatedUrl) -> bool:
        return False

    # Helpers

    def _client(self) -> SafeHttpClient:
        return SafeHttpClient(
            resolver=self.context.resolver,
            transport=self.context.http_transport,
            gateway=self.context.egress_gateway,
        )

    def _directory(self) -> Path:
        if self.context.state_directory is None:
            raise ProviderNotReadyError("no state directory configured")
        return self.context.state_directory / self.info.id

    def _item(self, entry: FilmEntry) -> RemoteItem:
        now = self.context.clock()
        allowed = geo_allows(entry.geo, self.settings.server_country)
        published = entry.published_at
        path = urlsplit(entry.url).path
        kind = kind_for_extension(PurePosixPath(path).name) or ItemKind.VIDEO
        return RemoteItem(
            provider_id=self.info.id,
            external_id=entry.entry_id,
            kind=kind,
            title=entry.title,
            url=entry.url_website or entry.url,
            description=entry.description or None,
            duration_seconds=entry.duration_seconds,
            size_bytes=entry.size_bytes,
            published_at=published,
            available_from=published if published is not None and published > now else None,
            availability=Availability.GEO_BLOCKED if allowed is False else Availability.AVAILABLE,
            channel=entry.channel,
            series=entry.topic or None,
            private_copy_eligible=is_private_copy_channel(entry.channel),
        )

    def valid_external_id(self, external_id: str) -> bool:
        return _ENTRY_ID.fullmatch(external_id) is not None

    async def _entry(self, external_id: str) -> FilmEntry:
        if not _ENTRY_ID.fullmatch(external_id):
            raise ItemNotFoundError
        directory = self._directory()
        entry: FilmEntry | None
        if self.settings.backend is Backend.FILMLIST:
            entry = await asyncio.to_thread(index.get, directory, external_id)
        else:
            entry = await asyncio.to_thread(index.recall, directory, external_id)
        if entry is None:
            raise ItemNotFoundError
        return entry

    @staticmethod
    def _offset(cursor: str | None) -> int:
        if cursor is None:
            return 0
        offset = parse_decimal(cursor, max_digits=6)
        if offset is None or offset > MAX_OFFSET:
            raise InvalidCursorError
        return offset

    # Film list import

    async def refresh(self, *, force: bool = False) -> RefreshResult:
        """Import the film list into the local index when it is due.

        Called by the monitoring job (WP-S6). Only for the film list backend.
        """
        settings = self.settings
        if settings.backend is not Backend.FILMLIST:
            return RefreshResult(updated=False, info=None)
        directory = self._directory()
        async with self._refresh_lock:
            current = await asyncio.to_thread(index.read_info, directory)
            now = self.context.clock()
            interval = timedelta(hours=settings.refresh_interval_hours)
            if not force and current is not None and now - current.imported_at < interval:
                return RefreshResult(updated=False, info=current)
            return await self._import(directory, now)

    async def _import(self, directory: Path, now: datetime) -> RefreshResult:
        settings = self.settings
        policy = self.url_policy
        url = validate_url(settings.filmlist_url, policy)
        compressed_limit = settings.max_filmlist_size_mib * _MIB
        decoder = FilmlistDecoder(max_bytes=compressed_limit * DECOMPRESSION_RATIO_LIMIT)
        parser = FilmlistParser(
            channels=settings.channels, max_entries=settings.max_filmlist_entries
        )
        builder = await asyncio.to_thread(index.IndexBuilder, directory)
        try:
            async with (
                self._client() as client,
                client.stream("GET", url, policy, headers=IDENTITY) as response,
            ):
                if response.status_code != 200:
                    raise FetchError(FetchFailure.HTTP_STATUS, status=response.status_code)
                pending = bytearray()
                async for chunk in response.iter_bytes(max_bytes=compressed_limit):
                    pending += chunk
                    if len(pending) >= _FEED_BYTES:
                        data = bytes(pending)
                        pending.clear()
                        await asyncio.to_thread(_feed, decoder, parser, builder, data)
                await asyncio.to_thread(_finish, decoder, parser, builder, bytes(pending))
            header = parser.header
            info = await asyncio.to_thread(
                builder.commit,
                list_created_at=header.created_at if header else None,
                list_id=header.list_id if header else "",
                source=url.url,
                now=now,
            )
        except BaseException:
            await asyncio.to_thread(builder.abort)
            raise
        log.info(
            "source_mediathekview_imported",
            entries=info.entries,
            skipped=parser.skipped,
            list_created_at=info.list_created_at.isoformat() if info.list_created_at else None,
        )
        return RefreshResult(updated=True, info=info, skipped_entries=parser.skipped)

    async def index_info(self) -> index.IndexInfo | None:
        return await asyncio.to_thread(index.read_info, self._directory())

    # Capabilities

    async def search(self, query: SearchQuery, *, cursor: str | None = None) -> SearchPage:
        offset = self._offset(cursor)
        size = self.settings.page_size
        now = self.context.clock()
        entries: list[FilmEntry]
        total: int | None
        if self.settings.backend is Backend.FILMLIST:
            directory = self._directory()
            try:
                entries, total = await asyncio.to_thread(
                    index.search, directory, query, offset=offset, limit=size, now=now
                )
            except FileNotFoundError:
                raise ProviderNotReadyError("the film list has not been imported yet") from None
        else:
            entries, total = await self._search_web(query, offset=offset, size=size, now=now)
        following = offset + size
        more = following < total if total is not None else len(entries) == size
        return SearchPage(
            provider_id=self.info.id,
            items=tuple(self._item(entry) for entry in entries),
            next_cursor=str(following) if more and following <= MAX_OFFSET else None,
            total=total,
        )

    async def _search_web(
        self, query: SearchQuery, *, offset: int, size: int, now: datetime
    ) -> tuple[list[FilmEntry], int | None]:
        policy = self.url_policy
        async with self._client() as client:
            result = await web.search(
                client,
                self.settings.mediathekviewweb_url,
                policy,
                query,
                offset=offset,
                size=size,
            )
        if self.context.state_directory is not None:
            await asyncio.to_thread(index.remember, self._directory(), result.entries, now)
        return result.entries, result.total

    async def get_item(self, external_id: str) -> RemoteItem:
        return self._item(await self._entry(external_id))

    async def list_formats(self, item: RemoteItem) -> list[MediaFormat]:
        entry = await self._entry(item.external_id)
        formats: list[MediaFormat] = []
        for quality, url in _quality_urls(entry):
            extension = PurePosixPath(urlsplit(url).path).suffix.lstrip(".").lower()
            formats.append(
                MediaFormat(
                    format_id=quality.value,
                    container=extension or None,
                    filesize_bytes=entry.size_bytes if quality is Quality.NORMAL else None,
                    language=language_of(entry.channel),
                )
            )
        return formats

    async def list_subtitles(self, item: RemoteItem) -> list[SubtitleTrack]:
        entry = await self._entry(item.external_id)
        if entry.url_subtitle is None:
            return []
        extension = PurePosixPath(urlsplit(entry.url_subtitle).path).suffix.lstrip(".").lower()
        subtitle_format = {"xml": "ttml", "ttml": "ttml", "vtt": "vtt", "srt": "srt"}
        return [
            SubtitleTrack(
                language=language_of(entry.channel),
                format=subtitle_format.get(extension, extension or "ttml"),
            )
        ]

    async def download(
        self,
        external_id: str,
        directory: Path,
        *,
        quality: Quality = Quality.HD,
        filename: str | None = None,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download an item as a private copy (see the module documentation).

        Checks the permission itself as well, so a caller cannot skip it.
        """
        entry = await self._entry(external_id)
        item = self._item(entry)
        decision = decide_download(
            capabilities=self.info.capabilities,
            rules=self.info.download_rules,
            item=item,
            rights_basis=None,
            now=self.context.clock(),
            private_copy_confirmed=self.private_copy_confirmed,
        )
        if not decision.permitted:
            raise DownloadNotPermittedError(decision.reason.value)
        url_text = _pick_quality(entry, quality)
        policy = self.url_policy
        url = validate_url(url_text, policy)
        extension = PurePosixPath(urlsplit(url_text).path).suffix or ".mp4"
        name = safe_filename(filename or f"{entry.topic} - {entry.title}{extension}")
        async with self._client() as client:
            return await download_file(
                client,
                url,
                policy,
                directory,
                name,
                max_bytes=self.settings.max_file_size_mib * _MIB,
                check_media=_check_media,
                progress=progress,
            )

    async def fetch(
        self,
        request: DownloadRequest,
        directory: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download manager entry point; option ``quality`` (default ``hd``)."""
        quality = Quality(request.options.get("quality", Quality.HD.value))
        return await self.download(
            request.external_id, directory, quality=quality, progress=progress
        )

    async def self_test(self) -> list[SelfTestCheck]:
        settings = self.settings
        checks: list[SelfTestCheck] = []
        if self.context.state_directory is None:
            checks.append(SelfTestCheck("state_directory", False, "not configured"))
        if settings.backend is Backend.FILMLIST:
            if self.context.state_directory is not None:
                current = await self.index_info()
                detail = (
                    f"{current.entries} entries, imported {current.imported_at.isoformat()}"
                    if current
                    else "not imported yet"
                )
                checks.append(SelfTestCheck("film_list", current is not None, detail))
            checks.append(await self._probe(settings.filmlist_url, "HEAD"))
        else:
            checks.append(await self._probe_web())
        return checks

    async def _probe(self, url_text: str, method: str) -> SelfTestCheck:
        try:
            url = validate_url(url_text, self.url_policy)
            async with (
                self._client() as client,
                client.stream(method, url, self.url_policy, headers=IDENTITY) as response,
            ):
                passed = response.status_code == 200
                return SelfTestCheck("source", passed, f"HTTP {response.status_code}")
        except SourceError as error:
            return SelfTestCheck("source", False, error.code)

    async def _probe_web(self) -> SelfTestCheck:
        try:
            async with self._client() as client:
                await web.search(
                    client,
                    self.settings.mediathekviewweb_url,
                    self.url_policy,
                    SearchQuery(),
                    offset=0,
                    size=1,
                )
        except SourceError as error:
            return SelfTestCheck("source", False, error.code)
        return SelfTestCheck("source", True, "search answered")


def _quality_urls(entry: FilmEntry) -> list[tuple[Quality, str]]:
    candidates = [
        (Quality.LOW, entry.url_low),
        (Quality.NORMAL, entry.url),
        (Quality.HD, entry.url_hd),
    ]
    return [(quality, url) for quality, url in candidates if url]


def _pick_quality(entry: FilmEntry, wanted: Quality) -> str:
    """The wanted quality, else the next lower one, else the next higher one."""
    available = dict(_quality_urls(entry))
    order = [Quality.LOW, Quality.NORMAL, Quality.HD]
    position = order.index(wanted)
    for quality in [*reversed(order[: position + 1]), *order[position + 1 :]]:
        if quality in available:
            return available[quality]
    return entry.url


def _check_media(response: SafeResponse, name: str) -> str:
    content_type = response.headers.get("content-type", "")
    if kind_for_content_type(content_type, name) is None:
        raise FetchError(FetchFailure.NOT_MEDIA)
    return str(content_type).split(";", 1)[0].strip().lower()


def _feed(
    decoder: FilmlistDecoder, parser: FilmlistParser, builder: index.IndexBuilder, data: bytes
) -> None:
    builder.add(parser.feed(decoder.decode(data)))


def _finish(
    decoder: FilmlistDecoder, parser: FilmlistParser, builder: index.IndexBuilder, data: bytes
) -> None:
    entries = parser.feed(decoder.decode(data))
    entries += parser.feed(decoder.finish())
    entries += parser.close()
    builder.add(entries)


__all__ = [
    "Backend",
    "FilmlistError",
    "MediathekViewConfig",
    "MediathekViewProvider",
    "Quality",
    "RefreshResult",
]
