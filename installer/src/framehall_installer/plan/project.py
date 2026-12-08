"""The Compose project that the installer writes into the data root.

The files come from a deployment bundle: the ``deploy/`` directory of a
source checkout, or the Compose bundle of a signed release (ADR-0011). The
installer copies the compose files and the Caddyfile unchanged and writes the
``.env`` from the settings, so a manual setup (docs/DEPLOYMENT.md) and an
installed system use the same files.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from framehall_installer.plan.plan import MANAGED_ENV_VARIABLES, Plan, access_file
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


_ENV_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
KEPT_ENV_HEADER = "# Kept from the previous .env: settings the installer does not manage."
SEARCH_LOOKUPS_NOTE = (
    "Search: words typed into a search with suggestions may be looked up at TMDB and "
    "TVmaze. To keep searches on this server, set FRAMEHALL_SEARCH_LOOKUPS=false in "
    "{env} and run 'docker compose up -d' in that directory."
)
_OFF = frozenset({"false", "0", "no", "off"})


def kept_env_lines(current: str) -> list[str]:
    """The lines of an existing .env that set a variable the installer does not write.

    They are the administrator's own settings, such as
    ``FRAMEHALL_SEARCH_LOOKUPS=false``, and stay unchanged when the installer
    writes the .env again (update, repair, resume).
    """
    kept = []
    for line in current.splitlines():
        match = _ENV_ASSIGNMENT.match(line)
        if match is not None and match.group(1) not in MANAGED_ENV_VARIABLES:
            kept.append(line)
    return kept


def _current_env(plan: Plan) -> str:
    path = Path(compose_directory(plan.settings.data_root), ".env")
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return ""


def kept_env_names(plan: Plan) -> list[str]:
    """The variables the installation's .env sets that the installer keeps as they are."""
    names = []
    for line in kept_env_lines(_current_env(plan)):
        match = _ENV_ASSIGNMENT.match(line)
        if match is not None and match.group(1) not in names:
            names.append(match.group(1))
    return names


def env_content(plan: Plan) -> str:
    """The .env for ``plan``: the settings, then the installation's own lines."""
    kept = kept_env_lines(_current_env(plan))
    if not kept:
        return plan.env_file
    lines = (plan.env_file.rstrip("\n"), "", KEPT_ENV_HEADER, *kept)
    return "\n".join(lines) + "\n"


def env_variables(text: str) -> dict[str, str]:
    """Variables of a .env as Compose reads them (the last assignment counts)."""
    variables = {}
    for line in text.splitlines():
        match = _ENV_ASSIGNMENT.match(line)
        if match is None:
            continue
        value = match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        variables[match.group(1)] = value
    return variables


def search_lookups_note(env: str, data_root: str) -> str | None:
    """What a search may send to the providers, unless the .env turns it off."""
    variables = env_variables(env)
    if variables.get("FRAMEHALL_SEARCH_LOOKUPS", "").strip().lower() in _OFF:
        return None
    if variables.get("FRAMEHALL_METADATA_PROVIDERS") == "":
        return None
    return SEARCH_LOOKUPS_NOTE.format(env=f"{compose_directory(data_root)}/.env")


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
        name: env_content(plan).encode() if source is None else (bundle / source).read_bytes()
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
