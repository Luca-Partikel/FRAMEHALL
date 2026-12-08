"""Read-only access to the machine being inspected.

Every detector reads the system only through a :class:`Host`. Three
implementations exist:

- :class:`LocalHost` reads files and runs fixed commands on this machine;
- :class:`RecordingHost` wraps another host and records every answer, so a
  real system can be captured as a test fixture or a support report;
- :class:`ReplayHost` answers from such a recording, which makes detection
  testable without the system it came from.

Detection never changes the system: hosts only read files, list directories
and run informational commands without a shell.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

COMMAND_TIMEOUT_SECONDS = 15.0
TIMEOUT_RETURNCODE = 124
RECORDING_FORMAT = 1

# Stable, parseable output regardless of the user's locale.
_COMMAND_ENV_OVERRIDES = {"LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}


@dataclass(frozen=True, slots=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


@dataclass(frozen=True, slots=True)
class DiskUsage:
    total_bytes: int
    used_bytes: int
    free_bytes: int


class Host(Protocol):
    """What detectors may ask about a machine."""

    def read_text(self, path: str) -> str | None:
        """Content of a text file, or ``None`` when it is missing or unreadable."""

    def list_dir(self, path: str) -> list[str] | None:
        """Sorted entry names of a directory, or ``None`` when it is not readable."""

    def read_link(self, path: str) -> str | None:
        """Target of a symbolic link, or ``None``."""

    def exists(self, path: str) -> bool:
        """Whether the path exists."""

    def run(self, argv: Sequence[str]) -> CommandResult | None:
        """Run a command without a shell; ``None`` when the executable is not installed."""

    def disk_usage(self, path: str) -> DiskUsage | None:
        """Usage of the filesystem holding ``path``, or ``None`` when it does not exist."""

    def effective_uid(self) -> int:
        """Effective user id of the detecting process."""


class LocalHost:
    """The machine this process runs on."""

    def __init__(self, timeout: float = COMMAND_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout
        self._env = {**os.environ, **_COMMAND_ENV_OVERRIDES}

    def read_text(self, path: str) -> str | None:
        try:
            return Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def list_dir(self, path: str) -> list[str] | None:
        try:
            return sorted(os.listdir(path))
        except OSError:
            return None

    def read_link(self, path: str) -> str | None:
        try:
            return os.readlink(path)
        except OSError:
            return None

    def exists(self, path: str) -> bool:
        return os.path.lexists(path)

    def run(self, argv: Sequence[str]) -> CommandResult | None:
        executable = shutil.which(argv[0])
        if executable is None:
            return None
        try:
            completed = subprocess.run(
                [executable, *argv[1:]],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self._timeout,
                env=self._env,
                stdin=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return CommandResult(
                TIMEOUT_RETURNCODE, "", f"timed out after {self._timeout:g} seconds"
            )
        except OSError as exc:
            return CommandResult(126, "", f"could not run {argv[0]}: {exc.strerror}")
        return CommandResult(completed.returncode, completed.stdout, completed.stderr)

    def disk_usage(self, path: str) -> DiskUsage | None:
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            return None
        return DiskUsage(usage.total, usage.used, usage.free)

    def effective_uid(self) -> int:
        return os.geteuid()


def _command_key(argv: Sequence[str]) -> str:
    return json.dumps(list(argv))


class RecordingHost:
    """Forwards to another host and records every answer."""

    def __init__(self, inner: Host) -> None:
        self._inner = inner
        self._files: dict[str, str | None] = {}
        self._dirs: dict[str, list[str] | None] = {}
        self._links: dict[str, str | None] = {}
        self._exists: dict[str, bool] = {}
        self._commands: dict[str, dict[str, Any] | None] = {}
        self._disk_usage: dict[str, dict[str, int] | None] = {}
        self._euid: int | None = None

    def read_text(self, path: str) -> str | None:
        self._files[path] = value = self._inner.read_text(path)
        return value

    def list_dir(self, path: str) -> list[str] | None:
        self._dirs[path] = value = self._inner.list_dir(path)
        return value

    def read_link(self, path: str) -> str | None:
        self._links[path] = value = self._inner.read_link(path)
        return value

    def exists(self, path: str) -> bool:
        self._exists[path] = value = self._inner.exists(path)
        return value

    def run(self, argv: Sequence[str]) -> CommandResult | None:
        result = self._inner.run(argv)
        self._commands[_command_key(argv)] = (
            None
            if result is None
            else {"returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
        )
        return result

    def disk_usage(self, path: str) -> DiskUsage | None:
        usage = self._inner.disk_usage(path)
        self._disk_usage[path] = (
            None
            if usage is None
            else {"total": usage.total_bytes, "used": usage.used_bytes, "free": usage.free_bytes}
        )
        return usage

    def effective_uid(self) -> int:
        self._euid = value = self._inner.effective_uid()
        return value

    def recording(self, description: str) -> dict[str, Any]:
        """Everything recorded so far, as JSON-compatible data."""
        return {
            "format": RECORDING_FORMAT,
            "description": description,
            "effective_uid": self._euid,
            "files": dict(sorted(self._files.items())),
            "dirs": dict(sorted(self._dirs.items())),
            "links": dict(sorted(self._links.items())),
            "exists": dict(sorted(self._exists.items())),
            "commands": [
                {"argv": json.loads(key), "result": value}
                for key, value in sorted(self._commands.items())
            ],
            "disk_usage": dict(sorted(self._disk_usage.items())),
        }

    def save(self, path: Path, description: str) -> None:
        text = json.dumps(self.recording(description), indent=2, ensure_ascii=False)
        path.write_text(text + "\n", encoding="utf-8")


class RecordingFormatError(ValueError):
    """The recording is not in a format this version understands."""


class ReplayHost:
    """Answers from a recording made by :class:`RecordingHost`.

    Questions the recording cannot answer are treated as missing (no file, no
    command) and listed in :attr:`misses`, so tests can require a complete
    recording.
    """

    def __init__(self, recording: dict[str, Any]) -> None:
        if recording.get("format") != RECORDING_FORMAT:
            msg = f"unsupported recording format {recording.get('format')!r}"
            raise RecordingFormatError(msg)
        self.description: str = recording.get("description", "")
        self._files: dict[str, str | None] = recording.get("files", {})
        self._dirs: dict[str, list[str] | None] = recording.get("dirs", {})
        self._links: dict[str, str | None] = recording.get("links", {})
        self._exists: dict[str, bool] = recording.get("exists", {})
        self._commands: dict[str, dict[str, Any] | None] = {
            _command_key(entry["argv"]): entry["result"] for entry in recording.get("commands", [])
        }
        self._disk_usage: dict[str, dict[str, int] | None] = recording.get("disk_usage", {})
        self._euid: int = recording.get("effective_uid") or 0
        self.misses: list[str] = []

    @classmethod
    def load(cls, path: Path) -> ReplayHost:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            msg = "a recording is a JSON object"
            raise RecordingFormatError(msg)
        return cls(data)

    def _miss(self, kind: str, key: str) -> None:
        self.misses.append(f"{kind}: {key}")

    def read_text(self, path: str) -> str | None:
        if path not in self._files:
            self._miss("file", path)
            return None
        return self._files[path]

    def list_dir(self, path: str) -> list[str] | None:
        if path not in self._dirs:
            self._miss("dir", path)
            return None
        entries = self._dirs[path]
        return None if entries is None else list(entries)

    def read_link(self, path: str) -> str | None:
        if path not in self._links:
            self._miss("link", path)
            return None
        return self._links[path]

    def exists(self, path: str) -> bool:
        if path not in self._exists:
            self._miss("exists", path)
            return False
        return self._exists[path]

    def run(self, argv: Sequence[str]) -> CommandResult | None:
        key = _command_key(argv)
        if key not in self._commands:
            self._miss("command", key)
            return None
        result = self._commands[key]
        if result is None:
            return None
        return CommandResult(result["returncode"], result["stdout"], result["stderr"])

    def disk_usage(self, path: str) -> DiskUsage | None:
        if path not in self._disk_usage:
            self._miss("disk_usage", path)
            return None
        usage = self._disk_usage[path]
        if usage is None:
            return None
        return DiskUsage(usage["total"], usage["used"], usage["free"])

    def effective_uid(self) -> int:
        return self._euid
