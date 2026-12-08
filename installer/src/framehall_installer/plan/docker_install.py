"""Installing Docker Engine and the Compose plugin from Docker's APT repository.

Follows Docker's instructions for Debian and Ubuntu
(https://docs.docker.com/engine/install/debian/), with one difference: the
repository signing key ships with the installer (``assets/docker-apt-key.asc``,
fingerprint below) instead of being downloaded during installation, so the
installer's own signature covers it.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources

from framehall_installer.plan.commands import Commands, OnLine
from framehall_installer.plan.project import PUBLIC_FILE, write_file

# Docker's published fingerprint for the key that signs its APT repositories.
DOCKER_KEY_FINGERPRINT = "9DC858229FC7DD38854AE2D88D81803C0EBFCD88"
KEYRING_PATH = "/etc/apt/keyrings/docker.asc"
SOURCES_PATH = "/etc/apt/sources.list.d/docker.sources"
PACKAGES = (
    "docker-ce",
    "docker-ce-cli",
    "containerd.io",
    "docker-buildx-plugin",
    "docker-compose-plugin",
)
SUPPORTED_DISTRIBUTIONS = ("debian", "ubuntu")
APT_ENVIRONMENT = {"DEBIAN_FRONTEND": "noninteractive"}


class DockerInstallError(Exception):
    """Docker cannot be installed this way on this system."""


def docker_key() -> bytes:
    key = resources.files("framehall_installer.plan") / "assets" / "docker-apt-key.asc"
    return key.read_bytes()


@dataclass(frozen=True, slots=True, kw_only=True)
class DockerRepository:
    distribution: str
    codename: str
    architecture: str

    @property
    def url(self) -> str:
        return f"https://download.docker.com/linux/{self.distribution}"

    def sources(self) -> str:
        """The deb822 source entry."""
        return (
            "# Docker's APT repository, added by the FRAMEHALL installer.\n"
            "Types: deb\n"
            f"URIs: {self.url}\n"
            f"Suites: {self.codename}\n"
            "Components: stable\n"
            f"Architectures: {self.architecture}\n"
            f"Signed-By: {KEYRING_PATH}\n"
        )


def repository_for(
    os_id: str | None, codename: str | None, architecture: str | None
) -> DockerRepository:
    if os_id not in SUPPORTED_DISTRIBUTIONS:
        raise DockerInstallError(
            f"automatic Docker installation supports Debian and Ubuntu, not {os_id or 'unknown'}"
        )
    if not codename:
        raise DockerInstallError("the release codename is unknown (VERSION_CODENAME)")
    if not architecture:
        raise DockerInstallError("the system architecture is unknown")
    return DockerRepository(distribution=os_id, codename=codename, architecture=architecture)


def install_docker(
    repository: DockerRepository,
    commands: Commands,
    log: OnLine,
    *,
    systemd: bool,
    root: str = "/",
) -> None:
    """Add Docker's repository, install the packages and start the service.

    Safe to run again: the key and source files are rewritten with the same
    content and ``apt-get install`` keeps installed packages. ``root`` is for
    tests; the commands always act on this system.
    """
    base = root.rstrip("/")

    def apt_get(*arguments: str) -> None:
        commands.run(["apt-get", *arguments], env=APT_ENVIRONMENT, on_line=log, timeout=1800)

    apt_get("update")
    apt_get("install", "--yes", "--no-install-recommends", "ca-certificates")
    for path, content in (
        (KEYRING_PATH, docker_key()),
        (SOURCES_PATH, repository.sources().encode()),
    ):
        # Public: apt reads both as its _apt user.
        written = write_file(base + path, content, PUBLIC_FILE)
        log(f"{written.change.value:<9} {path}")
    apt_get("update")
    apt_get("install", "--yes", *PACKAGES)
    if systemd:
        commands.run(["systemctl", "enable", "--now", "docker.service"], on_line=log, timeout=120)
    else:
        log("No systemd on this system: start the Docker daemon (dockerd) yourself.")
    for argv in (("docker", "--version"), ("docker", "compose", "version")):
        log(commands.output(argv).strip())
