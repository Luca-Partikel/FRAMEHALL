"""CPU and memory."""

from __future__ import annotations

from dataclasses import dataclass

from framehall_installer.detect.errors import ParseError
from framehall_installer.detect.host import Host

CPUINFO_PATH = "/proc/cpuinfo"
MEMINFO_PATH = "/proc/meminfo"

# Flags that matter for media work (software transcoding speed, crypto).
INTERESTING_CPU_FLAGS = frozenset(
    {"sse4_2", "avx", "avx2", "avx512f", "aes", "sha_ni", "asimd", "sve", "sha2"}
)

# ARM "CPU implementer" codes (Arm Architecture Reference Manual, MIDR_EL1).
_ARM_IMPLEMENTERS = {
    "0x41": "Arm",
    "0x42": "Broadcom",
    "0x46": "Fujitsu",
    "0x48": "HiSilicon",
    "0x4e": "NVIDIA",
    "0x51": "Qualcomm",
    "0x61": "Apple",
    "0xc0": "Ampere",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class CpuInfo:
    model: str | None
    vendor: str | None
    logical_cpus: int
    physical_cores: int | None
    flags: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryInfo:
    total_bytes: int
    available_bytes: int | None
    swap_total_bytes: int | None
    swap_free_bytes: int | None


def _blocks(text: str) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            if current:
                blocks.append(current)
                current = {}
            continue
        key, sep, value = line.partition(":")
        if sep:
            current[key.strip()] = value.strip()
    if current:
        blocks.append(current)
    return blocks


def parse_cpuinfo(text: str) -> CpuInfo:
    """Parse /proc/cpuinfo of x86 and ARM kernels."""
    blocks = _blocks(text)
    processors = [block for block in blocks if "processor" in block]
    if not processors:
        msg = "no processor entries in /proc/cpuinfo"
        raise ParseError(msg)
    merged: dict[str, str] = {}
    for block in blocks:
        for key, value in block.items():
            merged.setdefault(key, value)

    model = merged.get("model name") or merged.get("Model") or merged.get("Hardware")
    vendor = merged.get("vendor_id")
    if vendor is None and "CPU implementer" in merged:
        code = merged["CPU implementer"].lower()
        vendor = _ARM_IMPLEMENTERS.get(code, code)

    cores = {
        (block["physical id"], block["core id"])
        for block in processors
        if "physical id" in block and "core id" in block
    }
    flag_text = merged.get("flags") or merged.get("Features") or ""
    flags = tuple(sorted({flag for flag in flag_text.split() if flag in INTERESTING_CPU_FLAGS}))
    return CpuInfo(
        model=model,
        vendor=vendor,
        logical_cpus=len(processors),
        physical_cores=len(cores) or None,
        flags=flags,
    )


def parse_meminfo(text: str) -> MemoryInfo:
    """Parse /proc/meminfo (values in kibibytes)."""
    values: dict[str, int] = {}
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        fields = rest.split()
        if not sep or not fields:
            continue
        try:
            amount = int(fields[0])
        except ValueError:
            continue
        unit = fields[1] if len(fields) > 1 else ""
        values[key.strip()] = amount * 1024 if unit == "kB" else amount
    if "MemTotal" not in values:
        msg = "MemTotal missing in /proc/meminfo"
        raise ParseError(msg)
    return MemoryInfo(
        total_bytes=values["MemTotal"],
        available_bytes=values.get("MemAvailable"),
        swap_total_bytes=values.get("SwapTotal"),
        swap_free_bytes=values.get("SwapFree"),
    )


def detect_cpu(host: Host) -> CpuInfo:
    text = host.read_text(CPUINFO_PATH)
    if text is None:
        msg = f"{CPUINFO_PATH} is not readable"
        raise ParseError(msg)
    return parse_cpuinfo(text)


def detect_memory(host: Host) -> MemoryInfo:
    text = host.read_text(MEMINFO_PATH)
    if text is None:
        msg = f"{MEMINFO_PATH} is not readable"
        raise ParseError(msg)
    return parse_meminfo(text)
