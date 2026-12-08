"""What the installer remembers between runs: the settings and how far it got.

The state file lets an interrupted installation continue with the same
settings (``framehall-installer install --resume``). Every step is
idempotent, so continuing means running the plan again: finished steps find
nothing left to do. The file holds no secrets.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, fields
from enum import StrEnum
from pathlib import Path
from typing import Any

from framehall_installer.plan.settings import AccessMode, InstallMode, InstallSettings, TlsIssuer

STATE_PATH = "/var/lib/framehall-installer/state.json"
STATE_FORMAT = 1


class InstallStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    FAILED = "failed"
    COMPLETE = "complete"


class StateError(Exception):
    """The state file exists but cannot be used."""


@dataclass(frozen=True, slots=True, kw_only=True)
class InstallState:
    status: InstallStatus
    settings: InstallSettings
    # StepKind values of the steps that finished in the last run.
    completed_steps: tuple[str, ...]
    installer_version: str
    updated_at: str
    message: str = ""


_ENUMS: dict[str, type[StrEnum]] = {
    "mode": InstallMode,
    "access": AccessMode,
    "tls_issuer": TlsIssuer,
}


def settings_to_dict(settings: InstallSettings) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for field in fields(settings):
        value = getattr(settings, field.name)
        if isinstance(value, StrEnum):
            value = value.value
        elif isinstance(value, tuple):
            value = list(value)
        data[field.name] = value
    return data


def settings_from_dict(data: dict[str, Any]) -> InstallSettings:
    known = {field.name: field for field in fields(InstallSettings)}
    values: dict[str, Any] = {}
    for name, value in data.items():
        if name not in known:
            continue  # written by a newer installer; ignore what we do not know
        enum = _ENUMS.get(name)
        if enum is not None:
            value = enum(value)
        elif isinstance(value, list):
            value = tuple(str(item) for item in value)
        values[name] = value
    try:
        return InstallSettings(**values)
    except TypeError as exc:
        raise StateError(f"invalid settings: {exc}") from exc


def state_to_json(state: InstallState) -> str:
    return (
        json.dumps(
            {
                "format": STATE_FORMAT,
                "status": state.status.value,
                "settings": settings_to_dict(state.settings),
                "completed_steps": list(state.completed_steps),
                "installer_version": state.installer_version,
                "updated_at": state.updated_at,
                "message": state.message,
            },
            indent=2,
        )
        + "\n"
    )


def state_from_json(text: str) -> InstallState:
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or data.get("format") != STATE_FORMAT:
            raise StateError("unknown state file format")
        settings = data["settings"]
        if not isinstance(settings, dict):
            raise StateError("settings are not an object")
        return InstallState(
            status=InstallStatus(data["status"]),
            settings=settings_from_dict(settings),
            completed_steps=tuple(str(step) for step in data.get("completed_steps", [])),
            installer_version=str(data.get("installer_version", "")),
            updated_at=str(data.get("updated_at", "")),
            message=str(data.get("message", "")),
        )
    except (json.JSONDecodeError, KeyError, ValueError) as exc:
        raise StateError(f"cannot read the state file: {exc}") from exc


def load_state(path: str = STATE_PATH) -> InstallState | None:
    """The saved state, or None when there is none."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StateError(f"cannot read {path}: {exc.strerror or exc}") from exc
    return state_from_json(text)


def save_state(state: InstallState, path: str = STATE_PATH) -> None:
    """Write the state atomically, readable only by root."""
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=directory, prefix=".state-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(state_to_json(state))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
