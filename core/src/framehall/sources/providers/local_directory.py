"""Local directory provider: media files on the server or on mounted shares.

Administrators configure named roots (``movies: /srv/media/incoming``).
Locations are ``<root>/<relative path>``; nothing outside a root is
reachable, and files are only read.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final

import structlog
from pydantic import Field, field_validator

from framehall.sources.capabilities import Capability, DownloadRules
from framehall.sources.errors import DownloadAbortedError, InvalidCursorError
from framehall.sources.media import kind_for_extension
from framehall.sources.models import (
    CollectionKind,
    CollectionPage,
    ItemReference,
    RemoteItem,
)
from framehall.sources.numbers import parse_decimal
from framehall.sources.paths import (
    ROOT_NAME_PATTERN,
    LocalRoot,
    PathRejectedError,
    PathRejection,
    check_relative_path,
    move_without_replacing,
    open_inside,
    resolve_inside,
    safe_filename,
    scan_directory,
)
from framehall.sources.provider import (
    DownloadRequest,
    Provider,
    ProviderConfig,
    ProviderInfo,
    SelfTestCheck,
)
from framehall.sources.transfer import PARTIAL_SUFFIX, DownloadOutcome, ProgressCallback
from framehall.sources.urls import UrlPolicy, ValidatedUrl

log = structlog.get_logger(__name__)

LOCATION_SCHEME: Final = "local:"
COPY_CHUNK_BYTES: Final = 1024 * 1024


class LocalDirectoryConfig(ProviderConfig):
    roots: dict[str, Path] = Field(default_factory=dict)
    include_hidden: bool = False
    max_depth: int = Field(default=8, ge=0, le=32)
    max_entries: int = Field(default=10_000, ge=1, le=100_000)
    page_size: int = Field(default=500, ge=1, le=5_000)

    @field_validator("roots")
    @classmethod
    def _check_roots(cls, roots: dict[str, Path]) -> dict[str, Path]:
        for name, path in roots.items():
            if not ROOT_NAME_PATTERN.fullmatch(name):
                msg = f"root names must match {ROOT_NAME_PATTERN.pattern}"
                raise ValueError(msg)
            if not path.is_absolute() or ".." in path.parts:
                msg = "root paths must be absolute and must not contain '..'"
                raise ValueError(msg)
        return roots


class LocalDirectoryProvider(Provider):
    info = ProviderInfo(
        id="local-directory",
        name="Local directories",
        description="Video and audio files in directories on the server or on mounted shares.",
        capabilities=frozenset(
            {Capability.LIST_DIRECTORY, Capability.MONITOR, Capability.DOWNLOAD}
        ),
        url_policy=UrlPolicy(schemes=frozenset()),
        download_rules=DownloadRules(own_storage=True),
        config_model=LocalDirectoryConfig,
        limitations=(
            "Reads files only; never changes, moves or deletes them.",
            "Only directories configured as roots are reachable.",
            "Symbolic links that lead outside a root are skipped.",
            "Each listing page rescans the directory.",
        ),
    )

    @property
    def settings(self) -> LocalDirectoryConfig:
        if not isinstance(self.config, LocalDirectoryConfig):
            raise TypeError("LocalDirectoryProvider needs a LocalDirectoryConfig")
        return self.config

    def handles(self, url: ValidatedUrl) -> bool:
        return False

    def _open_root(self, name: str) -> LocalRoot:
        path = self.settings.roots.get(name)
        if path is None:
            raise PathRejectedError(PathRejection.UNKNOWN_ROOT)
        return LocalRoot.open(name, path, protected=self.context.protected_paths)

    @staticmethod
    def _split(location: str) -> tuple[str, str]:
        location = location.removeprefix(LOCATION_SCHEME)
        root_name, _, relative = location.partition("/")
        return root_name, relative

    async def list_directory(self, location: str, *, cursor: str | None = None) -> CollectionPage:
        root_name, relative = self._split(location)
        clean = _clean(relative)
        root = await asyncio.to_thread(self._open_root, root_name)
        settings = self.settings
        result = await asyncio.to_thread(
            scan_directory,
            root,
            relative,
            max_depth=settings.max_depth,
            include_hidden=settings.include_hidden,
            max_entries=settings.max_entries,
        )
        if result.truncated:
            log.warning(
                "source_local_listing_truncated", root=root_name, limit=settings.max_entries
            )
        start = _parse_cursor(cursor, len(result.files))
        end = start + settings.page_size
        entries = tuple(
            ItemReference(
                external_id=f"{root.name}/{file.relative_path}",
                url=f"{LOCATION_SCHEME}{root.name}/{file.relative_path}",
                title=PurePosixPath(file.relative_path).stem,
                published_at=file.modified_at,
            )
            for file in result.files[start:end]
        )
        identifier = f"{root.name}/{clean}" if clean else root.name
        return CollectionPage(
            provider_id=self.info.id,
            external_id=identifier,
            kind=CollectionKind.DIRECTORY,
            title=PurePosixPath(clean).name or root.name,
            url=f"{LOCATION_SCHEME}{identifier}",
            entries=entries,
            next_cursor=str(end) if end < len(result.files) else None,
            truncated=result.truncated,
        )

    async def resolve_location(self, location: str) -> RemoteItem:
        """Details of one media file, for import."""
        root_name, relative = self._split(location)
        root = await asyncio.to_thread(self._open_root, root_name)
        path = await asyncio.to_thread(resolve_inside, root, relative, expect="file")
        kind = kind_for_extension(path.name)
        if kind is None:
            raise PathRejectedError(PathRejection.NOT_A_FILE)
        info = await asyncio.to_thread(path.stat)
        clean = _clean(relative)
        return RemoteItem(
            provider_id=self.info.id,
            external_id=f"{root.name}/{clean}",
            kind=kind,
            title=PurePosixPath(clean).stem,
            url=f"{LOCATION_SCHEME}{root.name}/{clean}",
            size_bytes=info.st_size,
            published_at=datetime.fromtimestamp(info.st_mtime, UTC),
        )

    async def fetch(
        self,
        request: DownloadRequest,
        directory: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Copy one media file into ``directory`` (``external_id`` is ``<root>/<path>``).

        The source is opened with the checks of ``open_inside`` (N4) and read
        through its descriptor; it is never changed. An interrupted copy
        starts again from the beginning.
        """
        root_name, relative = self._split(request.external_id)
        if kind_for_extension(PurePosixPath(relative).name) is None:
            raise PathRejectedError(PathRejection.NOT_A_FILE)
        root = await asyncio.to_thread(self._open_root, root_name)
        cancel = threading.Event()
        try:
            return await asyncio.to_thread(
                _copy_into, root, relative, directory, progress=progress, cancel=cancel
            )
        except asyncio.CancelledError:
            cancel.set()
            raise

    async def self_test(self) -> Sequence[SelfTestCheck]:
        roots = self.settings.roots
        if not roots:
            return [SelfTestCheck("roots", passed=False, detail="no roots configured")]
        return await asyncio.to_thread(self._check_roots, roots)

    def _check_roots(self, roots: dict[str, Path]) -> list[SelfTestCheck]:
        checks: list[SelfTestCheck] = []
        for name, path in roots.items():
            try:
                root = LocalRoot.open(name, path, protected=self.context.protected_paths)
            except PathRejectedError as error:
                checks.append(SelfTestCheck(f"root:{name}", False, error.reason.value))
                continue
            readable = os.access(root.path, os.R_OK | os.X_OK)
            checks.append(
                SelfTestCheck(f"root:{name}", readable, "" if readable else "not readable")
            )
        return checks


def _clean(relative: str) -> str:
    """The canonical form of a relative path; empty for the root itself."""
    path = check_relative_path(relative)
    return "" if path == PurePosixPath() else str(path)


def _parse_cursor(cursor: str | None, total: int) -> int:
    if cursor is None:
        return 0
    value = parse_decimal(cursor, max_digits=9)
    if value is None or value > total:
        raise InvalidCursorError
    return value


def _copy_into(
    root: LocalRoot,
    relative: str,
    directory: Path,
    *,
    progress: ProgressCallback | None,
    cancel: threading.Event,
) -> DownloadOutcome:
    name = safe_filename(PurePosixPath(relative).name)
    partial = directory / f"{name}{PARTIAL_SUFFIX}"
    target = directory / name
    copied = 0
    with open_inside(root, relative) as source:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(partial, flags, 0o600)
        try:
            while chunk := os.read(source.fd, COPY_CHUNK_BYTES):
                if cancel.is_set():
                    raise DownloadAbortedError("cancelled")
                view = memoryview(chunk)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                copied += len(chunk)
                if progress is not None:
                    progress(copied, source.size_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)
    move_without_replacing(partial, target)
    return DownloadOutcome(path=target, size_bytes=copied, resumed=False, content_type=None)
