"""Caddy and other services that affect the installation plan."""

from __future__ import annotations

from dataclasses import dataclass

from framehall_installer.detect.host import Host
from framehall_installer.detect.versions import Version

CADDY_VERSION_ARGV = ("caddy", "version")
CADDYFILE_PATH = "/etc/caddy/Caddyfile"
# Web servers and proxies that may already own ports 80/443, and Docker.
SERVICE_UNITS = ("docker", "caddy", "nginx", "apache2", "traefik", "haproxy")
SYSTEMCTL_ARGV = ("systemctl", "is-active", *SERVICE_UNITS)


@dataclass(frozen=True, slots=True, kw_only=True)
class ServiceState:
    unit: str
    state: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CaddyInfo:
    installed: bool
    version: Version | None
    caddyfile_present: bool


def parse_systemctl_is_active(text: str, units: tuple[str, ...]) -> tuple[ServiceState, ...]:
    """``systemctl is-active a b c`` prints one state per unit, in order."""
    states = [line.strip() for line in text.splitlines() if line.strip()]
    if len(states) != len(units):
        return ()
    return tuple(
        ServiceState(unit=unit, state=state) for unit, state in zip(units, states, strict=True)
    )


def detect_services(host: Host) -> tuple[ServiceState, ...]:
    """States of the relevant units; empty without systemd (exit code 3 only means "inactive")."""
    result = host.run(SYSTEMCTL_ARGV)
    if result is None:
        return ()
    return parse_systemctl_is_active(result.stdout, SERVICE_UNITS)


def detect_caddy(host: Host) -> CaddyInfo:
    result = host.run(CADDY_VERSION_ARGV)
    version = Version.parse(result.stdout) if result is not None and result.ok else None
    return CaddyInfo(
        installed=result is not None,
        version=version,
        caddyfile_present=host.exists(CADDYFILE_PATH),
    )
