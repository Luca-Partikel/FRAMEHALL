"""Operating system, architecture, init system and virtualization."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from enum import StrEnum

from framehall_installer.detect.host import Host

OS_RELEASE_PATHS = ("/etc/os-release", "/usr/lib/os-release")
UNAME_ARGV = ("uname", "-srm")
DPKG_ARCH_ARGV = ("dpkg", "--print-architecture")
DETECT_VM_ARGV = ("systemd-detect-virt", "--vm")
DETECT_CONTAINER_ARGV = ("systemd-detect-virt", "--container")
SECURITY_MODULES_PATH = "/sys/kernel/security/lsm"

# Kernel machine names (uname -m) to Debian architecture names.
_MACHINE_TO_ARCH = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "armhf",
    "armv6l": "armel",
    "i686": "i386",
    "i386": "i386",
    "riscv64": "riscv64",
    "ppc64le": "ppc64el",
    "s390x": "s390x",
}

# FRAMEHALL images are built for these (ADR-0014).
SUPPORTED_ARCHITECTURES = ("amd64", "arm64")


class SupportLevel(StrEnum):
    SUPPORTED = "supported"
    BEST_EFFORT = "best_effort"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True, kw_only=True)
class OperatingSystem:
    id: str | None
    id_like: tuple[str, ...]
    name: str | None
    pretty_name: str | None
    version_id: str | None
    version_codename: str | None
    kernel_release: str | None
    machine: str | None
    architecture: str | None
    support: SupportLevel
    support_reason: str
    init_system: str | None
    virtualization: str | None
    container: str | None
    # The kernel's active security modules (/sys/kernel/security/lsm), or
    # None when they cannot be read.
    security_modules: tuple[str, ...] | None = None


def parse_os_release(text: str) -> dict[str, str]:
    """Parse os-release(5): shell-style ``KEY=value`` lines, values optionally quoted."""
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw_value = line.partition("=")
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            continue
        try:
            parts = shlex.split(raw_value, posix=True)
        except ValueError:
            continue  # unbalanced quotes: skip the line, as systemd does
        values[key] = " ".join(parts)
    return values


def normalize_architecture(machine: str | None) -> str | None:
    """Debian architecture name for a kernel machine name."""
    if not machine:
        return None
    return _MACHINE_TO_ARCH.get(machine.strip(), machine.strip())


def assess_support(
    os_id: str | None,
    version_id: str | None,
    id_like: tuple[str, ...],
    architecture: str | None,
) -> tuple[SupportLevel, str]:
    """Support policy: Debian 12 and 13 supported, Ubuntu LTS and Debian derivatives best effort."""
    if architecture is None:
        return SupportLevel.UNSUPPORTED, "the CPU architecture could not be determined"
    if architecture not in SUPPORTED_ARCHITECTURES:
        return (
            SupportLevel.UNSUPPORTED,
            f"architecture {architecture} is not supported; FRAMEHALL runs on amd64 and arm64",
        )
    if os_id == "debian":
        if version_id in ("12", "13"):
            return SupportLevel.SUPPORTED, f"Debian {version_id} is supported"
        if version_id is None:
            return SupportLevel.BEST_EFFORT, "Debian testing or unstable is not tested"
        try:
            major = int(version_id)
        except ValueError:
            return SupportLevel.BEST_EFFORT, f"Debian {version_id} is not tested"
        if major < 12:
            return SupportLevel.UNSUPPORTED, f"Debian {version_id} is too old; use Debian 12 or 13"
        return SupportLevel.BEST_EFFORT, f"Debian {version_id} is newer than the tested releases"
    if os_id == "ubuntu":
        match = re.fullmatch(r"(\d+)\.(\d+)", version_id or "")
        if match and match.group(2) == "04" and int(match.group(1)) % 2 == 0:
            if int(match.group(1)) >= 22:
                return SupportLevel.BEST_EFFORT, f"Ubuntu {version_id} LTS works but is not tested"
            return SupportLevel.UNSUPPORTED, f"Ubuntu {version_id} is too old"
        return SupportLevel.UNSUPPORTED, "only Ubuntu LTS releases are considered"
    if "debian" in id_like or "ubuntu" in id_like:
        name = os_id or "this system"
        return SupportLevel.BEST_EFFORT, f"{name} is a Debian derivative and is not tested"
    return SupportLevel.UNSUPPORTED, "FRAMEHALL supports Debian; other distributions are untested"


def _first_line(text: str | None) -> str | None:
    if text is None:
        return None
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return None


def _detect_container(host: Host) -> str | None:
    result = host.run(DETECT_CONTAINER_ARGV)
    if result is not None:
        value = _first_line(result.stdout)
        if value and value != "none":
            return value
    if host.exists("/.dockerenv"):
        return "docker"
    if host.exists("/run/.containerenv"):
        return "podman"
    return None


def _detect_vm(host: Host) -> str | None:
    result = host.run(DETECT_VM_ARGV)
    if result is None:
        return None
    value = _first_line(result.stdout)
    return None if value in (None, "none") else value


def detect_operating_system(host: Host) -> OperatingSystem:
    release: dict[str, str] = {}
    for path in OS_RELEASE_PATHS:
        text = host.read_text(path)
        if text is not None:
            release = parse_os_release(text)
            break

    kernel_release = machine = None
    uname = host.run(UNAME_ARGV)
    if uname is not None and uname.ok:
        fields = uname.stdout.split()
        if len(fields) >= 3:
            kernel_release, machine = fields[1], fields[-1]

    # The userland architecture decides which packages and images run; it can
    # differ from the kernel's (a 64-bit kernel with a 32-bit userland).
    architecture = None
    dpkg_arch = host.run(DPKG_ARCH_ARGV)
    if dpkg_arch is not None and dpkg_arch.ok:
        architecture = _first_line(dpkg_arch.stdout)
    if architecture is None:
        architecture = normalize_architecture(machine)

    os_id = release.get("ID")
    version_id = release.get("VERSION_ID")
    id_like = tuple(release.get("ID_LIKE", "").split())
    support, reason = assess_support(os_id, version_id, id_like, architecture)

    return OperatingSystem(
        id=os_id,
        id_like=id_like,
        name=release.get("NAME"),
        pretty_name=release.get("PRETTY_NAME"),
        version_id=version_id,
        version_codename=release.get("VERSION_CODENAME"),
        kernel_release=kernel_release,
        machine=machine,
        architecture=architecture,
        support=support,
        support_reason=reason,
        init_system="systemd" if host.exists("/run/systemd/system") else None,
        virtualization=_detect_vm(host),
        container=_detect_container(host),
        security_modules=_security_modules(host),
    )


def _security_modules(host: Host) -> tuple[str, ...] | None:
    text = host.read_text(SECURITY_MODULES_PATH)
    if text is None:
        return None
    return tuple(name for name in (part.strip() for part in text.split(",")) if name)
