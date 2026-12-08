from __future__ import annotations

import pytest

from framehall_installer.detect.docker import (
    COMPOSE_PLUGIN_ARGV,
    COMPOSE_STANDALONE_ARGV,
    DOCKER_INFO_ARGV,
    DOCKER_VERSION_ARGV,
    DPKG_QUERY_ARGV,
    ComposeVariant,
    DockerState,
    Package,
    detect_compose,
    detect_docker,
    detect_packages,
    parse_compose_version,
    parse_dpkg_query,
)
from framehall_installer.detect.host import ReplayHost
from framehall_installer.detect.versions import Version
from tests.helpers import make_host, system_recording, tool_output


def _tool_result(name: str, returncode: int) -> tuple[int, str, str]:
    return returncode, tool_output(f"{name}.stdout"), tool_output(f"{name}.stderr")


@pytest.mark.parametrize("system", ["debian-12-docker.json", "debian-13-docker.json"])
def test_recorded_running_docker(system: str) -> None:
    host = ReplayHost(system_recording(system))
    packages = detect_packages(host)
    docker = detect_docker(host, packages)
    assert docker.state is DockerState.RUNNING
    assert docker.server_version == Version(29, 9, 3)
    assert docker.client_version == Version(29, 9, 3)
    assert docker.compose.variant is ComposeVariant.PLUGIN
    assert docker.compose.version == Version(5, 8, 1)
    assert docker.source == "docker-repository"
    assert docker.storage_driver == "overlayfs"
    assert docker.root_dir == "/var/lib/docker"
    assert docker.rootless is False
    assert "runc" in docker.runtimes
    assert not docker.nvidia_runtime
    assert docker.problems == ()


def test_recorded_without_docker() -> None:
    host = ReplayHost(system_recording("debian-12-minimal.json"))
    docker = detect_docker(host, detect_packages(host))
    assert docker.state is DockerState.NOT_INSTALLED
    assert docker.problems == ("Docker is not installed",)


def test_daemon_not_running() -> None:
    host = make_host(
        commands={
            DOCKER_VERSION_ARGV: _tool_result("docker-version-no-daemon", 1),
            COMPOSE_PLUGIN_ARGV: _tool_result("docker-compose-missing-plugin", 125),
            COMPOSE_STANDALONE_ARGV: None,
        }
    )
    docker = detect_docker(host, ())
    assert docker.state is DockerState.DAEMON_UNREACHABLE
    assert docker.client_version == Version(29, 9, 3)
    assert docker.server_version is None
    assert docker.detail is not None
    assert "failed to connect" in docker.detail
    assert docker.compose.variant is ComposeVariant.MISSING
    assert "Docker Compose is not installed" in docker.problems


def test_permission_denied() -> None:
    host = make_host(
        commands={
            DOCKER_VERSION_ARGV: _tool_result("docker-version-permission-denied", 1),
            COMPOSE_PLUGIN_ARGV: (0, '{"version":"v5.8.1"}\n', ""),
        }
    )
    docker = detect_docker(host, ())
    assert docker.state is DockerState.PERMISSION_DENIED
    assert docker.problems == ("no permission to use Docker; run the installer as root",)


def test_distribution_docker_package() -> None:
    # Hand-written: Debian's own docker.io package; only an exact name matches.
    version_json = '{"Client":{"Version":"26.1.5"},"Server":{"Version":"26.1.5"}}'
    host = make_host(
        commands={
            DOCKER_VERSION_ARGV: (0, version_json, ""),
            DOCKER_INFO_ARGV: (0, '{"ServerVersion":"26.1.5"}', ""),
        }
    )
    distribution = (Package(name="docker.io", version="26.1.5+dfsg1-9+b1", installed=True),)
    docker = detect_docker(host, distribution)
    assert docker.source == "distribution"
    # Too old for isolated internal networks (Engine 28, Security GW-7).
    assert "Docker Engine 26.1.5 is older than 28.0.0" in docker.problems
    lookalike = (Package(name="docker.io-doc", version="26.1.5+dfsg1-9+b1", installed=True),)
    assert detect_docker(host, lookalike).source == "unknown"


def test_old_engine_legacy_compose_and_podman() -> None:
    # Hand-written: an old distribution Engine with Compose v1 and a podman shim.
    version_json = '{"Client":{"Version":"20.10.24"},"Server":{"Version":"20.10.24"}}'
    host = make_host(
        commands={
            DOCKER_VERSION_ARGV: (0, version_json, ""),
            DOCKER_INFO_ARGV: (0, '{"ServerVersion":"20.10.24","Runtimes":"nvidia runc "}', ""),
            COMPOSE_PLUGIN_ARGV: (125, "", "unknown flag: --format"),
            COMPOSE_STANDALONE_ARGV: (0, "1.29.2\n", ""),
        }
    )
    packages = (Package(name="podman-docker", version="4.3.1", installed=True),)
    docker = detect_docker(host, packages)
    assert docker.state is DockerState.RUNNING
    assert docker.compose.variant is ComposeVariant.LEGACY
    assert docker.nvidia_runtime
    assert docker.problems == (
        "Docker Engine 20.10.24 is older than 28.0.0",
        "the docker command comes from Podman, which FRAMEHALL does not support",
        "Docker Compose 1.29.2 (v1) is no longer supported",
    )


def test_standalone_compose_v2() -> None:
    host = make_host(
        commands={COMPOSE_PLUGIN_ARGV: None, COMPOSE_STANDALONE_ARGV: (0, "2.26.1\n", "")}
    )
    compose = detect_compose(host)
    assert compose.variant is ComposeVariant.STANDALONE
    assert compose.version == Version(2, 26, 1)


@pytest.mark.parametrize(
    ("text", "version"),
    [
        ('{"version":"v5.8.1"}\n', Version(5, 8, 1)),
        ('{"version":"2.29.7"}', Version(2, 29, 7)),
        ("1.29.2\n", Version(1, 29, 2)),
        ("", None),
    ],
)
def test_parse_compose_version(text: str, version: Version | None) -> None:
    assert parse_compose_version(text) == version


def test_dpkg_query_recorded_and_states() -> None:
    recording = system_recording("debian-13-docker.json")
    entry = next(c for c in recording["commands"] if tuple(c["argv"]) == DPKG_QUERY_ARGV)
    # dpkg-query exits 1 because some of the queried packages are unknown.
    assert entry["result"]["returncode"] == 1
    packages = parse_dpkg_query(entry["result"]["stdout"])
    assert {package.name for package in packages if package.installed} == {
        "docker-ce-cli",
        "docker-compose-plugin",
    }
    removed = parse_dpkg_query("docker.io\t\tun \ncaddy\t2.6.2-6\trc \n")
    assert not any(package.installed for package in removed)


def test_packages_without_dpkg() -> None:
    assert detect_packages(make_host(commands={DPKG_QUERY_ARGV: None})) == ()
