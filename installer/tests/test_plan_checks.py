from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from framehall_installer.detect.docker import DockerState
from framehall_installer.detect.host import DiskUsage
from framehall_installer.detect.installation import ContainerSummary, ExistingInstallation
from framehall_installer.detect.network import Address, Interface
from framehall_installer.detect.osinfo import SupportLevel
from framehall_installer.detect.ports import Listener, PortsInfo
from framehall_installer.detect.report import SectionError, SystemReport
from framehall_installer.detect.services import CaddyInfo
from framehall_installer.detect.storage import Mount, PathSpace
from framehall_installer.detect.versions import Version
from framehall_installer.plan.checks import (
    GIB,
    Finding,
    Severity,
    Topic,
    check_settings,
    check_system,
    has_errors,
)
from framehall_installer.plan.settings import (
    AccessMode,
    InstallMode,
    InstallSettings,
    TlsIssuer,
)
from tests.tui_support import fixture_report


@pytest.fixture
def report() -> SystemReport:
    return fixture_report("debian-12-docker.json")[0]


def _mount(target: str = "/srv", fstype: str = "ext4", options: tuple[str, ...] = ("rw",)) -> Mount:
    return Mount(
        target=target,
        source="/dev/sda1",
        fstype=fstype,
        options=options,
        size_bytes=None,
        available_bytes=None,
        used_bytes=None,
    )


def _space(
    path: str, free_gib: float = 100, mount: Mount | None = None, measured_at: str = ""
) -> PathSpace:
    free = int(free_gib * GIB)
    return PathSpace(
        path=path,
        measured_at=measured_at or path,
        usage=DiskUsage(total_bytes=free * 2, used_bytes=free, free_bytes=free),
        mount=mount if mount is not None else _mount(),
    )


def _messages(findings: tuple[Finding, ...], severity: Severity | None = None) -> list[str]:
    return [f.message for f in findings if severity is None or f.severity is severity]


def _settings(**changes: object) -> InstallSettings:
    return replace(InstallSettings(mode=InstallMode.ADVANCED), **changes)  # type: ignore[arg-type]


# --- system ---------------------------------------------------------------------------


def test_recorded_debian_12_only_warns_about_the_container(report: SystemReport) -> None:
    findings = check_system(report)
    assert _messages(findings) == ["The installer runs inside a container (docker)."]
    assert not has_errors(findings)


LANDLOCK = (
    "The kernel has no Landlock, which profile pictures need: FRAMEHALL refuses picture "
    "uploads on it."
)


@pytest.mark.parametrize(
    ("modules", "warned"),
    [
        (("lockdown", "capability", "landlock", "yama", "apparmor"), False),
        (("capability", "yama", "apparmor"), True),
        ((), True),
        # Not readable (no securityfs): nothing is claimed.
        (None, False),
    ],
)
def test_a_kernel_without_landlock_is_a_warning(
    report: SystemReport, modules: tuple[str, ...] | None, warned: bool
) -> None:
    # Core decodes profile pictures only in a child locked with Landlock (AV-1).
    assert report.operating_system is not None
    system = replace(report.operating_system, security_modules=modules)
    findings = check_system(replace(report, operating_system=system))
    assert (LANDLOCK in _messages(findings, Severity.WARNING)) is warned
    assert not has_errors(findings)


def test_not_root_is_an_error(report: SystemReport) -> None:
    findings = check_system(replace(report, running_as_root=False))
    assert "The installer is not running as root." in _messages(findings, Severity.ERROR)


@pytest.mark.parametrize(
    ("support", "severity"),
    [(SupportLevel.UNSUPPORTED, Severity.ERROR), (SupportLevel.BEST_EFFORT, Severity.WARNING)],
)
def test_support_level(report: SystemReport, support: SupportLevel, severity: Severity) -> None:
    assert report.operating_system is not None
    system = replace(report.operating_system, support=support, support_reason="reason")
    findings = check_system(replace(report, operating_system=system))
    assert any(f.severity is severity and "reason" in f.message for f in findings)


@pytest.mark.parametrize(
    ("total_gib", "severity"), [(0.5, Severity.ERROR), (1.5, Severity.WARNING), (4, None)]
)
def test_memory(report: SystemReport, total_gib: float, severity: Severity | None) -> None:
    assert report.memory is not None
    memory = replace(report.memory, total_bytes=int(total_gib * GIB))
    found = [f for f in check_system(replace(report, memory=memory)) if "memory" in f.message]
    assert [f.severity for f in found] == ([] if severity is None else [severity])


def test_missing_docker_is_a_note_and_a_plan_step(report: SystemReport) -> None:
    minimal = fixture_report("debian-12-minimal.json")[0]
    findings = [f for f in check_system(minimal) if f.topic is Topic.DOCKER]
    assert [(f.severity, f.message) for f in findings] == [
        (Severity.NOTE, "Docker is not installed.")
    ]


def test_unreachable_docker_is_an_error(report: SystemReport) -> None:
    assert report.docker is not None
    docker = replace(
        report.docker,
        state=DockerState.DAEMON_UNREACHABLE,
        problems=("the Docker daemon is not reachable (socket missing)",),
    )
    findings = check_system(replace(report, docker=docker))
    assert "The Docker daemon is not reachable (socket missing)." in _messages(
        findings, Severity.ERROR
    )


def test_rootless_docker_is_an_error(report: SystemReport) -> None:
    assert report.docker is not None
    findings = check_system(replace(report, docker=replace(report.docker, rootless=True)))
    assert "Rootless Docker is not supported." in _messages(findings, Severity.ERROR)


@pytest.mark.parametrize(
    ("version", "source", "refused"),
    [
        (Version(26, 1, 5), "distribution", True),  # Debian 13's docker.io
        (Version(27, 5, 1), "docker-repository", True),
        (Version(28, 0, 0), "docker-repository", False),
        (Version(29, 9, 3), "distribution", False),
    ],
)
def test_docker_engine_28_is_required_for_isolated_internal_networks(
    report: SystemReport, version: Version, source: str, refused: bool
) -> None:
    assert report.docker is not None
    problems = (f"Docker Engine {version} is older than 28.0.0",) if refused else ()
    docker = replace(report.docker, server_version=version, source=source, problems=problems)
    findings = [f for f in check_system(replace(report, docker=docker)) if f.topic is Topic.DOCKER]
    if not refused:
        assert findings == []
        return
    (finding,) = findings
    assert finding.severity is Severity.ERROR
    assert finding.message == f"Docker Engine {version} is older than 28.0.0."
    assert "Docker Engine 28.0 or later" in finding.hint
    if source == "distribution":
        assert "apt remove docker.io" in finding.hint
        assert "Docker's APT repository" in finding.hint
    else:
        assert "https://docs.docker.com/engine/install/" in finding.hint


def test_existing_installation_blocks_a_new_one(report: SystemReport) -> None:
    existing = ExistingInstallation(
        data_root="/srv/framehall",
        data_root_exists=True,
        directories=("database",),
        containers=(),
        volumes=(),
    )
    findings = check_system(replace(report, existing_installation=existing))
    assert any("already installed" in m for m in _messages(findings, Severity.ERROR))
    errors = [finding for finding in findings if finding.severity is Severity.ERROR]
    assert any("--reuse-data" in finding.hint for finding in errors)


def test_kept_data_can_be_reused_once_the_containers_are_gone(report: SystemReport) -> None:
    existing = ExistingInstallation(
        data_root="/srv/framehall",
        data_root_exists=True,
        directories=("database", "config", "backups"),
        containers=(),
        volumes=(),
    )
    findings = check_system(replace(report, existing_installation=existing), reuse_data=True)
    assert _messages(findings, Severity.ERROR) == []
    assert "Continuing with the data in /srv/framehall." in _messages(findings, Severity.NOTE)
    running = replace(
        existing,
        containers=(ContainerSummary(name="framehall-core-1", image="x", state="running"),),
    )
    findings = check_system(replace(report, existing_installation=running), reuse_data=True)
    assert any("containers still exist" in m for m in _messages(findings, Severity.ERROR))


def test_unreadable_sections_are_warnings(report: SystemReport) -> None:
    errors = (SectionError(section="block_devices", message="lsblk failed"),)
    findings = check_system(replace(report, errors=errors))
    assert "Could not read block devices: lsblk failed" in _messages(findings, Severity.WARNING)


# --- storage ------------------------------------------------------------------------


def _storage(
    settings: InstallSettings, report: SystemReport, **spaces: PathSpace | None
) -> list[Finding]:
    def measure(path: str) -> PathSpace | None:
        return spaces.get(path.strip("/").replace("/", "_"), _space(path))

    return [f for f in check_settings(settings, report, measure) if f.topic is Topic.STORAGE]


@pytest.mark.parametrize(
    "path", ["srv/framehall", "", "/", "/etc/framehall", "/usr", "/var/lib/docker/x"]
)
def test_data_root_must_be_absolute_and_outside_the_system(report: SystemReport, path: str) -> None:
    findings = _storage(_settings(data_root=path), report)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    ("free_gib", "severity"), [(2, Severity.ERROR), (10, Severity.WARNING), (50, None)]
)
def test_free_space(report: SystemReport, free_gib: float, severity: Severity | None) -> None:
    findings = _storage(_settings(), report, srv_framehall=_space("/srv/framehall", free_gib))
    assert [f.severity for f in findings] == ([] if severity is None else [severity])


@pytest.mark.parametrize(
    ("mount", "fragment"),
    [
        (_mount(options=("ro",)), "mounted read-only"),
        (_mount(fstype="nfs4"), "network filesystem"),
        (_mount(fstype="exfat"), "no Unix permissions"),
    ],
)
def test_unsuitable_filesystems(report: SystemReport, mount: Mount, fragment: str) -> None:
    findings = _storage(_settings(), report, srv_framehall=_space("/srv/framehall", mount=mount))
    assert any(f.severity is Severity.ERROR and fragment in f.message for f in findings)


def test_media_directory_must_exist(report: SystemReport) -> None:
    settings = _settings(media_root="/mnt/nas/media")
    missing = _space("/mnt/nas/media", measured_at="/mnt")
    findings = _storage(settings, report, mnt_nas_media=missing)
    assert _messages(tuple(findings), Severity.ERROR) == [
        "The media directory /mnt/nas/media does not exist."
    ]


@pytest.mark.parametrize(
    "media", ["/srv/framehall/cache", "/srv/framehall/metadata/library", "/srv/framehall/logs/"]
)
def test_media_inside_a_directory_framehall_manages_is_refused(
    report: SystemReport, media: str
) -> None:
    findings = _storage(_settings(media_root=media), report)
    errors = [f for f in findings if f.severity is Severity.ERROR]
    assert len(errors) == 1
    assert "which FRAMEHALL manages (uninstall --remove-data deletes it)" in errors[0].message
    assert errors[0].hint is not None
    assert "/srv/framehall/media" in errors[0].hint


@pytest.mark.parametrize("media", ["/srv/framehall/media", "/srv/framehall/downloads/x", "/mnt/a"])
def test_media_in_its_own_place_is_fine(report: SystemReport, media: str) -> None:
    findings = _storage(_settings(media_root=media), report)
    assert _messages(tuple(findings), Severity.ERROR) == []


def test_media_reached_through_a_link_into_a_managed_directory_is_refused(
    report: SystemReport, tmp_path: Path
) -> None:
    root = tmp_path / "framehall"
    (root / "transcode" / "films").mkdir(parents=True)
    (tmp_path / "films").symlink_to(root / "transcode" / "films")
    settings = _settings(data_root=str(root), media_root=str(tmp_path / "films"))
    findings = check_settings(settings, report, lambda path: _space(path))
    assert any(
        f.severity is Severity.ERROR and "transcode, which FRAMEHALL manages" in f.message
        for f in findings
    )


def test_read_only_media_is_fine_but_noted(report: SystemReport) -> None:
    settings = _settings(media_root="/mnt/nas/media")
    space = _space("/mnt/nas/media", mount=_mount("/mnt/nas", "nfs4", ("ro",)))
    findings = _storage(settings, report, mnt_nas_media=space)
    assert [f.severity for f in findings] == [Severity.NOTE]


# --- network ----------------------------------------------------------------------------


def _network(settings: InstallSettings, report: SystemReport) -> tuple[Finding, ...]:
    found = check_settings(settings, report, lambda path: _space(path))
    return tuple(f for f in found if f.topic is Topic.NETWORK)


def test_default_https_has_only_the_certificate_note(report: SystemReport) -> None:
    findings = _network(_settings(site_addresses=("framehall.lan", "192.168.1.20")), report)
    assert [f.severity for f in findings] == [Severity.NOTE]


def test_invalid_and_missing_addresses(report: SystemReport) -> None:
    assert "Not a host name or IP address: bad name" in _messages(
        _network(_settings(site_addresses=("bad name",)), report), Severity.ERROR
    )
    assert has_errors(_network(_settings(site_addresses=()), report))


@pytest.mark.parametrize(
    "address", ["192.168.1.20", "localhost", "framehall", "framehall.lan", "media.local"]
)
def test_public_certificates_need_a_public_domain(report: SystemReport, address: str) -> None:
    settings = _settings(site_addresses=(address,), tls_issuer=TlsIssuer.ACME)
    assert has_errors(_network(settings, report))


def test_public_certificate_for_a_domain(report: SystemReport) -> None:
    settings = _settings(site_addresses=("media.example.org",), tls_issuer=TlsIssuer.ACME)
    assert _network(settings, report) == ()


def test_public_certificates_need_ports_80_and_443(report: SystemReport) -> None:
    settings = _settings(
        site_addresses=("media.example.org",), tls_issuer=TlsIssuer.ACME, https_port=8443
    )
    assert "A public certificate needs ports 80 and 443." in _messages(
        _network(settings, report), Severity.ERROR
    )


def test_busy_port_names_its_owner(report: SystemReport) -> None:
    listener = Listener(address="0.0.0.0", port=443, process="nginx", pid=7)  # noqa: S104
    ports = PortsInfo(listeners=(listener,), conflicts=(), source="ss")
    findings = _network(_settings(), replace(report, ports=ports))
    assert "Port 443 (HTTPS) is in use by nginx on 0.0.0.0." in _messages(findings, Severity.ERROR)


def test_equal_ports_and_out_of_range(report: SystemReport) -> None:
    assert has_errors(_network(_settings(http_port=443, https_port=443), report))
    assert has_errors(_network(_settings(https_port=70000), report))


def test_installed_caddy_is_left_alone(report: SystemReport) -> None:
    caddy = CaddyInfo(installed=True, version=None, caddyfile_present=True)
    findings = _network(_settings(), replace(report, caddy=caddy))
    assert any(
        "Caddy is installed on this host" in m for m in _messages(findings, Severity.WARNING)
    )


def test_direct_mode_needs_a_proxy_or_the_plain_http_opt_in(report: SystemReport) -> None:
    direct = _settings(access=AccessMode.DIRECT)
    assert any("browsers cannot log in" in m for m in _messages(_network(direct, report)))
    with_proxy = replace(direct, trusted_proxies=("192.168.1.2",))
    assert _network(with_proxy, report) == ()
    plain = replace(direct, allow_plain_http=True)
    assert any("unencrypted" in m for m in _messages(_network(plain, report), Severity.WARNING))


@pytest.mark.parametrize(
    ("proxies", "frontend", "named", "bridge"),
    [
        (("127.0.0.1",), "10.217.37.0/28", "127.0.0.1", "10.217.37.1"),
        (
            ("192.168.1.2", "127.0.0.0/8", "::1"),
            "10.217.37.0/28",
            "127.0.0.0/8, ::1",
            "10.217.37.1",
        ),
        (("127.0.0.1/32",), "192.168.250.16/28", "127.0.0.1/32", "192.168.250.17"),
    ],
)
def test_a_proxy_on_loopback_gets_the_bridge_address(
    report: SystemReport, proxies: tuple[str, ...], frontend: str, named: str, bridge: str
) -> None:
    # Verified with Docker 29: the backend network is internal, so a published
    # port reaches Core over the frontend network, from its bridge address.
    settings = _settings(
        access=AccessMode.DIRECT, trusted_proxies=proxies, frontend_subnet=frontend
    )
    (finding,) = [f for f in _network(settings, report) if "never sees" in f.message]
    assert finding.severity is Severity.WARNING
    assert finding.message == (
        f"Core never sees a proxy at {named}: Docker forwards connections from this server "
        f"to Core from {bridge}."
    )
    assert finding.hint == (
        f"For a reverse proxy on this server, enter {bridge} as its address and let Core "
        "listen on 127.0.0.1, so that other machines cannot go around the proxy."
    )


@pytest.mark.parametrize("proxies", [("10.217.37.1",), ("192.168.1.2", "fd00::1"), ("not one",)])
def test_other_proxy_addresses_get_no_loopback_warning(
    report: SystemReport, proxies: tuple[str, ...]
) -> None:
    settings = _settings(access=AccessMode.DIRECT, trusted_proxies=proxies)
    assert not [f for f in _network(settings, report) if "never sees" in f.message]


def test_the_loopback_warning_is_for_direct_mode_only(report: SystemReport) -> None:
    settings = _settings(trusted_proxies=("127.0.0.1",))
    assert not [f for f in _network(settings, report) if "never sees" in f.message]


def test_direct_mode_checks_its_port_and_address(report: SystemReport) -> None:
    settings = _settings(access=AccessMode.DIRECT, core_bind="not an address", core_port=0)
    errors = _messages(_network(settings, report), Severity.ERROR)
    assert "Not an address to listen on: not an address" in errors
    assert any("Port 0" in m for m in errors)


def test_media_directory_is_checked_even_when_space_is_unknown(report: SystemReport) -> None:
    settings = _settings(media_root="relative/media")
    findings = check_settings(settings, report, lambda path: None)
    assert "The media directory must be an absolute path: relative/media" in _messages(
        findings, Severity.ERROR
    )


# --- FRAMEHALL's own networks: Caddy to Core, downloader to gateway --------------------------

FRONTEND = "The network between Caddy and Core"
DOWNLOADER = "The downloader's network"


def _with_interface(report: SystemReport, name: str, address: str, prefix: int) -> SystemReport:
    assert report.network is not None
    interface = Interface(
        name=name,
        state="up",
        mac=None,
        kind="ethernet",
        addresses=(Address(address=address, prefix_length=prefix, family="ipv4", kind="private"),),
    )
    network = replace(report.network, interfaces=(*report.network.interfaces, interface))
    return replace(report, network=network)


def test_the_default_subnets_are_free_on_the_recorded_system(report: SystemReport) -> None:
    findings = _network(_settings(), report)
    assert not [f for f in findings if FRONTEND in f.message or DOWNLOADER in f.message]


@pytest.mark.parametrize(
    ("field", "label"), [("frontend_subnet", FRONTEND), ("gateway_subnet", DOWNLOADER)]
)
@pytest.mark.parametrize(
    ("subnet", "fragment"),
    [
        ("10.217.40.1/28", "is an address in 10.217.40.0/28"),
        ("10.217.40.0", "has no prefix length"),
        ("10.0.0.0/8", "is not from /16 to /29"),
        ("8.8.8.0/28", "is not in 10.0.0.0/8"),
        ("my network", "is not an IPv4 network"),
    ],
)
def test_a_wrong_subnet_is_an_error(
    report: SystemReport, field: str, label: str, subnet: str, fragment: str
) -> None:
    errors = _messages(_network(_settings(**{field: subnet}), report), Severity.ERROR)
    assert any(message.startswith(f"{label}: ") and fragment in message for message in errors), (
        errors
    )


@pytest.mark.parametrize(
    ("address", "prefix", "clash"),
    [
        ("10.217.38.9", 29, "10.217.38.8/29"),  # a smaller network inside it
        ("10.217.38.1", 28, None),  # its own bridge, on a second run
        ("10.217.39.1", 28, None),  # next door
        ("192.168.1.20", 24, None),
    ],
)
def test_a_gateway_subnet_in_use_on_the_server_is_an_error(
    report: SystemReport, address: str, prefix: int, clash: str | None
) -> None:
    changed = _with_interface(report, "enp3s0", address, prefix)
    errors = _messages(_network(_settings(), changed), Severity.ERROR)
    clashes = [message for message in errors if "overlaps" in message]
    expected = [f"{DOWNLOADER} 10.217.38.0/28 overlaps {clash} on enp3s0."]
    assert clashes == (expected if clash else []), errors


@pytest.mark.parametrize(
    ("address", "prefix", "clash"),
    [
        ("10.217.37.3", 30, "10.217.37.0/30"),
        ("10.217.37.1", 28, None),  # its own bridge, on a second run
        ("10.217.36.1", 28, None),
    ],
)
def test_a_frontend_subnet_in_use_on_the_server_is_an_error(
    report: SystemReport, address: str, prefix: int, clash: str | None
) -> None:
    changed = _with_interface(report, "enp3s0", address, prefix)
    errors = _messages(_network(_settings(), changed), Severity.ERROR)
    clashes = [message for message in errors if "overlaps" in message]
    expected = [f"{FRONTEND} 10.217.37.0/28 overlaps {clash} on enp3s0."]
    assert clashes == (expected if clash else []), errors


def test_a_lan_holding_both_subnets_clashes_with_both(report: SystemReport) -> None:
    changed = _with_interface(report, "enp3s0", "10.217.0.5", 16)
    errors = _messages(_network(_settings(), changed), Severity.ERROR)
    assert [message for message in errors if "overlaps" in message] == [
        f"{FRONTEND} 10.217.37.0/28 overlaps 10.217.0.0/16 on enp3s0.",
        f"{DOWNLOADER} 10.217.38.0/28 overlaps 10.217.0.0/16 on enp3s0.",
    ]


def test_other_subnets_avoid_the_clash(report: SystemReport) -> None:
    changed = _with_interface(report, "enp3s0", "10.217.0.5", 16)
    settings = _settings(frontend_subnet="10.218.37.0/28", gateway_subnet="10.218.38.0/28")
    assert not has_errors(_network(settings, changed))


@pytest.mark.parametrize(
    ("frontend", "gateway"),
    [
        ("10.217.38.0/28", "10.217.38.0/28"),
        ("10.217.0.0/16", "10.217.38.0/28"),
        ("10.217.38.0/28", "10.217.38.8/29"),
    ],
)
def test_the_two_subnets_must_not_overlap(
    report: SystemReport, frontend: str, gateway: str
) -> None:
    settings = _settings(frontend_subnet=frontend, gateway_subnet=gateway)
    errors = _messages(_network(settings, report), Severity.ERROR)
    assert f"{FRONTEND} {frontend} overlaps the downloader's network {gateway}." in errors, errors


def test_the_hint_names_both_options(report: SystemReport) -> None:
    findings = _network(_settings(frontend_subnet="8.8.8.0/28"), report)
    hints = [f.hint for f in findings if f.message.startswith(FRONTEND)]
    assert hints, findings
    assert "--frontend-subnet" in (hints[0] or "")
    assert "--gateway-subnet" in (hints[0] or "")
