"""Can these settings be installed on this system? Findings with a reason and a fix.

An ``ERROR`` blocks the installation, a ``WARNING`` needs the administrator's
attention, a ``NOTE`` explains what the installer will do. The checks only
read the report and the settings; measuring free space for a path that the
administrator typed is passed in as ``measure``, and looking at who owns the
data directory as ``ownership`` (plan/ownership.py).
"""

from __future__ import annotations

import ipaddress
import os
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from framehall_installer.detect.docker import DockerState
from framehall_installer.detect.installation import MANAGED_DIRECTORIES
from framehall_installer.detect.osinfo import SupportLevel
from framehall_installer.detect.report import SystemReport
from framehall_installer.detect.storage import PathSpace
from framehall_installer.plan.ownership import OwnershipProblem
from framehall_installer.plan.plan import env_problems
from framehall_installer.plan.settings import (
    AccessMode,
    InstallSettings,
    TlsIssuer,
    is_ip_address,
    metadata_country,
    metadata_language,
    private_subnet,
)

GIB = 1024**3

# Provisional minimums until measurements on real systems exist (QA, WP-Q3).
MIN_MEMORY_BYTES = 1 * GIB
RECOMMENDED_MEMORY_BYTES = 2 * GIB
RECOMMENDED_CPUS = 2
# Images, database and caches without media.
MIN_FREE_BYTES = 5 * GIB
RECOMMENDED_FREE_BYTES = 20 * GIB

# A data root inside these would mix FRAMEHALL data with the system.
SYSTEM_DIRECTORIES = (
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/lib",
    "/lib64",
    "/proc",
    "/run",
    "/sbin",
    "/sys",
    "/usr",
    "/var/lib/docker",
)

_HOSTNAME = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.?$"
)
# Names that public certificate authorities never issue certificates for.
_PRIVATE_SUFFIXES = (".local", ".lan", ".home", ".internal", ".localdomain", ".test", ".arpa")


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    NOTE = "note"


class Topic(StrEnum):
    SYSTEM = "system"
    DOCKER = "docker"
    STORAGE = "storage"
    NETWORK = "network"
    METADATA = "metadata"


@dataclass(frozen=True, slots=True, kw_only=True)
class Finding:
    severity: Severity
    topic: Topic
    message: str
    hint: str = ""


Measure = Callable[[str], PathSpace | None]
# Data directory -> problems that would let someone else steer root.
Ownership = Callable[[str], tuple[OwnershipProblem, ...]]


def has_errors(findings: tuple[Finding, ...]) -> bool:
    return any(finding.severity is Severity.ERROR for finding in findings)


def _size(value: int) -> str:
    return f"{value / GIB:.1f} GiB"


def check_system(
    report: SystemReport, *, resuming: bool = False, reuse_data: bool = False
) -> tuple[Finding, ...]:
    """Findings about the machine itself, independent of the settings.

    ``resuming``: the installer continues its own interrupted installation,
    so the traces of that installation are expected.
    ``reuse_data``: the data root holds what an uninstall kept, and the new
    installation continues with it (its containers must be gone).
    """
    found: list[Finding] = []

    def add(severity: Severity, topic: Topic, message: str, hint: str = "") -> None:
        found.append(Finding(severity=severity, topic=topic, message=message, hint=hint))

    if not report.running_as_root:
        add(
            Severity.ERROR,
            Topic.SYSTEM,
            "The installer is not running as root.",
            "Start it with sudo; it needs root to create directories and run Docker.",
        )
    system = report.operating_system
    if system is None:
        add(Severity.ERROR, Topic.SYSTEM, "The operating system could not be identified.")
    elif system.support is SupportLevel.UNSUPPORTED:
        add(Severity.ERROR, Topic.SYSTEM, f"Unsupported system: {system.support_reason}.")
    elif system.support is SupportLevel.BEST_EFFORT:
        add(
            Severity.WARNING,
            Topic.SYSTEM,
            f"Best-effort support only: {system.support_reason}.",
            "Debian 12 and 13 are the tested systems.",
        )
    if system is not None and system.container:
        add(
            Severity.WARNING,
            Topic.SYSTEM,
            f"The installer runs inside a container ({system.container}).",
            "Install FRAMEHALL on the host or in a virtual machine.",
        )
    if (
        system is not None
        and system.security_modules is not None
        and "landlock" not in system.security_modules
    ):
        # Core decodes uploaded profile pictures only in a child process that
        # locks itself with Landlock (Security AV-1); without it, uploads fail.
        add(
            Severity.WARNING,
            Topic.SYSTEM,
            "The kernel has no Landlock, which profile pictures need: FRAMEHALL refuses "
            "picture uploads on it.",
            "Everything else works. For profile pictures, use a kernel with Landlock "
            "enabled: Linux 5.13 or later with landlock in its active security modules "
            "(/sys/kernel/security/lsm, set with the lsm= boot option).",
        )
    memory = report.memory
    if memory is not None:
        if memory.total_bytes < MIN_MEMORY_BYTES:
            add(
                Severity.ERROR,
                Topic.SYSTEM,
                f"Only {_size(memory.total_bytes)} of memory; FRAMEHALL needs at least "
                f"{_size(MIN_MEMORY_BYTES)}.",
            )
        elif memory.total_bytes < RECOMMENDED_MEMORY_BYTES:
            add(
                Severity.WARNING,
                Topic.SYSTEM,
                f"{_size(memory.total_bytes)} of memory; {_size(RECOMMENDED_MEMORY_BYTES)} "
                "or more is recommended.",
            )
    if report.cpu is not None and report.cpu.logical_cpus < RECOMMENDED_CPUS:
        add(
            Severity.WARNING,
            Topic.SYSTEM,
            f"{report.cpu.logical_cpus} CPU thread; transcoding will be slow.",
        )
    found.extend(_check_docker(report))
    existing = report.existing_installation
    if existing is not None and existing.found and resuming:
        add(
            Severity.NOTE,
            Topic.SYSTEM,
            f"Continuing the interrupted installation in {existing.data_root}.",
            "Steps that already finished find nothing left to do.",
        )
    elif existing is not None and existing.found and reuse_data and not existing.containers:
        add(
            Severity.NOTE,
            Topic.SYSTEM,
            f"Continuing with the data in {existing.data_root}.",
            "The database, secrets and settings there stay; an older database schema is "
            "migrated when FRAMEHALL starts.",
        )
    elif existing is not None and existing.found and reuse_data:
        add(
            Severity.ERROR,
            Topic.SYSTEM,
            f"FRAMEHALL's containers still exist ({existing.data_root}).",
            "Remove them first: framehall-installer uninstall (keeps the data).",
        )
    elif existing is not None and existing.found:
        add(
            Severity.ERROR,
            Topic.SYSTEM,
            f"FRAMEHALL is already installed or was not removed completely ({existing.data_root}).",
            "A new installation never overwrites it. An installed FRAMEHALL is changed with "
            "update, repair or uninstall; to install again on the data an uninstall kept, "
            "add --reuse-data.",
        )
    found.extend(
        Finding(
            severity=Severity.WARNING,
            topic=Topic.SYSTEM,
            message=f"Could not read {error.section.replace('_', ' ')}: {error.message}",
        )
        for error in report.errors
    )
    return tuple(found)


def _check_docker(report: SystemReport) -> list[Finding]:
    docker = report.docker
    if docker is None:
        return [
            Finding(
                severity=Severity.ERROR,
                topic=Topic.DOCKER,
                message="Docker could not be checked.",
            )
        ]
    if docker.state is DockerState.NOT_INSTALLED:
        return [
            Finding(
                severity=Severity.NOTE,
                topic=Topic.DOCKER,
                message="Docker is not installed.",
                hint="The installer adds Docker Engine and the Compose plugin from Docker's "
                "APT repository.",
            )
        ]
    found = [
        Finding(
            severity=Severity.ERROR,
            topic=Topic.DOCKER,
            message=_sentence(problem),
            hint=engine_hint(docker.source) if problem.startswith("Docker Engine ") else "",
        )
        for problem in docker.problems
    ]
    if docker.rootless:
        found.append(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.DOCKER,
                message="Rootless Docker is not supported.",
                hint="FRAMEHALL needs the system Docker daemon.",
            )
        )
    return found


def engine_hint(source: str) -> str:
    """How to get Docker Engine 28, which isolates FRAMEHALL's internal networks."""
    if source == "distribution":
        return (
            "FRAMEHALL needs Docker Engine 28.0 or later, which keeps its internal networks "
            "away from services on this server. Replace the distribution's docker.io with "
            "Docker's own packages: remove it (apt remove docker.io), then run the installer "
            "again, which installs the current Docker Engine from Docker's APT repository."
        )
    return (
        "FRAMEHALL needs Docker Engine 28.0 or later, which keeps its internal networks away "
        "from services on this server. Update Docker Engine "
        "(https://docs.docker.com/engine/install/)."
    )


def engine_problem(report: SystemReport) -> str | None:
    """Docker Engine older than FRAMEHALL's minimum, with the way out (Security II-1).

    Installing checks it with the rest of the system; update and repair
    refuse with it too, because Docker 26 silently ignores the isolated
    gateway mode of the internal networks, and 27 refuses the project.
    """
    docker = report.docker
    if docker is None:
        return None
    for problem in docker.problems:
        if problem.startswith("Docker Engine "):
            return f"{_sentence(problem)} {engine_hint(docker.source)}"
    return None


def _sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return text
    text = text[0].upper() + text[1:]
    return text if text.endswith(".") else f"{text}."


def check_settings(
    settings: InstallSettings,
    report: SystemReport,
    measure: Measure,
    *,
    resuming: bool = False,
    ownership: Ownership | None = None,
) -> tuple[Finding, ...]:
    """Findings about the chosen storage and network settings on this system.

    ``resuming``: while FRAMEHALL's own containers from the interrupted run
    are running, its ports are expected to be in use. They are held by
    ``docker-proxy``, or by an unknown process when ``ss`` cannot name it.
    ``ownership``: checks the data directory on this machine (None when the
    report is a replay from another machine).
    """
    existing = report.existing_installation
    own_ports = (
        resuming
        and existing is not None
        and any(container.state == "running" for container in existing.containers)
    )
    return (
        *(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.STORAGE if problem.directory else Topic.NETWORK,
                message=problem.message,
                hint="Choose a value without it.",
            )
            for problem in env_problems(settings)
        ),
        *_check_storage(settings, measure, ownership),
        *_check_media(settings, measure),
        *_check_network(settings, report, own_ports=own_ports),
        *_check_subnets(settings, report),
        *_check_metadata(settings),
    )


_SUBNET_HINT = (
    "Choose another free private network, such as 10.217.39.0/28: --frontend-subnet or "
    "--gateway-subnet with --yes, or in a custom installation on the network screen."
)


def _check_subnets(settings: InstallSettings, report: SystemReport) -> list[Finding]:
    """FRAMEHALL's fixed networks must be valid, apart and free on this server.

    Docker refuses a network that overlaps one of its own, and one that
    overlaps the server's network would hide those addresses from the server.
    A subnet's own bridge (on a second run) is not a clash.
    """
    found: list[Finding] = []
    subnets: list[tuple[str, ipaddress.IPv4Network]] = []
    for label, value in (
        ("The network between Caddy and Core", settings.frontend_subnet),
        ("The downloader's network", settings.gateway_subnet),
    ):
        try:
            subnets.append((label, ipaddress.IPv4Network(private_subnet(value))))
        except ValueError as exc:
            found.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.NETWORK,
                    message=f"{label}: {exc}.",
                    hint=_SUBNET_HINT,
                )
            )
    if len(subnets) == 2 and subnets[0][1].overlaps(subnets[1][1]):
        (first, one), (_, other) = subnets
        found.append(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.NETWORK,
                message=f"{first} {one} overlaps the downloader's network {other}.",
                hint=_SUBNET_HINT,
            )
        )
    for interface in report.network.interfaces if report.network is not None else ():
        for address in interface.addresses:
            if address.prefix_length is None:
                continue
            try:
                network = ipaddress.ip_interface(
                    f"{address.address}/{address.prefix_length}"
                ).network
            except ValueError:
                continue
            for label, subnet in subnets:
                if network.version != 4 or network == subnet or not network.overlaps(subnet):
                    continue
                found.append(
                    Finding(
                        severity=Severity.ERROR,
                        topic=Topic.NETWORK,
                        message=f"{label} {subnet} overlaps {network} on {interface.name}.",
                        hint=_SUBNET_HINT,
                    )
                )
    return found


def _check_metadata(settings: InstallSettings) -> list[Finding]:
    findings = []
    for label, value, check, hint in (
        ("language", settings.metadata_language, metadata_language, "For example de or de-DE."),
        ("country", settings.metadata_country, metadata_country, "For example DE."),
    ):
        try:
            check(value)
        except ValueError as exc:
            findings.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.METADATA,
                    message=f"The metadata {label}: {exc}.",
                    hint=hint,
                )
            )
    return findings


def _check_path(label: str, path: str) -> Finding | None:
    if not path.startswith("/"):
        return Finding(
            severity=Severity.ERROR,
            topic=Topic.STORAGE,
            message=f"The {label} must be an absolute path: {path or '(empty)'}",
        )
    normalized = posixpath.normpath(path)
    if normalized == "/" or any(
        normalized == system or normalized.startswith(f"{system}/") for system in SYSTEM_DIRECTORIES
    ):
        return Finding(
            severity=Severity.ERROR,
            topic=Topic.STORAGE,
            message=f"The {label} {normalized} is a system directory.",
            hint="Use a directory of its own, such as /srv/framehall.",
        )
    return None


def _check_storage(
    settings: InstallSettings, measure: Measure, ownership: Ownership | None
) -> list[Finding]:
    found: list[Finding] = []
    problem = _check_path("data directory", settings.data_root)
    if problem is not None:
        return [problem]
    if ownership is not None:
        found.extend(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.STORAGE,
                message=f"Not safe for the installer, which runs as root: {owned.message}",
                hint=owned.hint,
            )
            for owned in ownership(settings.data_root)
        )
    space = measure(settings.data_root)
    if space is None:
        found.append(
            Finding(
                severity=Severity.WARNING,
                topic=Topic.STORAGE,
                message=f"Free space for {settings.data_root} could not be measured.",
            )
        )
        return found
    free = space.usage.free_bytes
    if free < MIN_FREE_BYTES:
        found.append(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.STORAGE,
                message=f"Only {_size(free)} free for {settings.data_root}; FRAMEHALL needs "
                f"at least {_size(MIN_FREE_BYTES)} without media.",
            )
        )
    elif free < RECOMMENDED_FREE_BYTES:
        found.append(
            Finding(
                severity=Severity.WARNING,
                topic=Topic.STORAGE,
                message=f"{_size(free)} free for {settings.data_root}; "
                f"{_size(RECOMMENDED_FREE_BYTES)} or more is recommended.",
            )
        )
    mount = space.mount
    if mount is not None:
        if mount.read_only:
            found.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.STORAGE,
                    message=f"{mount.target} is mounted read-only.",
                )
            )
        if mount.network:
            found.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.STORAGE,
                    message=f"{settings.data_root} is on a network filesystem ({mount.fstype}).",
                    hint="The database needs a local disk. Media may live on a network "
                    "share: choose it as the media directory.",
                )
            )
        elif not mount.unix_permissions:
            found.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.STORAGE,
                    message=f"{mount.fstype} on {mount.target} has no Unix permissions.",
                    hint="The services run as separate users; use ext4, XFS or Btrfs.",
                )
            )
    return found


def _check_media(settings: InstallSettings, measure: Measure) -> list[Finding]:
    found: list[Finding] = []
    if settings.media_root is None:
        return found
    problem = _check_path("media directory", settings.media_root)
    if problem is None:
        problem = _check_media_place(settings.media_root, settings.data_root)
    if problem is not None:
        return [problem]
    media_space = measure(settings.media_root)
    if media_space is not None and media_space.measured_at != posixpath.normpath(
        settings.media_root
    ):
        found.append(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.STORAGE,
                message=f"The media directory {settings.media_root} does not exist.",
                hint="Mount or create it first; the installer only reads it.",
            )
        )
    elif media_space is not None and media_space.mount is not None and media_space.mount.read_only:
        found.append(
            Finding(
                severity=Severity.NOTE,
                topic=Topic.STORAGE,
                message=f"The media directory is on a read-only mount "
                f"({media_space.mount.target}).",
                hint="FRAMEHALL can play it but cannot import downloads into it.",
            )
        )
    return found


def _check_media_place(media_root: str, data_root: str) -> Finding | None:
    """Refuse a media directory inside a directory FRAMEHALL fills and may delete."""
    for media, root in (
        (posixpath.normpath(media_root), posixpath.normpath(data_root)),
        (os.path.realpath(media_root), os.path.realpath(data_root)),
    ):
        for name in MANAGED_DIRECTORIES:
            managed = posixpath.join(root, name)
            if media == managed or media.startswith(f"{managed}/"):
                return Finding(
                    severity=Severity.ERROR,
                    topic=Topic.STORAGE,
                    message=f"The media directory {media_root} is inside {managed}, which "
                    "FRAMEHALL manages (uninstall --remove-data deletes it).",
                    hint=f"Use {posixpath.join(posixpath.normpath(data_root), 'media')} or a "
                    "directory outside the data directory.",
                )
    return None


def _valid_address(text: str) -> bool:
    return is_ip_address(text) or bool(_HOSTNAME.match(text))


def _check_port(
    found: list[Finding], report: SystemReport, port: int, purpose: str, *, own_ports: bool
) -> None:
    if not 0 < port < 65536:
        found.append(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.NETWORK,
                message=f"Port {port} for {purpose} is not between 1 and 65535.",
            )
        )
        return
    if report.ports is None:
        return
    listeners = [
        item
        for item in report.ports.listeners
        if item.port == port and not (own_ports and item.process in (None, "docker-proxy"))
    ]
    if listeners:
        owners = ", ".join(
            f"{item.process or 'an unknown process'} on {item.address}" for item in listeners
        )
        found.append(
            Finding(
                severity=Severity.ERROR,
                topic=Topic.NETWORK,
                message=f"Port {port} ({purpose}) is in use by {owners}.",
                hint="Choose another port, or put FRAMEHALL behind the existing proxy "
                "(direct mode, advanced installation).",
            )
        )


def _check_network(
    settings: InstallSettings, report: SystemReport, *, own_ports: bool = False
) -> list[Finding]:
    found: list[Finding] = []
    if settings.access is AccessMode.HTTPS:
        if not settings.site_addresses:
            found.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.NETWORK,
                    message="At least one host name or IP address is needed for HTTPS.",
                )
            )
        for address in settings.site_addresses:
            if not _valid_address(address):
                found.append(
                    Finding(
                        severity=Severity.ERROR,
                        topic=Topic.NETWORK,
                        message=f"Not a host name or IP address: {address}",
                    )
                )
        if settings.tls_issuer is TlsIssuer.ACME:
            for address in settings.site_addresses:
                if is_ip_address(address) or address == "localhost" or "." not in address:
                    found.append(
                        Finding(
                            severity=Severity.ERROR,
                            topic=Topic.NETWORK,
                            message=f"A public certificate needs a domain name, not {address}.",
                            hint="Use the internal certificate authority on a local network.",
                        )
                    )
                elif address.lower().rstrip(".").endswith(_PRIVATE_SUFFIXES):
                    found.append(
                        Finding(
                            severity=Severity.ERROR,
                            topic=Topic.NETWORK,
                            message=f"{address} is a local name; public certificate "
                            "authorities do not issue certificates for it.",
                        )
                    )
            if (settings.http_port, settings.https_port) != (80, 443):
                found.append(
                    Finding(
                        severity=Severity.ERROR,
                        topic=Topic.NETWORK,
                        message="A public certificate needs ports 80 and 443.",
                    )
                )
        else:
            found.append(
                Finding(
                    severity=Severity.NOTE,
                    topic=Topic.NETWORK,
                    message="Certificates come from FRAMEHALL's own certificate authority.",
                    hint="Each device trusts its root certificate once; the installer shows "
                    "where to find it.",
                )
            )
            if settings.https_port != 443:
                found.append(
                    Finding(
                        severity=Severity.WARNING,
                        topic=Topic.NETWORK,
                        message=f"HTTPS on port {settings.https_port}: the redirect from "
                        "plain HTTP only works with port 443.",
                    )
                )
        if settings.http_port == settings.https_port:
            found.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.NETWORK,
                    message="The HTTP and HTTPS ports must differ.",
                )
            )
        else:
            _check_port(found, report, settings.http_port, "HTTP", own_ports=own_ports)
            _check_port(found, report, settings.https_port, "HTTPS", own_ports=own_ports)
        if report.caddy is not None and report.caddy.installed:
            found.append(
                Finding(
                    severity=Severity.WARNING,
                    topic=Topic.NETWORK,
                    message="Caddy is installed on this host; FRAMEHALL will not change it.",
                    hint="If it serves other sites, run FRAMEHALL behind it (direct mode).",
                )
            )
    else:
        _check_port(found, report, settings.core_port, "FRAMEHALL", own_ports=own_ports)
        if not _valid_address(settings.core_bind):
            found.append(
                Finding(
                    severity=Severity.ERROR,
                    topic=Topic.NETWORK,
                    message=f"Not an address to listen on: {settings.core_bind}",
                )
            )
        if settings.allow_plain_http:
            found.append(
                Finding(
                    severity=Severity.WARNING,
                    topic=Topic.NETWORK,
                    message="Plain HTTP: passwords and sessions cross the network unencrypted.",
                    hint="Anyone on the same network can read them. Use HTTPS unless you "
                    "accept this risk.",
                )
            )
        elif not settings.trusted_proxies:
            found.append(
                Finding(
                    severity=Severity.WARNING,
                    topic=Topic.NETWORK,
                    message="Direct mode without a reverse proxy and without plain HTTP: "
                    "browsers cannot log in.",
                    hint="Enter your proxy's address, or allow plain HTTP.",
                )
            )
        found.extend(_check_loopback_proxies(settings))
    return found


def _check_loopback_proxies(settings: InstallSettings) -> list[Finding]:
    """A proxy on this server never reaches Core from a loopback address.

    Docker forwards a published port to Core over the frontend network (the
    backend network is internal), so Core sees such a proxy at the frontend
    bridge's address, the first one of FRAMEHALL_FRONTEND_SUBNET.
    """
    loopback = [
        proxy
        for proxy in settings.trusted_proxies
        if (network := _network_or_none(proxy)) is not None and network.is_loopback
    ]
    if not loopback:
        return []
    try:
        bridge = str(next(ipaddress.IPv4Network(private_subnet(settings.frontend_subnet)).hosts()))
    except ValueError:
        bridge = "the first address of the network between Caddy and Core"
    return [
        Finding(
            severity=Severity.WARNING,
            topic=Topic.NETWORK,
            message=f"Core never sees a proxy at {', '.join(loopback)}: Docker forwards "
            f"connections from this server to Core from {bridge}.",
            hint=f"For a reverse proxy on this server, enter {bridge} as its address and "
            "let Core listen on 127.0.0.1, so that other machines cannot go around the proxy.",
        )
    ]


def _network_or_none(text: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    try:
        return ipaddress.ip_network(text.strip(), strict=False)
    except ValueError:
        return None
