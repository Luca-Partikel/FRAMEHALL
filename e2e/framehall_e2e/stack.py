"""The stack under test: either started by the harness or already running."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from framehall_e2e.config import HarnessConfig
from framehall_e2e.postgres import throwaway_database
from framehall_e2e.server import (
    CommandResult,
    ServerProcess,
    check_core_bin,
    core_environment,
    run_command,
)


@dataclass
class Stack:
    """What the tests may use.

    In external mode only ``base_url`` is known; everything about processes
    and configuration is ``None``.
    """

    base_url: str
    server_name: str | None = None
    server: ServerProcess | None = None
    migrate: CommandResult | None = None
    # Core's configuration directory; the setup token file lives there.
    config_dir: Path | None = None
    # Setup token of an external stack (FRAMEHALL_E2E_SETUP_TOKEN).
    setup_token: str | None = None
    # Values that must never appear in any output of Core. Flows add the
    # passwords and tokens they use.
    secrets: list[str] = field(default_factory=list)
    # Starts another ``framehall serve`` against the same database and Redis.
    start_server: Callable[[str], ServerProcess] | None = None


def external_stack(config: HarnessConfig) -> Stack:
    assert config.base_url is not None  # noqa: S101 - guarded by the caller
    return Stack(base_url=config.base_url, setup_token=config.setup_token)


@contextmanager
def managed_stack(config: HarnessConfig, workdir: Path) -> Iterator[Stack]:
    """Throwaway database, ``framehall migrate``, then ``framehall serve``.

    Mirrors what a deployment does on first start. Everything is removed
    afterwards; the server is stopped with SIGTERM.
    """
    check_core_bin(config.core_bin)
    server_name = f"E2E {secrets.token_hex(4)}"
    with throwaway_database(config.admin_database_url) as database:
        env = core_environment(
            {
                "FRAMEHALL_ENVIRONMENT": "production",
                "FRAMEHALL_DATABASE_URL": database.core_url,
                "FRAMEHALL_REDIS_URL": config.redis_url,
                "FRAMEHALL_SERVER_NAME": server_name,
                "FRAMEHALL_DATA_DIR": str(workdir / "data"),
                "FRAMEHALL_CONFIG_DIR": str(workdir / "config"),
                "FRAMEHALL_LOG_FORMAT": "json",
                "FRAMEHALL_LOG_LEVEL": "INFO",
                # The harness is the reverse proxy: each test sends its own
                # X-Forwarded-For address, so rate limits per client address
                # never leak from one test into another.
                "FRAMEHALL_TRUSTED_PROXIES": "127.0.0.1",
            }
        )
        migrate = run_command(config.core_bin, ["migrate"], env)
        if migrate.returncode != 0:
            msg = f"framehall migrate failed with {migrate.returncode}:\n{migrate.output}"
            raise RuntimeError(msg)

        servers: list[ServerProcess] = []

        def start_server(label: str) -> ServerProcess:
            server = ServerProcess(config.core_bin, env, workdir / f"{label}.log")
            servers.append(server)
            server.wait_until_live(config.startup_timeout)
            return server

        try:
            main = start_server("server")
            yield Stack(
                base_url=main.base_url,
                server_name=server_name,
                server=main,
                migrate=migrate,
                config_dir=workdir / "config",
                secrets=[database.password],
                start_server=start_server,
            )
        finally:
            for server in servers:
                if server.returncode is None:
                    server.stop()
