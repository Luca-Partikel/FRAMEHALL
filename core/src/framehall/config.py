"""Process settings, read from ``FRAMEHALL_*`` environment variables.

Secrets (database and Redis URLs) can also be supplied through files, for
example Docker secrets: set ``FRAMEHALL_DATABASE_URL_FILE`` instead of
``FRAMEHALL_DATABASE_URL``. Runtime settings that admins change through the
API live in the database, not here.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url

Environment = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
LogFormat = Literal["json", "console"]
CookieSecure = Literal["auto", "always", "never"]

# Passwords ``framehall migrate`` gives the restricted database roles
# (framehall.db.roles), by setting name.
ROLE_PASSWORDS = (
    "downloader_db_password",
    "worker_db_password",
    "transcoder_db_password",
    "metadata_db_password",
    "subscriptions_db_password",
)
_FILE_BACKED = ("database_url", "redis_url", *ROLE_PASSWORDS, "tmdb_api_key")

# Same rule as ``framehall.jobs.models.QUEUE_PATTERN``.
_QUEUE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
MAX_QUEUE_CONCURRENCY = 64
# Queues of a plain ``framehall worker``. ``sources`` is left out on purpose: download
# jobs run only in the downloader service (its own database role and Valkey user, egress
# through the gateway), so a worker takes them only when ``sources`` is named explicitly.
DEFAULT_WORKER_QUEUES = {"default": 2, "media": 1, "transcode": 1, "metadata": 1, "copies": 1}
# Concurrency of a queue named without ``=n``.
QUEUE_CONCURRENCY = {**DEFAULT_WORKER_QUEUES, "sources": 2}
METADATA_PROVIDERS = ("tmdb", "tvmaze")
_LANGUAGE_TAG = re.compile(r"^[a-z]{2}(?:-[A-Z]{2})?$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_TMDB_KEY = re.compile(
    r"^(?:[0-9a-f]{32}|eyJ[A-Za-z0-9_-]{10,600}\.[A-Za-z0-9_-]{10,600}\.[A-Za-z0-9_-]{10,600})$"
)
# Folders of the data directory that hold FRAMEHALL's own state (docs/ARCHITECTURE.md
# storage layout). Libraries never use them, nor anything above or below them.
DATA_FOLDERS = (
    "config",
    "database",
    "downloads",
    "sources",
    "transcode",
    "metadata",
    "profiles",
    "cache",
    "backups",
    "logs",
)
MAX_MEDIA_ROOTS = 64


def parse_worker_queues(spec: str, defaults: Mapping[str, int] | None = None) -> dict[str, int]:
    """Parse ``"default=2,media=1"``; a name without ``=n`` takes its default (else 1)."""
    defaults = defaults or {}
    queues: dict[str, int] = {}
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        name, separator, count = item.partition("=")
        name = name.strip()
        if not _QUEUE_NAME.fullmatch(name):
            msg = f"invalid queue name {name!r}"
            raise ValueError(msg)
        if separator:
            try:
                concurrency = int(count.strip())
            except ValueError:
                msg = f"concurrency of queue {name!r} is not a number"
                raise ValueError(msg) from None
        else:
            concurrency = defaults.get(name, 1)
        if not 1 <= concurrency <= MAX_QUEUE_CONCURRENCY:
            msg = f"concurrency of queue {name!r} must be between 1 and {MAX_QUEUE_CONCURRENCY}"
            raise ValueError(msg)
        queues[name] = concurrency
    if not queues:
        msg = "name at least one queue"
        raise ValueError(msg)
    return queues


class Settings(BaseSettings):
    """FRAMEHALL Core settings. Unknown ``FRAMEHALL_*`` variables are ignored."""

    # hide_input_in_errors: a refused secret never shows in str(ValidationError) (MA-3).
    model_config = SettingsConfigDict(
        env_prefix="FRAMEHALL_", extra="ignore", frozen=True, hide_input_in_errors=True
    )

    environment: Environment = "development"
    database_url: SecretStr = Field(
        description="SQLAlchemy URL, e.g. postgresql+asyncpg://user:password@host:5432/db"
    )
    database_url_file: Path | None = Field(default=None, repr=False)
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    redis_url_file: Path | None = Field(default=None, repr=False)
    # Passwords of the restricted database roles the job processes connect as
    # (framehall.db.roles); `framehall migrate` sets them. Unset: the role has no login.
    downloader_db_password: SecretStr | None = None
    downloader_db_password_file: Path | None = Field(default=None, repr=False)
    worker_db_password: SecretStr | None = None
    worker_db_password_file: Path | None = Field(default=None, repr=False)
    transcoder_db_password: SecretStr | None = None
    transcoder_db_password_file: Path | None = Field(default=None, repr=False)
    metadata_db_password: SecretStr | None = None
    metadata_db_password_file: Path | None = Field(default=None, repr=False)
    subscriptions_db_password: SecretStr | None = None
    subscriptions_db_password_file: Path | None = Field(default=None, repr=False)
    data_dir: Path = Path("/srv/framehall")
    config_dir: Path = Path("/srv/framehall/config")
    server_name: str = Field(default="FRAMEHALL", min_length=1, max_length=100)
    log_level: LogLevel = "INFO"
    log_format: LogFormat = "json"
    trusted_proxies: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Secure flag of session cookies. Unset: "always" in production (HTTPS by
    # default), "auto" otherwise. "auto" marks cookies Secure when the request
    # arrived over HTTPS (directly or through a trusted proxy); setting "auto"
    # or "never" in production is the explicit opt-in to plain HTTP.
    cookie_secure: CookieSecure | None = None
    # Absolute session lifetime in days, however often a session is refreshed
    # (browser sessions; app sessions on phones, tablets and TVs).
    session_max_age_web_days: int = Field(default=90, ge=1, le=3650)
    session_max_age_app_days: int = Field(default=365, ge=1, le=3650)
    # Background jobs (ADR-0005): queues of ``framehall worker`` with their concurrency.
    worker_queues: Annotated[dict[str, int], NoDecode] = Field(
        default_factory=lambda: dict(DEFAULT_WORKER_QUEUES)
    )
    job_lease_seconds: int = Field(default=60, ge=10, le=3600)
    job_poll_seconds: float = Field(default=5.0, gt=0, le=300)
    job_retention_days: int = Field(default=30, ge=1, le=3650)
    worker_shutdown_grace_seconds: int = Field(default=30, ge=0, le=3600)
    # Written by `framehall worker`, read by `framehall worker --check`; keep it
    # in the container's own /tmp, not on a shared volume. Unset, those two
    # commands use the system's temporary directory; loading the settings never
    # looks for it, so `framehall migrate` runs without a writable /tmp.
    worker_health_file: Path | None = None
    # The built Studio web app (``vite build``), served from ``/`` (framehall.studio).
    # Unset: Core serves only ``/api`` and ``/health``.
    studio_dir: Path | None = None
    # The interactive API documentation at /api/docs. FastAPI's page loads Swagger
    # UI from a public CDN, which would run in the Studio's origin with an
    # administrator's session (WEB-02, F-01). Unset: off in production.
    api_docs: bool | None = None
    # How often an open event socket re-reads its session, role and profile.
    events_revalidate_seconds: float = Field(default=60.0, gt=0, le=3600)
    # Directories that libraries may use, comma-separated. Server configuration
    # only: the API cannot change them, so an administrator account alone
    # cannot point a library at system files. Mount them read-only.
    media_roots: Annotated[list[Path], NoDecode] = Field(
        default_factory=lambda: [Path("/srv/framehall/media")]
    )
    # Metadata providers asked for titles, artwork and people, in this order
    # (comma-separated; empty turns matching off). TMDB is used only with a
    # key (an API key or a read access token); TVmaze (shows) needs none.
    metadata_providers: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(METADATA_PROVIDERS)
    )
    tmdb_api_key: SecretStr | None = None
    tmdb_api_key_file: Path | None = Field(default=None, repr=False)
    # Language of titles and overviews (``de`` or ``de-DE``), and the country
    # whose certifications give age ratings.
    metadata_language: str = "en"
    metadata_country: str = "US"
    # Search may look a title it cannot find up at the first metadata provider
    # (only the typed text is sent) to suggest similar titles of the library.
    search_lookups: bool = True

    @model_validator(mode="before")
    @classmethod
    def _read_secret_files(cls, data: Any) -> Any:
        """Load ``<name>_file`` values into ``<name>``; setting both is an error."""
        if not isinstance(data, dict):
            return data
        for name in _FILE_BACKED:
            file_value = data.get(f"{name}_file")
            if not file_value:
                continue
            if data.get(name):
                msg = f"set either {name} or {name}_file, not both"
                raise ValueError(msg)
            data[name] = Path(file_value).read_text(encoding="utf-8").strip()
        return data

    @field_validator("metadata_providers", mode="before")
    @classmethod
    def _split_providers(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [item.strip().lower() for item in value.split(",") if item.strip()]
        return value

    @field_validator("metadata_providers")
    @classmethod
    def _check_providers(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - set(METADATA_PROVIDERS))
        if unknown:
            msg = f"unknown metadata providers {unknown}; known: {list(METADATA_PROVIDERS)}"
            raise ValueError(msg)
        return list(dict.fromkeys(value))

    @property
    def active_metadata_providers(self) -> list[str]:
        """The configured providers that can answer: TMDB needs its key."""
        return [
            name
            for name in self.metadata_providers
            if name != "tmdb" or self.tmdb_api_key is not None
        ]

    @field_validator("tmdb_api_key")
    @classmethod
    def _check_tmdb_key(cls, value: SecretStr | None) -> SecretStr | None:
        # An empty value or file means no key (the installer creates the
        # secret file empty when the administrator gives none).
        if value is None or not value.get_secret_value().strip():
            return None
        # The message never repeats the value.
        if not _TMDB_KEY.fullmatch(value.get_secret_value().strip()):
            msg = "must be a TMDB API key (32 hex characters) or a read access token"
            raise ValueError(msg)
        return value

    @field_validator("metadata_language")
    @classmethod
    def _check_language(cls, value: str) -> str:
        if not _LANGUAGE_TAG.fullmatch(value):
            msg = "must be a language like de or de-DE"
            raise ValueError(msg)
        return value

    @field_validator("metadata_country", mode="before")
    @classmethod
    def _check_country(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().upper()
            if not _COUNTRY.fullmatch(value):
                msg = "must be a two-letter country code like DE"
                raise ValueError(msg)
        return value

    @field_validator(*ROLE_PASSWORDS)
    @classmethod
    def _check_role_password(cls, value: SecretStr | None) -> SecretStr | None:
        # Sent to PostgreSQL as a SCRAM verifier (framehall.db.roles), which
        # needs printable ASCII; the message never repeats the value.
        if value is None:
            return None
        secret = value.get_secret_value()
        if not 16 <= len(secret) <= 512 or not all(" " < char <= "~" for char in secret):
            msg = "must be 16 to 512 printable ASCII characters without spaces"
            raise ValueError(msg)
        return value

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _split_proxies(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("trusted_proxies")
    @classmethod
    def _check_proxies(cls, value: list[str]) -> list[str]:
        # Same parsing as Uvicorn, which silently ignores entries it cannot read
        # (for example a network with host bits set, 10.0.0.1/8).
        if value == ["*"]:
            return value
        for item in value:
            try:
                ipaddress.ip_network(item)
            except ValueError:
                msg = (
                    f"trusted_proxies: {item!r} is not an IP address or network "
                    "('*' is only allowed on its own)"
                )
                raise ValueError(msg) from None
        return value

    @model_validator(mode="after")
    def _no_wildcard_proxies_in_production(self) -> Settings:
        if self.environment == "production" and any(
            item == "*" or ipaddress.ip_network(item).prefixlen == 0
            for item in self.trusted_proxies
        ):
            msg = (
                "trusted_proxies must name the reverse proxy in production; '*', "
                "0.0.0.0/0 and ::/0 would let any client forge its address"
            )
            raise ValueError(msg)
        return self

    @field_validator("media_roots", mode="before")
    @classmethod
    def _split_media_roots(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("media_roots")
    @classmethod
    def _check_media_roots(cls, value: list[Path]) -> list[Path]:
        if len(value) > MAX_MEDIA_ROOTS:
            msg = f"media_roots: at most {MAX_MEDIA_ROOTS} directories"
            raise ValueError(msg)
        roots: list[Path] = []
        for item in value:
            if not item.is_absolute() or "\x00" in str(item):
                msg = f"media_roots: {str(item)!r} is not an absolute path"
                raise ValueError(msg)
            if item not in roots:
                roots.append(item)
        return roots

    @field_validator("studio_dir")
    @classmethod
    def _check_studio_dir(cls, value: Path | None) -> Path | None:
        if value is not None and (not value.is_absolute() or "\x00" in str(value)):
            msg = f"studio_dir: {str(value)!r} is not an absolute path"
            raise ValueError(msg)
        return value

    @field_validator("worker_queues", mode="before")
    @classmethod
    def _parse_worker_queues(cls, value: Any) -> Any:
        if isinstance(value, str):
            return parse_worker_queues(value, QUEUE_CONCURRENCY)
        if isinstance(value, Mapping):
            return parse_worker_queues(",".join(f"{name}={count}" for name, count in value.items()))
        return value

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        url = make_url(value.get_secret_value())
        if url.get_backend_name() != "postgresql":
            msg = "database_url must be a PostgreSQL URL"
            raise ValueError(msg)
        return value

    def session_max_age(self, platform: str, *, cookies: bool) -> timedelta:
        """Absolute lifetime of a new session.

        Apps holding bearer tokens get the app lifetime; a session in browser
        cookies always gets the web lifetime, whatever platform the client
        claims (the platform is only a hint the client sends).
        """
        if cookies or platform == "web":
            return timedelta(days=self.session_max_age_web_days)
        return timedelta(days=self.session_max_age_app_days)

    @property
    def protected_dirs(self) -> list[Path]:
        """FRAMEHALL's own directories, which no library may contain or lie in."""
        return [self.config_dir, *(self.data_dir / name for name in DATA_FOLDERS)]

    @property
    def effective_api_docs(self) -> bool:
        """Whether Core serves /api/docs: as set, else everywhere but in production."""
        if self.api_docs is not None:
            return self.api_docs
        return self.environment != "production"

    @property
    def effective_cookie_secure(self) -> CookieSecure:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return "always" if self.environment == "production" else "auto"

    @property
    def allows_plain_http_cookies(self) -> bool:
        """True when production was explicitly opted in to cookies over plain HTTP."""
        return self.environment == "production" and self.effective_cookie_secure != "always"

    def database_url_redacted(self) -> str:
        return make_url(self.database_url.get_secret_value()).render_as_string(hide_password=True)

    def redis_url_redacted(self) -> str:
        parts = urlsplit(self.redis_url.get_secret_value())
        if parts.password is None:
            return urlunsplit(parts)
        user = parts.username or ""
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        netloc = f"{user}:***@{host}{port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))

    def redacted(self) -> dict[str, Any]:
        """Settings as JSON-compatible data with credentials masked."""
        data = self.model_dump(
            mode="json",
            exclude={
                "database_url_file",
                "redis_url_file",
                *(f"{name}_file" for name in ROLE_PASSWORDS),
                "tmdb_api_key_file",
            },
        )
        for name in ROLE_PASSWORDS:
            data[name] = "***" if getattr(self, name) else None
        data["tmdb_api_key"] = "***" if self.tmdb_api_key else None
        data["database_url"] = self.database_url_redacted()
        data["redis_url"] = self.redis_url_redacted()
        data["cookie_secure"] = self.effective_cookie_secure
        return data


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Settings from the environment, created once per process."""
    return Settings()
