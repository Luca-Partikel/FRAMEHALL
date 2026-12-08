"""Server settings of the Source Manager (``FRAMEHALL_SOURCES_*``).

Server configuration only, never the API: whoever administers FRAMEHALL
through the web must not choose which folders the downloader writes to or
which programs it starts (security reviews Y-2 and LR-4).

- ``downloads_dir``: downloads that are not imported into a library;
  default ``<data_dir>/downloads``.
- ``state_dir``: provider caches (the MediathekView index, the yt-dlp
  cache); default ``<data_dir>/sources``.
- ``import_roots``: folders inside the media roots that downloads may be
  imported into, comma-separated. Each must be exactly the root of one
  library, strictly inside a media root and overlapping no other library
  (security note IR-1, checked per download and per attempt). Only the
  ``downloader`` container mounts them read-write.
- ``ffmpeg_path`` and ``deno_path``: programs for the YouTube provider;
  unset means the server's ``PATH``.
- Queue limits, the attempt time limit and the free-space reserve
  (``downloads.scheduler.QueueLimits``, ``downloads.storage.StoragePolicy``).
- ``egress_gateway``: ``host:port`` of the egress gateway
  (``framehall.sources.gateway``). Set in the ``downloader`` container, which
  then reaches the internet only through it; unset connects directly.
"""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from framehall.config import Settings
from framehall.sources.downloads.retry import RetryPolicy
from framehall.sources.downloads.scheduler import QueueLimits
from framehall.sources.downloads.storage import GIB, StoragePolicy
from framehall.sources.egress import GatewayAddress
from framehall.sources.provider import ToolPaths

MAX_IMPORT_ROOTS: Final = 16
_MAX_PATH_LENGTH: Final = 4096


def _check_path(name: str, value: Path) -> Path:
    text = str(value)
    if not value.is_absolute() or not text.isprintable() or len(text) > _MAX_PATH_LENGTH:
        msg = f"{name}: {text!r} is not an absolute path"
        raise ValueError(msg)
    if "$" in text or text.startswith("~"):
        # yt-dlp expands both in its paths (security review Y-1).
        msg = f"{name}: {text!r} must not contain '$' or start with '~'"
        raise ValueError(msg)
    return value


class SourcesSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FRAMEHALL_SOURCES_", extra="ignore", frozen=True)

    downloads_dir: Path | None = None
    state_dir: Path | None = None
    import_roots: Annotated[list[Path], NoDecode] = Field(default_factory=list)
    ffmpeg_path: Path | None = None
    deno_path: Path | None = None
    max_running: int = Field(default=3, ge=1, le=16)
    max_running_per_provider: int = Field(default=2, ge=1, le=16)
    attempt_time_limit_minutes: int = Field(default=360, ge=1, le=7 * 24 * 60)
    max_attempts: int = Field(default=5, ge=1, le=100)
    min_free_gib: int = Field(default=2, ge=0, le=100_000)
    min_free_percent: int = Field(default=2, ge=0, le=50)
    join_language_versions: bool = False
    """Join a MediathekView film's German and original version into one file
    and remove the two downloaded files (docs/sources/LANGUAGE_VERSIONS.md).
    Off unless the administrator turns it on (security condition C7)."""
    egress_gateway: Annotated[GatewayAddress | None, NoDecode] = None
    """``host:port`` of the egress gateway; set in the ``downloader``
    container, which has no other way out (security review DL-2)."""

    @field_validator("egress_gateway", mode="before")
    @classmethod
    def _parse_egress_gateway(cls, value: Any) -> Any:
        if isinstance(value, str):
            return GatewayAddress.parse(value) if value.strip() else None
        return value

    @field_validator("import_roots", mode="before")
    @classmethod
    def _split_import_roots(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [Path(item.strip()) for item in value.split(",") if item.strip()]
        return value

    @field_validator("import_roots")
    @classmethod
    def _check_import_roots(cls, value: list[Path]) -> list[Path]:
        if len(value) > MAX_IMPORT_ROOTS:
            msg = f"import_roots: at most {MAX_IMPORT_ROOTS} folders"
            raise ValueError(msg)
        return [_check_path("import_roots", item) for item in value]

    @field_validator("downloads_dir", "state_dir", "ffmpeg_path", "deno_path")
    @classmethod
    def _check_paths(cls, value: Path | None) -> Path | None:
        return None if value is None else _check_path("path", value)

    def downloads_directory(self, settings: Settings) -> Path:
        return self.downloads_dir or settings.data_dir / "downloads"

    def state_directory(self, settings: Settings) -> Path:
        return self.state_dir or settings.data_dir / "sources"

    @property
    def tools(self) -> ToolPaths:
        return ToolPaths(ffmpeg=self.ffmpeg_path, deno=self.deno_path)

    @property
    def queue_limits(self) -> QueueLimits:
        return QueueLimits(
            max_running=self.max_running,
            max_running_per_provider=self.max_running_per_provider,
            time_limit=timedelta(minutes=self.attempt_time_limit_minutes),
        )

    @property
    def retry_policy(self) -> RetryPolicy:
        return RetryPolicy(max_attempts=self.max_attempts)

    @property
    def storage_policy(self) -> StoragePolicy:
        return StoragePolicy(
            min_free_bytes=self.min_free_gib * GIB, min_free_percent=self.min_free_percent
        )


@lru_cache(maxsize=1)
def get_sources_settings() -> SourcesSettings:
    return SourcesSettings()
