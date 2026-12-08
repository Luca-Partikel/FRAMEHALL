"""Graphics devices that a worker container could use for hardware transcoding.

The installer only finds the devices to pass into the worker container. Which
codecs work is tested by the Media Engine with real test encodes (WP-M5).
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass

from framehall_installer.detect.host import Host

DRM_CLASS = "/sys/class/drm"
NVIDIA_SMI_ARGV = (
    "nvidia-smi",
    "--query-gpu=name,driver_version,memory.total",
    "--format=csv,noheader,nounits",
)
NVIDIA_DEVICE_NODES = ("/dev/nvidiactl", "/dev/nvidia0")

PCI_VENDORS = {"0x8086": "Intel", "0x1002": "AMD", "0x10de": "NVIDIA"}
# Candidate APIs per vendor; the Media Engine confirms them with test encodes.
_CANDIDATES = {"Intel": ("qsv", "vaapi"), "AMD": ("vaapi",), "NVIDIA": ("nvenc",)}


@dataclass(frozen=True, slots=True, kw_only=True)
class GpuDevice:
    card: str
    vendor_id: str | None
    vendor: str | None
    device_id: str | None
    driver: str | None
    render_node: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class NvidiaGpu:
    name: str
    driver_version: str
    memory_mib: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class GpuInfo:
    devices: tuple[GpuDevice, ...]
    nvidia: tuple[NvidiaGpu, ...]
    nvidia_device_nodes: bool

    @property
    def acceleration_candidates(self) -> tuple[str, ...]:
        found: list[str] = []
        for device in self.devices:
            for api in _CANDIDATES.get(device.vendor or "", ()):
                # NVENC needs the proprietary driver, not nouveau.
                if api == "nvenc" and not self.nvidia:
                    continue
                if api != "nvenc" and device.render_node is None:
                    continue
                if api not in found:
                    found.append(api)
        if self.nvidia and "nvenc" not in found:
            found.append("nvenc")
        return tuple(found)


def parse_nvidia_smi(text: str) -> tuple[NvidiaGpu, ...]:
    gpus = []
    for line in text.splitlines():
        fields = [field.strip() for field in line.split(",")]
        if len(fields) < 2 or not fields[0]:
            continue
        memory = fields[2] if len(fields) > 2 else ""
        gpus.append(
            NvidiaGpu(
                name=fields[0],
                driver_version=fields[1],
                memory_mib=int(memory) if memory.isdigit() else None,
            )
        )
    return tuple(gpus)


def _value(host: Host, path: str) -> str | None:
    text = host.read_text(path)
    return text.strip().lower() if text and text.strip() else None


def detect_gpus(host: Host) -> GpuInfo:
    devices = []
    for card in host.list_dir(DRM_CLASS) or []:
        if not re.fullmatch(r"card\d+", card):
            continue
        base = f"{DRM_CLASS}/{card}/device"
        vendor_id = _value(host, f"{base}/vendor")
        driver_link = host.read_link(f"{base}/driver")
        render = next(
            (e for e in host.list_dir(f"{base}/drm") or [] if re.fullmatch(r"renderD\d+", e)),
            None,
        )
        devices.append(
            GpuDevice(
                card=card,
                vendor_id=vendor_id,
                vendor=PCI_VENDORS.get(vendor_id or ""),
                device_id=_value(host, f"{base}/device"),
                driver=posixpath.basename(driver_link) if driver_link else None,
                render_node=f"/dev/dri/{render}" if render else None,
            )
        )
    nvidia: tuple[NvidiaGpu, ...] = ()
    result = host.run(NVIDIA_SMI_ARGV)
    if result is not None and result.ok:
        nvidia = parse_nvidia_smi(result.stdout)
    return GpuInfo(
        devices=tuple(devices),
        nvidia=nvidia,
        nvidia_device_nodes=any(host.exists(node) for node in NVIDIA_DEVICE_NODES),
    )
