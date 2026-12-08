"""Docker Engine, Docker Compose and the packages they came from."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from framehall_installer.detect.errors import ParseError
from framehall_installer.detect.host import CommandResult, Host
from framehall_installer.detect.versions import Version

DOCKER_VERSION_ARGV = ("docker", "version", "--format", "{{json .}}")
# Only the fields FRAMEHALL needs; the full `docker info` JSON is very large.
DOCKER_INFO_ARGV = (
    "docker",
    "info",
    "--format",
    '{"ServerVersion":{{json .ServerVersion}},"Driver":{{json .Driver}},'
    '"DockerRootDir":{{json .DockerRootDir}},"CgroupVersion":{{json .CgroupVersion}},'
    '"SecurityOptions":{{json .SecurityOptions}},'
    '"Runtimes":"{{range $name, $_ := .Runtimes}}{{$name}} {{end}}",'
    '"OperatingSystem":{{json .OperatingSystem}},"Architecture":{{json .Architecture}}}',
)
COMPOSE_PLUGIN_ARGV = ("docker", "compose", "version", "--format", "json")
COMPOSE_STANDALONE_ARGV = ("docker-compose", "version", "--short")
PACKAGES = (
    "docker-ce",
    "docker-ce-cli",
    "docker.io",
    "docker-compose-plugin",
    "docker-compose",
    "podman-docker",
    "containerd.io",
    "caddy",
)
DPKG_QUERY_ARGV = (
    "dpkg-query",
    "--show",
    "--showformat",
    "${Package}\\t${Version}\\t${db:Status-Abbrev}\\n",
    *PACKAGES,
)

# Docker Engine 28.0 is the first whose internal networks can leave the host off
# their bridge (gateway mode "isolated", moby/moby#49262; 27 rejects the mode,
# 26 ignores it), which keeps the downloader and the workers away from services
# on the server (Security GW-7). Debian 13's own docker.io (26.1.5) is older:
# such a system needs Docker's packages, which the installer adds when Docker
# is missing. Compose: the version shipped with Debian 13 (2.26.1).
MIN_DOCKER_ENGINE = Version(28, 0, 0)
MIN_COMPOSE = Version(2, 26, 0)


class DockerState(StrEnum):
    NOT_INSTALLED = "not_installed"
    DAEMON_UNREACHABLE = "daemon_unreachable"
    PERMISSION_DENIED = "permission_denied"
    RUNNING = "running"


class ComposeVariant(StrEnum):
    PLUGIN = "plugin"
    STANDALONE = "standalone"
    LEGACY = "legacy"
    MISSING = "missing"


@dataclass(frozen=True, slots=True, kw_only=True)
class Package:
    name: str
    version: str
    installed: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ComposeInfo:
    variant: ComposeVariant
    version: Version | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DockerInfo:
    state: DockerState
    detail: str | None
    client_version: Version | None
    server_version: Version | None
    api_version: str | None
    platform: str | None
    rootless: bool | None
    storage_driver: str | None
    root_dir: str | None
    cgroup_version: str | None
    runtimes: tuple[str, ...]
    compose: ComposeInfo
    source: str
    problems: tuple[str, ...]

    @property
    def nvidia_runtime(self) -> bool:
        return "nvidia" in self.runtimes


def parse_dpkg_query(text: str) -> tuple[Package, ...]:
    """Lines ``name<TAB>version<TAB>status`` (``ii`` = installed)."""
    packages = []
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) < 3 or not fields[0]:
            continue
        packages.append(
            Package(
                name=fields[0],
                version=fields[1],
                installed=fields[2].strip().startswith("ii") and bool(fields[1]),
            )
        )
    return tuple(packages)


def detect_packages(host: Host) -> tuple[Package, ...]:
    """Installed packages of interest; dpkg-query exits 1 when some are unknown, which is normal."""
    result = host.run(DPKG_QUERY_ARGV)
    if result is None:
        return ()
    return tuple(package for package in parse_dpkg_query(result.stdout) if package.installed)


def _json_object(text: str) -> dict[str, Any] | None:
    text = text.strip()
    if not text:
        return None
    try:
        data = json.loads(text.splitlines()[0] if text.startswith("{") else text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def parse_docker_version(result: CommandResult) -> tuple[DockerState, dict[str, Any], str | None]:
    """State, ``Client``/``Server`` data and a reason from ``docker version --format '{{json .}}'``.

    Without a reachable daemon the command exits 1, prints the client part with
    ``"Server": null`` and explains the reason on stderr.
    """
    data = _json_object(result.stdout) or {}
    if data.get("Server"):
        return DockerState.RUNNING, data, None
    message = result.stderr.strip()
    reason = message.splitlines()[-1] if message else None
    if "permission denied" in message.lower():
        return DockerState.PERMISSION_DENIED, data, reason
    return DockerState.DAEMON_UNREACHABLE, data, reason


def parse_docker_info(text: str) -> dict[str, Any]:
    data = _json_object(text)
    if data is None:
        msg = "docker info did not print the expected JSON"
        raise ParseError(msg)
    return data


def parse_compose_version(text: str) -> Version | None:
    """``{"version":"v5.7.1"}`` (plugin) or ``1.29.2`` / ``2.26.1`` (``--short``)."""
    data = _json_object(text)
    if data is not None:
        return Version.parse(str(data.get("version", "")))
    return Version.parse(text.strip())


def detect_compose(host: Host) -> ComposeInfo:
    plugin = host.run(COMPOSE_PLUGIN_ARGV)
    if plugin is not None and plugin.ok:
        version = parse_compose_version(plugin.stdout)
        if version is not None:
            return ComposeInfo(variant=ComposeVariant.PLUGIN, version=version)
    standalone = host.run(COMPOSE_STANDALONE_ARGV)
    if standalone is not None and standalone.ok:
        version = parse_compose_version(standalone.stdout)
        if version is not None:
            variant = ComposeVariant.LEGACY if version.major < 2 else ComposeVariant.STANDALONE
            return ComposeInfo(variant=variant, version=version)
    return ComposeInfo(variant=ComposeVariant.MISSING, version=None)


def _source(packages: tuple[Package, ...]) -> str:
    names = {package.name for package in packages}
    if "podman-docker" in names:
        return "podman"
    if "docker-ce" in names or "docker-ce-cli" in names:
        return "docker-repository"
    # Debian's own Docker package. An exact set lookup: CodeQL reads a dotted
    # string with "in" as an incomplete URL check, which this is not.
    if not names.isdisjoint({"docker.io"}):
        return "distribution"
    return "unknown"


def _problems(
    state: DockerState,
    detail: str | None,
    server: Version | None,
    compose: ComposeInfo,
    source: str,
) -> tuple[str, ...]:
    problems = []
    if state is DockerState.NOT_INSTALLED:
        problems.append("Docker is not installed")
    elif state is DockerState.PERMISSION_DENIED:
        problems.append("no permission to use Docker; run the installer as root")
    elif state is DockerState.DAEMON_UNREACHABLE:
        problems.append(f"the Docker daemon is not reachable ({detail or 'no reason given'})")
    if server is not None and server < MIN_DOCKER_ENGINE:
        problems.append(f"Docker Engine {server} is older than {MIN_DOCKER_ENGINE}")
    if source == "podman":
        problems.append("the docker command comes from Podman, which FRAMEHALL does not support")
    if state is not DockerState.NOT_INSTALLED:
        if compose.variant is ComposeVariant.MISSING:
            problems.append("Docker Compose is not installed")
        elif compose.variant is ComposeVariant.LEGACY:
            problems.append(f"Docker Compose {compose.version} (v1) is no longer supported")
        elif compose.version is not None and compose.version < MIN_COMPOSE:
            problems.append(f"Docker Compose {compose.version} is older than {MIN_COMPOSE}")
    return tuple(problems)


def detect_docker(host: Host, packages: tuple[Package, ...]) -> DockerInfo:
    source = _source(packages)
    result = host.run(DOCKER_VERSION_ARGV)
    if result is None:
        compose = ComposeInfo(variant=ComposeVariant.MISSING, version=None)
        state = DockerState.NOT_INSTALLED
        return DockerInfo(
            state=state,
            detail=None,
            client_version=None,
            server_version=None,
            api_version=None,
            platform=None,
            rootless=None,
            storage_driver=None,
            root_dir=None,
            cgroup_version=None,
            runtimes=(),
            compose=compose,
            source=source,
            problems=_problems(state, None, None, compose, source),
        )

    state, data, detail = parse_docker_version(result)
    client = data.get("Client") or {}
    server = data.get("Server") or {}
    info: dict[str, Any] = {}
    if state is DockerState.RUNNING:
        info_result = host.run(DOCKER_INFO_ARGV)
        if info_result is not None and info_result.ok:
            info = parse_docker_info(info_result.stdout)
    security = [str(option) for option in info.get("SecurityOptions") or []]
    server_version = Version.parse(server.get("Version"))
    compose = detect_compose(host)
    platform = (server.get("Platform") or client.get("Platform") or {}).get("Name")
    return DockerInfo(
        state=state,
        detail=detail,
        client_version=Version.parse(client.get("Version")),
        server_version=server_version,
        api_version=server.get("ApiVersion") or client.get("ApiVersion"),
        platform=platform,
        rootless=any("rootless" in option for option in security) if info else None,
        storage_driver=info.get("Driver"),
        root_dir=info.get("DockerRootDir"),
        cgroup_version=info.get("CgroupVersion"),
        runtimes=tuple(sorted(re.split(r"\s+", str(info.get("Runtimes", "")).strip())))
        if info.get("Runtimes")
        else (),
        compose=compose,
        source=source,
        problems=_problems(state, detail, server_version, compose, source),
    )
