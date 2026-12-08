from __future__ import annotations

import json

from framehall_installer.detect import collect_system_report, format_report, to_jsonable
from framehall_installer.detect.host import ReplayHost
from framehall_installer.detect.osinfo import SupportLevel
from framehall_installer.detect.storage import LSBLK_ARGV
from tests.helpers import system_recording

EXPECTED = {
    "debian-12-docker.json": ("debian", "12", SupportLevel.SUPPORTED, "running"),
    "debian-12-minimal.json": ("debian", "12", SupportLevel.SUPPORTED, "not_installed"),
    "debian-13-docker.json": ("debian", "13", SupportLevel.SUPPORTED, "running"),
    "ubuntu-22.04-minimal.json": ("ubuntu", "22.04", SupportLevel.BEST_EFFORT, "not_installed"),
    "ubuntu-24.04-minimal.json": ("ubuntu", "24.04", SupportLevel.BEST_EFFORT, "not_installed"),
}


def test_every_recorded_system(system_name: str) -> None:
    host = ReplayHost(system_recording(system_name))
    report = collect_system_report(host)

    # The recording answers every question the detection asks.
    assert host.misses == []
    assert report.errors == ()

    os_id, version, support, docker_state = EXPECTED[system_name]
    assert report.operating_system is not None
    assert report.operating_system.id == os_id
    assert report.operating_system.version_id == version
    assert report.operating_system.support is support
    assert report.operating_system.architecture == "amd64"
    assert report.operating_system.container == "docker"
    assert report.running_as_root
    assert report.cpu is not None
    assert report.cpu.logical_cpus > 0
    assert report.memory is not None
    assert report.block_devices
    assert report.data_root_space is not None
    assert report.data_root_space.usage.free_bytes > 0
    assert report.network is not None
    assert report.network.lan_addresses
    assert report.ports is not None
    assert report.ports.conflicts == ()
    assert report.docker is not None
    assert report.docker.state.value == docker_state
    assert report.existing_installation is not None
    assert not report.existing_installation.found

    data = json.loads(json.dumps(to_jsonable(report)))
    assert data["operating_system"]["support"] == support.value
    assert "lan_addresses" in data["network"]
    assert format_report(report).startswith("System:")


def test_unreadable_section_is_reported_not_fatal() -> None:
    recording = system_recording("debian-13-docker.json")
    for entry in recording["commands"]:
        if tuple(entry["argv"]) == LSBLK_ARGV:
            entry["result"] = {"returncode": 0, "stdout": "not json", "stderr": ""}
    report = collect_system_report(ReplayHost(recording))
    assert [error.section for error in report.errors] == ["block_devices"]
    assert report.block_devices == ()
    assert report.operating_system is not None
    assert "Error:       block_devices:" in format_report(report)


def test_not_root_is_noted() -> None:
    recording = system_recording("debian-12-minimal.json")
    recording["effective_uid"] = 1000
    report = collect_system_report(ReplayHost(recording))
    assert not report.running_as_root
    assert "not running as root" in format_report(report)
