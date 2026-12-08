"""Harness configuration from ``FRAMEHALL_E2E_*`` environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DATABASE_URL = "postgresql://framehall:framehall@127.0.0.1:5432/framehall"
# Core's own tests use Redis database 15; the end-to-end suite uses 14.
DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/14"
DEFAULT_CORE_BIN = REPOSITORY_ROOT / "core" / ".venv" / "bin" / "framehall"
DEFAULT_STARTUP_TIMEOUT = 30.0


class ConfigError(Exception):
    """The harness configuration is unusable; the message says how to fix it."""


@dataclass(frozen=True)
class HarnessConfig:
    """Where the stack under test comes from.

    ``base_url`` set: an already running stack is tested (external mode), and
    tests that need to control the server process are skipped. Otherwise the
    harness creates a throwaway database and starts Core itself (managed mode).
    """

    base_url: str | None
    admin_database_url: str
    redis_url: str
    core_bin: Path
    startup_timeout: float
    setup_token: str | None = None

    @property
    def managed(self) -> bool:
        return self.base_url is None


def load_config(environ: Mapping[str, str] | None = None) -> HarnessConfig:
    env = os.environ if environ is None else environ
    base_url = env.get("FRAMEHALL_E2E_BASE_URL", "").strip().rstrip("/") or None
    if base_url is not None and not base_url.startswith(("http://", "https://")):
        msg = f"FRAMEHALL_E2E_BASE_URL must be an http(s) URL, got {base_url!r}"
        raise ConfigError(msg)

    raw_timeout = env.get("FRAMEHALL_E2E_STARTUP_TIMEOUT", str(DEFAULT_STARTUP_TIMEOUT))
    try:
        startup_timeout = float(raw_timeout)
    except ValueError as exc:
        msg = f"FRAMEHALL_E2E_STARTUP_TIMEOUT must be a number of seconds, got {raw_timeout!r}"
        raise ConfigError(msg) from exc
    if startup_timeout <= 0:
        msg = "FRAMEHALL_E2E_STARTUP_TIMEOUT must be positive"
        raise ConfigError(msg)

    return HarnessConfig(
        base_url=base_url,
        admin_database_url=env.get("FRAMEHALL_E2E_DATABASE_URL", DEFAULT_DATABASE_URL),
        redis_url=env.get("FRAMEHALL_E2E_REDIS_URL", DEFAULT_REDIS_URL),
        core_bin=Path(env.get("FRAMEHALL_E2E_CORE_BIN", str(DEFAULT_CORE_BIN))),
        startup_timeout=startup_timeout,
        setup_token=env.get("FRAMEHALL_E2E_SETUP_TOKEN", "").strip() or None,
    )
