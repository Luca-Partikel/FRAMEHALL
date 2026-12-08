"""The Compose project that the installer writes into the data root.

The files come from a deployment bundle: the ``deploy/`` directory of a
source checkout, or the Compose bundle of a signed release (ADR-0011). The
installer copies the compose files and the Caddyfile unchanged and writes the
``.env`` from the settings, so a manual setup (docs/DEPLOYMENT.md) and an
installed system use the same files.
"""

from __future__ import annotations

import os
import stat
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from framehall_installer.plan.plan import Plan, access_file
from framehall_installer.plan.settings import AccessMode

# Files every bundle must have, relative to the bundle directory.
BUNDLE_FILES = (
    "compose.yaml",
    "compose.caddy.yaml",
    "compose.direct.yaml",
    "caddy/Caddyfile",
    "scripts/init-data-root.sh",
)
INIT_DATA_ROOT = "scripts/init-data-root.sh"
# File modes, built from stat's names. Only root's docker compose reads the
# Compose files and the .env, so they are root's alone.
PRIVATE_FILE = stat.S_IRUSR | stat.S_IWUSR
# Public content that a user other than root must read: the Caddy container
# (user 10002) reads the Caddyfile through a read-only bind mount, and apt
# reads Docker's keyring and sources file as _apt. None holds a secret.
PUBLIC_FILE = PRIVATE_FILE | stat.S_IRGRP | stat.S_IROTH
# Project files that are public (names in the compose directory).
PUBLIC_PROJECT_FILES = frozenset({"caddy/Caddyfile"})


class BundleError(Exception):
    """The deployment bundle is missing or incomplete."""


def check_bundle(directory: str) -> Path:
    path = Path(directory)
    missing = [name for name in BUNDLE_FILES if not (path / name).is_file()]
    if missing:
        raise BundleError(
            f"{directory} is not a FRAMEHALL deployment bundle (missing: {', '.join(missing)})"
        )
    return path


def compose_directory(data_root: str) -> str:
    return f"{data_root.rstrip('/')}/config/compose"


def project_files(plan: Plan) -> dict[str, str | None]:
    """Target name in the compose directory to bundle file (None: generated)."""
    files: dict[str, str | None] = {
        "compose.yaml": "compose.yaml",
        access_file(plan.settings): access_file(plan.settings),
    }
    if plan.settings.access is AccessMode.HTTPS:
        files["caddy/Caddyfile"] = "caddy/Caddyfile"
    files[".env"] = None
    return files


class Change(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class WrittenFile:
    path: str
    change: Change
    # Where the previous content was kept, for UPDATED.
    previous: str | None = None


def write_file(path: str, content: bytes, mode: int) -> WrittenFile:
    """Write ``content`` atomically with ``mode`` (PRIVATE_FILE or PUBLIC_FILE).

    A different existing file is kept as ``<path>.previous``.
    """
    target = Path(path)
    try:
        current: bytes | None = target.read_bytes()
    except FileNotFoundError:
        current = None
    if current == content:
        os.chmod(target, mode)
        return WrittenFile(path, Change.UNCHANGED)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        previous = None
        if current is not None:
            previous = f"{path}.previous"
            os.replace(target, previous)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return WrittenFile(path, Change.UPDATED if current is not None else Change.CREATED, previous)


def project_content(plan: Plan, bundle: Path) -> dict[str, bytes]:
    """The files of the Compose project for ``plan``, by name."""
    return {
        name: plan.env_file.encode() if source is None else (bundle / source).read_bytes()
        for name, source in project_files(plan).items()
    }


def write_project(plan: Plan, bundle: Path, directory: str | None = None) -> list[WrittenFile]:
    """Copy the bundle files the settings need and write the .env.

    ``directory``: where to (default: the data root's ``config/compose``).
    """
    target = directory or compose_directory(plan.settings.data_root)
    return [
        write_file(
            f"{target}/{name}",
            content,
            PUBLIC_FILE if name in PUBLIC_PROJECT_FILES else PRIVATE_FILE,
        )
        for name, content in project_content(plan, bundle).items()
    ]
