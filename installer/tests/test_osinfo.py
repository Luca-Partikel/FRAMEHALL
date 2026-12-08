from __future__ import annotations

import pytest

from framehall_installer.detect.osinfo import (
    DPKG_ARCH_ARGV,
    UNAME_ARGV,
    SupportLevel,
    assess_support,
    detect_operating_system,
    normalize_architecture,
    parse_os_release,
)
from tests.helpers import make_host, system_recording


@pytest.mark.parametrize(
    ("system", "os_id", "version_id", "codename"),
    [
        ("debian-12-minimal.json", "debian", "12", "bookworm"),
        ("debian-13-docker.json", "debian", "13", "trixie"),
        ("ubuntu-22.04-minimal.json", "ubuntu", "22.04", "jammy"),
        ("ubuntu-24.04-minimal.json", "ubuntu", "24.04", "noble"),
    ],
)
def test_parse_recorded_os_release(system: str, os_id: str, version_id: str, codename: str) -> None:
    text = system_recording(system)["files"]["/etc/os-release"]
    values = parse_os_release(text)
    assert values["ID"] == os_id
    assert values["VERSION_ID"] == version_id
    assert values["VERSION_CODENAME"] == codename


def test_parse_os_release_quoting_and_junk() -> None:
    text = (
        "# comment\n"
        'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\n'
        "NAME='Single Quoted'\n"
        "ID=debian\n"
        'BROKEN="unbalanced\n'
        "lowercase=ignored\n"
        "no equals sign\n"
        'ESCAPED="a \\"quoted\\" word"\n'
    )
    values = parse_os_release(text)
    assert values == {
        "PRETTY_NAME": "Debian GNU/Linux 13 (trixie)",
        "NAME": "Single Quoted",
        "ID": "debian",
        "ESCAPED": 'a "quoted" word',
    }


@pytest.mark.parametrize(
    ("machine", "arch"),
    [
        ("x86_64", "amd64"),
        ("aarch64", "arm64"),
        ("armv7l", "armhf"),
        ("mips", "mips"),
        (None, None),
    ],
)
def test_normalize_architecture(machine: str | None, arch: str | None) -> None:
    assert normalize_architecture(machine) == arch


@pytest.mark.parametrize(
    ("os_id", "version", "like", "arch", "level"),
    [
        ("debian", "13", (), "amd64", SupportLevel.SUPPORTED),
        ("debian", "12", (), "arm64", SupportLevel.SUPPORTED),
        ("debian", "11", (), "amd64", SupportLevel.UNSUPPORTED),
        ("debian", "14", (), "amd64", SupportLevel.BEST_EFFORT),
        ("debian", None, (), "amd64", SupportLevel.BEST_EFFORT),
        ("debian", "13", (), "armhf", SupportLevel.UNSUPPORTED),
        ("debian", "13", (), None, SupportLevel.UNSUPPORTED),
        ("ubuntu", "24.04", ("debian",), "amd64", SupportLevel.BEST_EFFORT),
        ("ubuntu", "22.04", ("debian",), "amd64", SupportLevel.BEST_EFFORT),
        ("ubuntu", "20.04", ("debian",), "amd64", SupportLevel.UNSUPPORTED),
        ("ubuntu", "25.10", ("debian",), "amd64", SupportLevel.UNSUPPORTED),
        ("linuxmint", "22", ("ubuntu", "debian"), "amd64", SupportLevel.BEST_EFFORT),
        ("fedora", "43", (), "amd64", SupportLevel.UNSUPPORTED),
    ],
)
def test_support_policy(
    os_id: str, version: str | None, like: tuple[str, ...], arch: str | None, level: SupportLevel
) -> None:
    assert assess_support(os_id, version, like, arch)[0] is level


def test_userland_architecture_wins_over_kernel() -> None:
    # Hand-written: a Raspberry Pi with a 64-bit kernel and a 32-bit userland.
    host = make_host(
        files={"/etc/os-release": "ID=raspbian\nID_LIKE=debian\nVERSION_ID=12\n"},
        commands={
            UNAME_ARGV: (0, "Linux 6.6.51+rpt-rpi-v8 aarch64\n", ""),
            DPKG_ARCH_ARGV: (0, "armhf\n", ""),
        },
    )
    system = detect_operating_system(host)
    assert system.machine == "aarch64"
    assert system.architecture == "armhf"
    assert system.support is SupportLevel.UNSUPPORTED


def test_falls_back_to_kernel_architecture_without_dpkg() -> None:
    host = make_host(
        files={"/usr/lib/os-release": "ID=debian\nVERSION_ID=13\n"},
        commands={UNAME_ARGV: (0, "Linux 6.12.0 aarch64\n", ""), DPKG_ARCH_ARGV: None},
        exists={"/run/systemd/system": True},
    )
    system = detect_operating_system(host)
    assert system.architecture == "arm64"
    assert system.support is SupportLevel.SUPPORTED
    assert system.init_system == "systemd"
    assert system.container is None


def test_reads_the_active_security_modules() -> None:
    files: dict[str, str | None] = {
        "/etc/os-release": "ID=debian\nVERSION_ID=12\n",
        "/sys/kernel/security/lsm": "lockdown,capability,landlock,yama,apparmor\n",
    }
    system = detect_operating_system(make_host(files=files))
    assert system.security_modules == ("lockdown", "capability", "landlock", "yama", "apparmor")
    files["/sys/kernel/security/lsm"] = ""
    assert detect_operating_system(make_host(files=files)).security_modules == ()
    del files["/sys/kernel/security/lsm"]
    assert detect_operating_system(make_host(files=files)).security_modules is None
