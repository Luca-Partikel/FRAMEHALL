"""Running system commands for the executor, with their output as log lines.

Commands run without a shell, with a fixed argument list and a time limit.
Output is passed on line by line, so a long ``apt-get`` or ``docker compose``
run shows progress in the installer's log while it happens. Binary data
(database dumps) goes to and from files without passing through Python.
"""

from __future__ import annotations

import os
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol

OnLine = Callable[[str], None]

# Variables that are passed on to commands. Everything else in the
# installer's environment is dropped, so a stray COMPOSE_FILE or
# DOCKER_HOST cannot change what the commands act on.
PASSED_ENVIRONMENT = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TERM",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
)
DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


class CommandFailedError(Exception):
    """A command could not start, failed or ran out of time."""

    def __init__(self, argv: Sequence[str], message: str) -> None:
        super().__init__(f"{' '.join(argv)}: {message}")
        self.argv = tuple(argv)


class Commands(Protocol):
    def run(
        self,
        argv: Sequence[str],
        *,
        on_line: OnLine,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 600.0,
        stdin_path: str | None = None,
    ) -> None:
        """Run ``argv``; raise :class:`CommandFailedError` unless it exits with 0.

        ``stdin_path``: a file to read standard input from (else none)."""

    def output(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 60.0,
    ) -> str:
        """Run ``argv`` and return its standard output; raise on failure."""

    def to_file(
        self,
        argv: Sequence[str],
        path: str,
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 3600.0,
    ) -> None:
        """Run ``argv`` with its standard output in a new file ``path`` (0600)."""


def command_environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    environment = {name: os.environ[name] for name in PASSED_ENVIRONMENT if name in os.environ}
    environment.setdefault("PATH", DEFAULT_PATH)
    environment.setdefault("LANG", "C.UTF-8")
    environment.update(extra or {})
    return environment


class LocalCommands:
    """Runs commands on this system."""

    def run(
        self,
        argv: Sequence[str],
        *,
        on_line: OnLine,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 600.0,
        stdin_path: str | None = None,
    ) -> None:
        stdin = None
        try:
            stdin = (
                open(stdin_path, "rb")  # noqa: SIM115 - closed below
                if stdin_path is not None
                else None
            )
            process = subprocess.Popen(  # noqa: S603 - fixed argument lists, no shell
                list(argv),
                cwd=cwd,
                env=command_environment(env),
                stdin=stdin if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            if stdin is not None:
                stdin.close()
            raise CommandFailedError(argv, f"cannot start: {exc.strerror or exc}") from exc
        timed_out = threading.Event()

        def stop() -> None:
            timed_out.set()
            process.kill()

        timer = threading.Timer(timeout, stop)
        timer.start()
        try:
            for line in process.stdout or ():
                line = line.rstrip()
                if line:
                    on_line(line)
            returncode = process.wait()
        finally:
            timer.cancel()
            if stdin is not None:
                stdin.close()
        if timed_out.is_set():
            raise CommandFailedError(argv, f"stopped after {timeout:.0f} seconds")
        if returncode != 0:
            raise CommandFailedError(argv, f"exit status {returncode}")

    def output(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 60.0,
    ) -> str:
        try:
            result = subprocess.run(  # noqa: S603 - fixed argument lists, no shell
                list(argv),
                cwd=cwd,
                env=command_environment(env),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandFailedError(argv, f"stopped after {timeout:.0f} seconds") from exc
        except OSError as exc:
            raise CommandFailedError(argv, f"cannot start: {exc.strerror or exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.strip().splitlines()[-1:] or [f"exit {result.returncode}"]
            raise CommandFailedError(argv, detail[0])
        return result.stdout

    def to_file(
        self,
        argv: Sequence[str],
        path: str,
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 3600.0,
    ) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            try:
                result = subprocess.run(  # noqa: S603 - fixed argument lists, no shell
                    list(argv),
                    cwd=cwd,
                    env=command_environment(env),
                    stdin=subprocess.DEVNULL,
                    stdout=descriptor,
                    stderr=subprocess.PIPE,
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise CommandFailedError(argv, f"stopped after {timeout:.0f} seconds") from exc
            except OSError as exc:
                raise CommandFailedError(argv, f"cannot start: {exc.strerror or exc}") from exc
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        if result.returncode != 0:
            errors = result.stderr.decode("utf-8", "replace").strip().splitlines()
            raise CommandFailedError(argv, (errors[-1:] or [f"exit {result.returncode}"])[0])
