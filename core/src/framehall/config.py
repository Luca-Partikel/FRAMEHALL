"""Process settings, read from ``FRAMEHALL_*`` environment variables.

Secrets (database and Redis URLs) can also be supplied through files, for
example Docker secrets: set ``FRAMEHALL_DATABASE_URL_FILE`` instead of
``FRAMEHALL_DATABASE_URL``. Runtime settings that admins change through the
API live in the database, not here.
"""

from __future__ import annotations

import ipaddress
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

_FILE_BACKED = ("database_url", "redis_url")


class Settings(BaseSettings):
    """FRAMEHALL Core settings. Unknown ``FRAMEHALL_*`` variables are ignored."""

    model_config = SettingsConfigDict(env_prefix="FRAMEHALL_", extra="ignore", frozen=True)

    environment: Environment = "development"
    database_url: SecretStr = Field(
        description="SQLAlchemy URL, e.g. postgresql+asyncpg://user:password@host:5432/db"
    )
    database_url_file: Path | None = Field(default=None, repr=False)
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    redis_url_file: Path | None = Field(default=None, repr=False)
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
        data = self.model_dump(mode="json", exclude={"database_url_file", "redis_url_file"})
        data["database_url"] = self.database_url_redacted()
        data["redis_url"] = self.redis_url_redacted()
        data["cookie_secure"] = self.effective_cookie_secure
        return data


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Settings from the environment, created once per process."""
    return Settings()
