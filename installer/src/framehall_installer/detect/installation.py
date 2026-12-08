"""Traces of an existing FRAMEHALL installation."""

from __future__ import annotations

import json
from dataclasses import dataclass

from framehall_installer.detect.host import Host

DEFAULT_DATA_ROOT = "/srv/framehall"
COMPOSE_PROJECT = "framehall"
STANDARD_DIRECTORIES = (
    "config",
    "database",
    "media",
    "downloads",
    "transcode",
    "metadata",
    "profiles",
    "cache",
    "sources",
    "backups",
    "logs",
)
# The directories FRAMEHALL fills itself; uninstall --remove-data deletes
# them, so a media directory must never be inside one.
MANAGED_DIRECTORIES = (
    "config", "database", "metadata", "profiles", "cache", "transcode", "sources", "logs",
)  # fmt: skip
# Root-only folder through which init-data-root.sh moves profile pictures from
# metadata/avatars to profiles/avatars (Security AV-3); only an interrupted
# move leaves it.
PROFILES_MOVE = ".profiles-moving"
DOCKER_PS_ARGV = (
    "docker",
    "ps",
    "--all",
    "--filter",
    f"label=com.docker.compose.project={COMPOSE_PROJECT}",
    "--format",
    "{{json .}}",
)
DOCKER_VOLUMES_ARGV = (
    "docker",
    "volume",
    "ls",
    "--filter",
    f"label=com.docker.compose.project={COMPOSE_PROJECT}",
    "--format",
    "{{.Name}}",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ContainerSummary:
    name: str
    image: str
    state: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ExistingInstallation:
    data_root: str
    data_root_exists: bool
    directories: tuple[str, ...]
    containers: tuple[ContainerSummary, ...]
    volumes: tuple[str, ...]

    @property
    def found(self) -> bool:
        return bool(self.directories or self.containers or self.volumes)


def parse_docker_ps(text: str) -> tuple[ContainerSummary, ...]:
    """One JSON object per line from ``docker ps --format '{{json .}}'``."""
    containers = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            containers.append(
                ContainerSummary(
                    name=str(data.get("Names", "")),
                    image=str(data.get("Image", "")),
                    state=str(data.get("State", "")),
                )
            )
    return tuple(containers)


def detect_existing_installation(
    host: Host, data_root: str = DEFAULT_DATA_ROOT, *, docker_running: bool
) -> ExistingInstallation:
    entries = host.list_dir(data_root)
    containers: tuple[ContainerSummary, ...] = ()
    volumes: tuple[str, ...] = ()
    if docker_running:
        ps = host.run(DOCKER_PS_ARGV)
        if ps is not None and ps.ok:
            containers = parse_docker_ps(ps.stdout)
        volume_result = host.run(DOCKER_VOLUMES_ARGV)
        if volume_result is not None and volume_result.ok:
            volumes = tuple(line.strip() for line in volume_result.stdout.splitlines() if line)
    return ExistingInstallation(
        data_root=data_root,
        data_root_exists=entries is not None,
        directories=tuple(name for name in STANDARD_DIRECTORIES if name in (entries or [])),
        containers=containers,
        volumes=volumes,
    )
