from __future__ import annotations

import pytest

from framehall_installer.detect.errors import ParseError
from framehall_installer.detect.hardware import (
    detect_cpu,
    detect_memory,
    parse_cpuinfo,
    parse_meminfo,
)
from tests.helpers import make_host, system_recording

# Hand-written in the format of a Raspberry Pi 4 running a 64-bit kernel.
RASPBERRY_PI_CPUINFO = """\
processor\t: 0
BogoMIPS\t: 108.00
Features\t: fp asimd evtstrm crc32 cpuid
CPU implementer\t: 0x41
CPU architecture: 8
CPU variant\t: 0x0
CPU part\t: 0xd08
CPU revision\t: 3

processor\t: 1
BogoMIPS\t: 108.00
Features\t: fp asimd evtstrm crc32 cpuid
CPU implementer\t: 0x41
CPU architecture: 8
CPU variant\t: 0x0
CPU part\t: 0xd08
CPU revision\t: 3

Hardware\t: BCM2835
Revision\t: c03111
Model\t\t: Raspberry Pi 4 Model B Rev 1.1
"""


def test_recorded_x86_cpuinfo() -> None:
    cpu = parse_cpuinfo(system_recording("debian-13-docker.json")["files"]["/proc/cpuinfo"])
    assert cpu.vendor == "GenuineIntel"
    assert cpu.model is not None
    assert cpu.model.startswith("Intel(R) Xeon(R)")
    assert cpu.logical_cpus == 4
    assert cpu.physical_cores == 4
    assert "avx2" in cpu.flags
    assert "fpu" not in cpu.flags  # only flags that matter for media work


def test_arm_cpuinfo() -> None:
    cpu = parse_cpuinfo(RASPBERRY_PI_CPUINFO)
    assert cpu.model == "Raspberry Pi 4 Model B Rev 1.1"
    assert cpu.vendor == "Arm"
    assert cpu.logical_cpus == 2
    assert cpu.physical_cores is None
    assert cpu.flags == ("asimd",)


def test_cpuinfo_without_processors() -> None:
    with pytest.raises(ParseError):
        parse_cpuinfo("garbage\n")


def test_recorded_meminfo() -> None:
    memory = parse_meminfo(system_recording("debian-12-minimal.json")["files"]["/proc/meminfo"])
    assert memory.total_bytes > 1024**3
    assert memory.available_bytes is not None
    assert 0 < memory.available_bytes <= memory.total_bytes
    assert memory.swap_total_bytes == 0


def test_meminfo_units_and_junk() -> None:
    memory = parse_meminfo("MemTotal:  2048 kB\nHugePages_Total: 0\nbroken line\nX: y kB\n")
    assert memory.total_bytes == 2048 * 1024
    assert memory.available_bytes is None


def test_meminfo_without_total() -> None:
    with pytest.raises(ParseError):
        parse_meminfo("MemFree: 1 kB\n")


def test_unreadable_proc_files() -> None:
    host = make_host(files={"/proc/cpuinfo": None, "/proc/meminfo": None})
    with pytest.raises(ParseError):
        detect_cpu(host)
    with pytest.raises(ParseError):
        detect_memory(host)
