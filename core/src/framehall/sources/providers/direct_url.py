"""Direct URL provider: single video or audio files served over HTTP(S).

Whether a copy is permitted depends only on the file, so downloads need a
rights basis recorded for the source (docs/sources/PROVIDERS.md section 8).
Every request goes through :class:`SafeHttpClient`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from typing import Final
from urllib.parse import unquote

from pydantic import Field, field_validator

from framehall.sources.capabilities import (
    Capability,
    DownloadRules,
    RightsBasis,
    decide_download,
)
from framehall.sources.errors import DownloadNotPermittedError
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient, SafeResponse
from framehall.sources.media import kind_for_content_type
from framehall.sources.models import ItemKind, RemoteItem
from framehall.sources.paths import safe_filename
from framehall.sources.provider import DownloadRequest, Provider, ProviderConfig, ProviderInfo
from framehall.sources.transfer import (
    IDENTITY,
    DownloadOutcome,
    ProgressCallback,
    content_length,
    content_range_total,
    download_file,
)
from framehall.sources.urls import NetworkScope, UrlPolicy, ValidatedUrl, validate_url

_MIB: Final = 1024 * 1024


class DirectUrlConfig(ProviderConfig):
    allow_local_network: bool = False
    """Also reach the local networks and hosts the administrator listed."""
    extra_ports: frozenset[int] = Field(default=frozenset(), max_length=20)
    """Ports besides 80 and 443, for example 8080."""
    max_file_size_mib: int = Field(default=51_200, ge=1, le=2_097_152)

    @field_validator("extra_ports")
    @classmethod
    def _check_ports(cls, ports: frozenset[int]) -> frozenset[int]:
        if any(not 1 <= port <= 65535 for port in ports):
            msg = "ports must be between 1 and 65535"
            raise ValueError(msg)
        return ports

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mib * _MIB


@dataclass(frozen=True, slots=True)
class Probe:
    url: ValidatedUrl
    content_type: str
    kind: ItemKind
    filename: str
    size_bytes: int | None
    modified_at: datetime | None


def _filename_from(response: SafeResponse) -> str:
    disposition = response.headers.get("content-disposition")
    if disposition:
        message = Message()
        message["content-disposition"] = disposition
        name = message.get_filename()
        if name:
            return safe_filename(name)
    last_segment = PurePosixPath(unquote(response.url.path)).name
    return safe_filename(last_segment)


def _modified_at(response: SafeResponse) -> datetime | None:
    value = response.headers.get("last-modified")
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.utcoffset() is not None else None


class DirectUrlProvider(Provider):
    info = ProviderInfo(
        id="direct-url",
        name="Direct URL",
        description="Single video or audio files served over HTTP or HTTPS.",
        capabilities=frozenset({Capability.RESOLVE_ITEM, Capability.DOWNLOAD}),
        url_policy=UrlPolicy(schemes=frozenset({"https", "http"}), ports=frozenset({80, 443})),
        download_rules=DownloadRules(
            rights_bases=frozenset({RightsBasis.RIGHTS_HOLDER, RightsBasis.WRITTEN_PERMISSION})
        ),
        config_model=DirectUrlConfig,
        limitations=(
            "Single files only; no web pages, playlists or streaming manifests.",
            "Downloads need a rights basis recorded for the source.",
            "No logins, cookies or proxies.",
        ),
    )

    @property
    def settings(self) -> DirectUrlConfig:
        if not isinstance(self.config, DirectUrlConfig):
            raise TypeError("DirectUrlProvider needs a DirectUrlConfig")
        return self.config

    @property
    def url_policy(self) -> UrlPolicy:
        settings = self.settings
        base = super().url_policy
        scope = NetworkScope.LOCAL if settings.allow_local_network else NetworkScope.PUBLIC
        ports = (base.ports or frozenset()) | settings.extra_ports
        return replace(base, network_scope=scope, ports=ports)

    def handles(self, url: ValidatedUrl) -> bool:
        return True

    def _client(self) -> SafeHttpClient:
        return SafeHttpClient(
            resolver=self.context.resolver,
            transport=self.context.http_transport,
            gateway=self.context.egress_gateway,
        )

    def _media_kind(self, response: SafeResponse, filename: str) -> tuple[str, ItemKind]:
        content_type = response.headers.get("content-type", "")
        kind = kind_for_content_type(content_type, filename)
        if kind is None:
            raise FetchError(FetchFailure.NOT_MEDIA)
        return content_type.split(";", 1)[0].strip().lower(), kind

    async def probe(self, url: ValidatedUrl) -> Probe:
        """Ask the server about the file without downloading it."""
        async with self._client() as client:
            async with client.stream("HEAD", url, self.url_policy, headers=IDENTITY) as response:
                if response.status_code == 200:
                    return self._probe_result(response, content_length(response))
                if response.status_code not in (403, 405, 501):
                    raise FetchError(FetchFailure.HTTP_STATUS, status=response.status_code)
            ranged = {**IDENTITY, "Range": "bytes=0-0"}
            async with client.stream("GET", url, self.url_policy, headers=ranged) as response:
                if response.status_code == 206:
                    total = content_range_total(response.headers.get("content-range"))
                    return self._probe_result(response, total)
                if response.status_code == 200:
                    return self._probe_result(response, content_length(response))
                raise FetchError(FetchFailure.HTTP_STATUS, status=response.status_code)

    def _probe_result(self, response: SafeResponse, size: int | None) -> Probe:
        filename = _filename_from(response)
        content_type, kind = self._media_kind(response, filename)
        if size is not None and size > self.settings.max_file_size_bytes:
            raise FetchError(FetchFailure.TOO_LARGE)
        return Probe(
            url=response.url,
            content_type=content_type,
            kind=kind,
            filename=filename,
            size_bytes=size,
            modified_at=_modified_at(response),
        )

    async def resolve_item(self, url: ValidatedUrl) -> RemoteItem:
        return self._item(url, await self.probe(url))

    def _item(self, url: ValidatedUrl, probe: Probe) -> RemoteItem:
        return RemoteItem(
            provider_id=self.info.id,
            external_id=url.url,
            kind=probe.kind,
            title=PurePosixPath(probe.filename).stem or probe.filename,
            url=url.url,
            size_bytes=probe.size_bytes,
            published_at=probe.modified_at,
        )

    async def fetch(
        self,
        request: DownloadRequest,
        directory: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download manager entry point: ``external_id`` is the URL; the URL and
        the download permission are checked again."""
        url = validate_url(request.external_id, self.url_policy)
        probe = await self.probe(url)
        decision = decide_download(
            capabilities=self.info.capabilities,
            rules=self.info.download_rules,
            item=self._item(url, probe),
            rights_basis=request.rights_basis,
            now=self.context.clock(),
        )
        if not decision.permitted:
            raise DownloadNotPermittedError(decision.reason.value)
        return await self.download(url, directory, probe.filename, progress=progress)

    async def download(
        self,
        url: ValidatedUrl,
        directory: Path,
        filename: str,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download ``url`` into ``directory`` as ``filename`` (see ``sources.transfer``).

        The caller (download manager) has already checked the download
        permission and chosen a directory inside a configured destination.
        """
        async with self._client() as client:
            return await download_file(
                client,
                url,
                self.url_policy,
                directory,
                filename,
                max_bytes=self.settings.max_file_size_bytes,
                check_media=lambda response, name: self._media_kind(response, name)[0],
                progress=progress,
            )
