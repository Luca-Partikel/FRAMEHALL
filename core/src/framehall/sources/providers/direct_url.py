"""Direct URL provider: single video or audio files served over HTTP(S).

Whether a copy is permitted depends only on the file, so downloads need a
rights basis recorded for the source (docs/sources/PROVIDERS.md section 8).
Every request goes through :class:`SafeHttpClient`.
"""

from __future__ import annotations

import asyncio
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from typing import Final
from urllib.parse import unquote

from pydantic import Field, field_validator

from framehall.sources.capabilities import Capability, DownloadRules, RightsBasis
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient, SafeResponse
from framehall.sources.media import kind_for_content_type
from framehall.sources.models import ItemKind, RemoteItem
from framehall.sources.paths import (
    MAX_NAME_BYTES,
    PathRejectedError,
    PathRejection,
    safe_filename,
)
from framehall.sources.provider import Provider, ProviderConfig, ProviderInfo
from framehall.sources.urls import NetworkScope, UrlPolicy, ValidatedUrl

PARTIAL_SUFFIX: Final = ".part"
_MIB: Final = 1024 * 1024

type ProgressCallback = Callable[[int, int | None], None]
"""Called with ``(bytes on disk, expected total or None)``."""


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


@dataclass(frozen=True, slots=True)
class DownloadOutcome:
    """A finished download. ``content_type`` is ``None`` when the partial file
    was already complete and the server sent no body."""

    path: Path
    size_bytes: int
    resumed: bool
    content_type: str | None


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


def _content_range_total(value: str | None) -> int | None:
    # "bytes 0-0/12345" or "bytes 0-0/*"
    if not value or "/" not in value:
        return None
    total = value.rsplit("/", 1)[1].strip()
    return int(total) if total.isdigit() else None


def _content_range_start(value: str | None) -> int | None:
    if not value or not value.startswith("bytes "):
        return None
    start = value[6:].split("-", 1)[0].strip()
    return int(start) if start.isdigit() else None


def _content_length(response: SafeResponse) -> int | None:
    value = response.headers.get("content-length", "")
    return int(value) if value.isdigit() else None


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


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
        return SafeHttpClient(resolver=self.context.resolver, transport=self.context.http_transport)

    def _media_kind(self, response: SafeResponse, filename: str) -> tuple[str, ItemKind]:
        content_type = response.headers.get("content-type", "")
        kind = kind_for_content_type(content_type, filename)
        if kind is None:
            raise FetchError(FetchFailure.NOT_MEDIA)
        return content_type.split(";", 1)[0].strip().lower(), kind

    async def probe(self, url: ValidatedUrl) -> Probe:
        """Ask the server about the file without downloading it."""
        async with self._client() as client:
            async with client.stream("HEAD", url, self.url_policy) as response:
                if response.status_code == 200:
                    return self._probe_result(response, _content_length(response))
                if response.status_code not in (403, 405, 501):
                    raise FetchError(FetchFailure.HTTP_STATUS, status=response.status_code)
            ranged = {"Range": "bytes=0-0"}
            async with client.stream("GET", url, self.url_policy, headers=ranged) as response:
                if response.status_code == 206:
                    total = _content_range_total(response.headers.get("content-range"))
                    return self._probe_result(response, total)
                if response.status_code == 200:
                    return self._probe_result(response, _content_length(response))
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
        probe = await self.probe(url)
        return RemoteItem(
            provider_id=self.info.id,
            external_id=url.url,
            kind=probe.kind,
            title=PurePosixPath(probe.filename).stem or probe.filename,
            url=url.url,
            size_bytes=probe.size_bytes,
            published_at=probe.modified_at,
        )

    async def download(
        self,
        url: ValidatedUrl,
        directory: Path,
        filename: str,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download ``url`` into ``directory`` as ``filename``.

        Data goes to ``<filename>.part`` first; an existing partial file is
        resumed with a range request when the server supports it. The final
        file never replaces an existing one. The caller (download manager)
        has already checked the download permission and chosen a directory
        inside a configured destination.
        """
        if not directory.is_absolute():
            raise PathRejectedError(PathRejection.INVALID)
        directory = await asyncio.to_thread(directory.resolve, True)
        if not await asyncio.to_thread(directory.is_dir):
            raise PathRejectedError(PathRejection.NOT_A_DIRECTORY)
        name = safe_filename(filename, max_bytes=MAX_NAME_BYTES - len(PARTIAL_SUFFIX))
        target = directory / name
        partial = directory / f"{name}{PARTIAL_SUFFIX}"
        if await asyncio.to_thread(os.path.lexists, target):
            raise PathRejectedError(PathRejection.ALREADY_EXISTS)
        offset = await asyncio.to_thread(_partial_size, partial)
        limit = self.settings.max_file_size_bytes
        headers = {"Range": f"bytes={offset}-"} if offset else {}

        async with (
            self._client() as client,
            client.stream("GET", url, self.url_policy, headers=headers) as response,
        ):
            status = response.status_code
            content_range = response.headers.get("content-range")
            resumed = False
            if status == 206 and offset:
                if _content_range_start(content_range) != offset:
                    # The server sent another part than asked for: start over next time.
                    await asyncio.to_thread(_truncate, partial)
                    raise FetchError(FetchFailure.PROTOCOL)
                resumed = True
            elif status == 200:
                offset = 0
            elif (
                status == 416
                and offset
                and offset <= limit
                and _content_range_total(content_range) == offset
            ):
                # The partial file is already complete; only publishing was missing.
                resumed = True
            elif status == 416 and offset:
                await asyncio.to_thread(_truncate, partial)
                raise FetchError(FetchFailure.HTTP_STATUS, status=status)
            else:
                raise FetchError(FetchFailure.HTTP_STATUS, status=status)
            content_type: str | None
            if status == 416:
                content_type, written = None, offset
            else:
                content_type, written = await self._receive(
                    response, partial, offset, limit, name, progress
                )
        await asyncio.to_thread(_publish, partial, target)
        return DownloadOutcome(
            path=target, size_bytes=written, resumed=resumed, content_type=content_type
        )

    async def _receive(
        self,
        response: SafeResponse,
        partial: Path,
        offset: int,
        limit: int,
        name: str,
        progress: ProgressCallback | None,
    ) -> tuple[str, int]:
        content_type, _ = self._media_kind(response, name)
        length = _content_length(response)
        expected = offset + length if length is not None else None
        if expected is not None and expected > limit:
            raise FetchError(FetchFailure.TOO_LARGE)
        written = await self._write(response, partial, offset, limit, expected, progress)
        if expected is not None and written != expected:
            raise FetchError(FetchFailure.PROTOCOL)
        return content_type, written

    async def _write(
        self,
        response: SafeResponse,
        partial: Path,
        offset: int,
        limit: int,
        expected: int | None,
        progress: ProgressCallback | None,
    ) -> int:
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_APPEND if offset else os.O_TRUNC)
        fd = await asyncio.to_thread(os.open, partial, flags, 0o640)
        written = offset
        try:
            async for chunk in response.iter_bytes(max_bytes=limit - offset):
                await asyncio.to_thread(_write_all, fd, chunk)
                written += len(chunk)
                if progress is not None:
                    progress(written, expected)
            await asyncio.to_thread(os.fsync, fd)
        finally:
            await asyncio.to_thread(os.close, fd)
        return written


def _partial_size(partial: Path) -> int:
    """Size of a resumable partial file; refuses anything but a regular file."""
    try:
        info = partial.lstat()
    except FileNotFoundError:
        return 0
    if not stat.S_ISREG(info.st_mode):
        raise PathRejectedError(PathRejection.SPECIAL_FILE)
    return info.st_size


def _truncate(partial: Path) -> None:
    fd = os.open(partial, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
    os.close(fd)


def _publish(partial: Path, target: Path) -> None:
    """Move the finished partial file into place without replacing anything."""
    try:
        os.link(partial, target)
    except FileExistsError:
        raise PathRejectedError(PathRejection.ALREADY_EXISTS) from None
    except OSError:
        # Filesystems without hard links (some network shares). The standard
        # library has no rename that refuses to replace, so a file created
        # between this check and the rename would be replaced.
        if os.path.lexists(target):
            raise PathRejectedError(PathRejection.ALREADY_EXISTS) from None
        os.rename(partial, target)
        return
    os.unlink(partial)
