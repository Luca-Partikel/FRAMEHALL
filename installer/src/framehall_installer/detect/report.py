"""The complete system report and its JSON and text forms."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Any, TypeVar

from framehall_installer.detect.docker import DockerInfo, Package, detect_docker, detect_packages
from framehall_installer.detect.gpu import GpuInfo, detect_gpus
from framehall_installer.detect.hardware import CpuInfo, MemoryInfo, detect_cpu, detect_memory
from framehall_installer.detect.host import Host
from framehall_installer.detect.installation import (
    DEFAULT_DATA_ROOT,
    ExistingInstallation,
    detect_existing_installation,
)
from framehall_installer.detect.network import NetworkInfo, detect_network
from framehall_installer.detect.osinfo import OperatingSystem, detect_operating_system
from framehall_installer.detect.ports import DEFAULT_PORTS, PortsInfo, detect_ports
from framehall_installer.detect.services import (
    CaddyInfo,
    ServiceState,
    detect_caddy,
    detect_services,
)
from framehall_installer.detect.storage import (
    BlockDevice,
    Mount,
    PathSpace,
    detect_block_devices,
    detect_mounts,
    space_for_path,
    storage_mounts,
)
from framehall_installer.detect.versions import Version

REPORT_SCHEMA_VERSION = 1

T = TypeVar("T")


@dataclass(frozen=True, slots=True, kw_only=True)
class SectionError:
    section: str
    message: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SystemReport:
    schema_version: int
    running_as_root: bool
    operating_system: OperatingSystem | None
    cpu: CpuInfo | None
    memory: MemoryInfo | None
    block_devices: tuple[BlockDevice, ...]
    mounts: tuple[Mount, ...]
    data_root_space: PathSpace | None
    network: NetworkInfo | None
    ports: PortsInfo | None
    packages: tuple[Package, ...]
    docker: DockerInfo | None
    caddy: CaddyInfo | None
    services: tuple[ServiceState, ...]
    gpu: GpuInfo | None
    existing_installation: ExistingInstallation | None
    errors: tuple[SectionError, ...]


def collect_system_report(
    host: Host,
    *,
    data_root: str = DEFAULT_DATA_ROOT,
    ports: Iterable[int] = DEFAULT_PORTS,
) -> SystemReport:
    """Inspect the host. Read-only; a section that cannot be read is reported in ``errors``."""
    errors: list[SectionError] = []

    def section(name: str, detect: Callable[[], T]) -> T | None:
        try:
            return detect()
        # Unknown systems print unexpected output. One unreadable section must
        # not hide the others, so the failure is reported, never swallowed.
        except (ValueError, KeyError, TypeError) as exc:
            errors.append(SectionError(section=name, message=str(exc) or type(exc).__name__))
            return None

    wanted_ports = tuple(ports)
    all_mounts = section("mounts", lambda: detect_mounts(host)) or ()
    packages = section("packages", lambda: detect_packages(host)) or ()
    docker = section("docker", lambda: detect_docker(host, packages))
    docker_running = docker is not None and docker.state == "running"
    return SystemReport(
        schema_version=REPORT_SCHEMA_VERSION,
        running_as_root=host.effective_uid() == 0,
        operating_system=section("operating_system", lambda: detect_operating_system(host)),
        cpu=section("cpu", lambda: detect_cpu(host)),
        memory=section("memory", lambda: detect_memory(host)),
        block_devices=section("block_devices", lambda: detect_block_devices(host)) or (),
        mounts=storage_mounts(all_mounts),
        data_root_space=section(
            "data_root_space", lambda: space_for_path(host, data_root, all_mounts)
        ),
        network=section("network", lambda: detect_network(host)),
        ports=section("ports", lambda: detect_ports(host, wanted_ports)),
        packages=packages,
        docker=docker,
        caddy=section("caddy", lambda: detect_caddy(host)),
        services=section("services", lambda: detect_services(host)) or (),
        gpu=section("gpu", lambda: detect_gpus(host)),
        existing_installation=section(
            "existing_installation",
            lambda: detect_existing_installation(host, data_root, docker_running=docker_running),
        ),
        errors=tuple(errors),
    )


# Derived values that belong in the JSON report next to the fields.
_JSON_PROPERTIES: dict[type, tuple[str, ...]] = {
    Mount: ("read_only", "network", "unix_permissions"),
    NetworkInfo: ("lan_addresses",),
    GpuInfo: ("acceleration_candidates",),
    DockerInfo: ("nvidia_runtime",),
    ExistingInstallation: ("found",),
}


def to_jsonable(value: Any) -> Any:
    """Report objects as JSON-compatible data."""
    if isinstance(value, Version):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        data = {
            field.name: to_jsonable(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
        for name in _JSON_PROPERTIES.get(type(value), ()):
            data[name] = to_jsonable(getattr(value, name))
        return data
    if isinstance(value, tuple | list):
        return [to_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    return value


def _size(value: int | None) -> str:
    if value is None:
        return "unknown"
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
        amount /= 1024
    return f"{amount:.1f} TiB"


def format_report(report: SystemReport) -> str:
    """Short human-readable summary."""
    lines: list[str] = []
    system = report.operating_system
    if system is not None:
        lines.append(f"System:      {system.pretty_name or system.id or 'unknown'}")
        lines.append(
            f"             kernel {system.kernel_release or '?'}, "
            f"architecture {system.architecture or '?'}"
        )
        lines.append(f"Support:     {system.support.value} ({system.support_reason})")
        if system.container:
            lines.append(f"Container:   running inside {system.container}")
    if report.cpu is not None:
        cores = report.cpu.physical_cores
        core_text = f"{cores} cores, " if cores else ""
        lines.append(
            f"CPU:         {report.cpu.model or 'unknown'} "
            f"({core_text}{report.cpu.logical_cpus} threads)"
        )
    if report.memory is not None:
        lines.append(
            f"Memory:      {_size(report.memory.total_bytes)} "
            f"({_size(report.memory.available_bytes)} available)"
        )
    if report.data_root_space is not None:
        space = report.data_root_space
        lines.append(
            f"Free space:  {_size(space.usage.free_bytes)} for {space.path} "
            f"(measured at {space.measured_at})"
        )
    if report.network is not None:
        addresses = ", ".join(report.network.lan_addresses) or "none found"
        lines.append(f"Network:     {addresses}")
    if report.ports is not None:
        for conflict in report.ports.conflicts:
            owners = ", ".join(
                f"{item.process or 'unknown process'} on {item.address}"
                for item in conflict.listeners
            )
            lines.append(f"Port {conflict.port}:    in use by {owners}")
    if report.docker is not None:
        docker = report.docker
        if docker.server_version is not None:
            engine = f"Engine {docker.server_version}"
        elif docker.client_version is not None:
            engine = f"client {docker.client_version}"
        else:
            engine = "not installed"
        compose = (
            f"Compose {docker.compose.version} ({docker.compose.variant.value})"
            if docker.compose.version
            else "no Compose"
        )
        lines.append(f"Docker:      {engine}, {compose}, state {docker.state.value}")
        lines.extend(f"             ! {problem}" for problem in docker.problems)
    if report.caddy is not None and report.caddy.installed:
        lines.append(f"Caddy:       {report.caddy.version or 'unknown version'}")
    if report.gpu is not None:
        gpus = [
            f"{device.vendor or device.vendor_id or '?'} ({device.driver or 'no driver'})"
            for device in report.gpu.devices
        ]
        candidates = ", ".join(report.gpu.acceleration_candidates) or "none"
        lines.append(f"GPU:         {', '.join(gpus) or 'none'}; candidates: {candidates}")
    existing = report.existing_installation
    if existing is not None and existing.found:
        lines.append(
            f"Existing:    {existing.data_root} ({', '.join(existing.directories) or 'empty'}), "
            f"{len(existing.containers)} containers"
        )
    if not report.running_as_root:
        lines.append("Note:        not running as root; some details are incomplete")
    lines.extend(f"Error:       {e.section}: {e.message}" for e in report.errors)
    return "\n".join(lines)
