"""Run Core processes through the ``framehall`` command line."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import httpx

from framehall_e2e.config import ConfigError

STOP_TIMEOUT_SECONDS = 15.0
COMMAND_TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    output: str


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def core_environment(overrides: Mapping[str, str]) -> dict[str, str]:
    """The current environment without inherited ``FRAMEHALL_*`` values, plus overrides."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("FRAMEHALL_")}
    env.update(overrides)
    return env


def check_core_bin(core_bin: Path) -> None:
    if not core_bin.is_file() or not os.access(core_bin, os.X_OK):
        msg = (
            f"Core executable not found at {core_bin}. Run `uv sync --locked` in core/ "
            "or set FRAMEHALL_E2E_CORE_BIN."
        )
        raise ConfigError(msg)


def run_command(core_bin: Path, args: list[str], env: Mapping[str, str]) -> CommandResult:
    """Run a one-shot ``framehall`` command and capture its combined output."""
    completed = subprocess.run(  # noqa: S603 - fixed executable, arguments from the harness
        [str(core_bin), *args],
        env=dict(env),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )
    return CommandResult(returncode=completed.returncode, output=completed.stdout)


class ServerProcess:
    """``framehall serve`` on a free local port, with its output in a log file.

    Output goes to a file rather than a pipe so a chatty server can never block
    on a full pipe buffer.
    """

    def __init__(self, core_bin: Path, env: Mapping[str, str], log_path: Path) -> None:
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.log_path = log_path
        self._log: IO[str] = log_path.open("w", encoding="utf-8")
        try:
            self._process = subprocess.Popen(  # noqa: S603 - fixed executable and arguments
                [str(core_bin), "serve", "--host", "127.0.0.1", "--port", str(self.port)],
                env=dict(env),
                stdout=self._log,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError:
            self._log.close()
            raise
        self.returncode: int | None = None

    @property
    def pid(self) -> int:
        return self._process.pid

    def output(self) -> str:
        if not self._log.closed:
            self._log.flush()
        return self.log_path.read_text(encoding="utf-8")

    def wait_until_live(self, timeout: float) -> None:
        """Poll ``/health/live`` until it answers 200 or ``timeout`` seconds pass."""
        deadline = time.monotonic() + timeout
        last_error = "no attempt"
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                code = self._process.returncode
                msg = f"server exited with {code} during startup:\n{self.output()}"
                raise RuntimeError(msg)
            try:
                response = httpx.get(f"{self.base_url}/health/live", timeout=1.0)
            except httpx.TransportError as exc:
                last_error = type(exc).__name__
            else:
                if response.status_code == 200:
                    return
                last_error = f"HTTP {response.status_code}"
            time.sleep(0.1)
        msg = f"server not live after {timeout} s ({last_error}):\n{self.output()}"
        raise TimeoutError(msg)

    def stop(self, timeout: float = STOP_TIMEOUT_SECONDS) -> int:
        """Send SIGTERM, as ``docker stop`` does, and wait for the exit code.

        Kills the process if it does not stop in time and raises, so a hanging
        shutdown is reported instead of hidden.
        """
        if self._process.poll() is None:
            self._process.send_signal(signal.SIGTERM)
            try:
                self._process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
                self._log.close()
                msg = f"server did not stop within {timeout} s after SIGTERM"
                raise TimeoutError(msg) from None
        self.returncode = self._process.returncode
        self._log.close()
        return self.returncode
