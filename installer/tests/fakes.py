"""Test doubles shared by the executor and maintenance tests."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from framehall_installer.plan.commands import CommandFailedError, OnLine


@dataclass
class FakeCommands:
    """Records commands; ``fail`` maps an argv prefix to an error message."""

    calls: list[tuple[tuple[str, ...], str | None, dict[str, str]]] = field(default_factory=list)
    fail: dict[tuple[str, ...], str] = field(default_factory=dict)
    outputs: dict[tuple[str, ...], str] = field(default_factory=dict)
    missing_images: set[str] = field(default_factory=set)
    # argv prefix -> bytes that to_file writes (default b"data")
    files: dict[tuple[str, ...], bytes] = field(default_factory=dict)
    # (argv, what run() read from stdin_path), in order
    stdin: list[tuple[tuple[str, ...], bytes]] = field(default_factory=list)

    def _check(self, argv: Sequence[str]) -> None:
        for prefix, message in self.fail.items():
            if tuple(argv[: len(prefix)]) == prefix:
                raise CommandFailedError(argv, message)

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
        self.calls.append((tuple(argv), cwd, dict(env or {})))
        if stdin_path is not None:
            self.stdin.append((tuple(argv), Path(stdin_path).read_bytes()))
        on_line(f"ran {argv[0]}")
        self._check(argv)

    def output(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 60.0,
    ) -> str:
        self.calls.append((tuple(argv), cwd, dict(env or {})))
        if argv[:3] == ["docker", "image", "inspect"] and argv[-1] in self.missing_images:
            raise CommandFailedError(argv, "No such image")
        self._check(argv)
        for prefix, text in self.outputs.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return text
        return "ok\n"

    def to_file(
        self,
        argv: Sequence[str],
        path: str,
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 3600.0,
    ) -> None:
        self.calls.append((tuple(argv), cwd, dict(env or {})))
        self._check(argv)
        content = b"data"
        for prefix, data in self.files.items():
            if tuple(argv[: len(prefix)]) == prefix:
                content = data
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)

    def argvs(self) -> list[tuple[str, ...]]:
        return [argv for argv, _, _ in self.calls]
