"""Helpers for the installer tests: fixture loading and hand-made hosts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from framehall_installer.detect.host import RECORDING_FORMAT, ReplayHost

FIXTURES = Path(__file__).parent / "fixtures"
SYSTEMS = sorted((FIXTURES / "systems").glob("*.json"))
# A root certificate like Caddy's local root and its fingerprint as openssl
# prints it (fixtures/README.md).
ROOT_CA = FIXTURES / "root-ca.crt"
ROOT_CA_FINGERPRINT = (
    "E8:7D:05:0C:D0:78:22:59:1E:FF:ED:41:F4:2B:8B:8C:"
    "FB:AB:C7:C3:38:13:4F:18:47:32:F4:B4:37:BF:6D:C0"
)
ROOT_CA_SHORT_FINGERPRINT = "E87D 050C D078 2259"


def tool_output(name: str) -> str:
    return (FIXTURES / "tools" / name).read_text(encoding="utf-8")


def system_recording(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "systems" / name).read_text(encoding="utf-8"))
    return data


def recorded_command(name: str, argv: tuple[str, ...]) -> dict[str, Any]:
    """The recorded result of one command in a system recording."""
    for entry in system_recording(name)["commands"]:
        if tuple(entry["argv"]) == argv:
            result: dict[str, Any] = entry["result"]
            return result
    raise KeyError(argv)


def make_host(
    *,
    files: dict[str, str | None] | None = None,
    dirs: dict[str, list[str] | None] | None = None,
    links: dict[str, str | None] | None = None,
    exists: dict[str, bool] | None = None,
    commands: dict[tuple[str, ...], tuple[int, str, str] | None] | None = None,
    disk_usage: dict[str, tuple[int, int, int] | None] | None = None,
    euid: int = 0,
) -> ReplayHost:
    """A hand-made host for focused tests."""
    return ReplayHost(
        {
            "format": RECORDING_FORMAT,
            "description": "hand-written test host",
            "effective_uid": euid,
            "files": files or {},
            "dirs": dirs or {},
            "links": links or {},
            "exists": exists or {},
            "commands": [
                {
                    "argv": list(argv),
                    "result": None
                    if result is None
                    else {"returncode": result[0], "stdout": result[1], "stderr": result[2]},
                }
                for argv, result in (commands or {}).items()
            ],
            "disk_usage": {
                path: None
                if usage is None
                else dict(zip(("total", "used", "free"), usage, strict=True))
                for path, usage in (disk_usage or {}).items()
            },
        }
    )
