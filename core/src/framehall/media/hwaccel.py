"""Hardware-accelerated video encoding (work package M5).

FRAMEHALL can encode with Intel Quick Sync (QSV), VAAPI (Intel and AMD) or
NVIDIA NVENC. :func:`detect_hardware` finds GPU devices, checks which encoders
the installed FFmpeg was built with, and runs a short test encode for each
encoder, because a listed encoder says nothing about the driver, the GPU
generation or the container's device permissions. The resulting
:class:`HardwareReport` is stored and shown to administrators.

Hardware encoding is opt-in per server (:class:`HardwareSettings`). For each
transcode, :func:`choose_video_encoder` uses the configured acceleration only
when the report says the encoder works, and otherwise falls back to the CPU
encoder (unless the administrator turned fallback off). If a hardware encode
fails anyway, :func:`cpu_fallback` gives the encoder to retry with.

Decoding, deinterlacing, tone mapping, scaling and subtitle rendering stay
on the CPU; frames are uploaded to the GPU just before the encoder. Drivers
are never installed.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

import structlog
from pydantic import BaseModel, ConfigDict, Field, model_validator

from framehall.media.errors import (
    HardwareUnavailableError,
    MediaToolError,
    MediaToolTimeoutError,
)
from framehall.media.tools import MediaTools, clean_stderr, run_tool, tool_version

log = structlog.get_logger(__name__)

DEFAULT_CHECK_TIMEOUT = 20.0


class HardwareAccel(StrEnum):
    NONE = "none"
    VAAPI = "vaapi"
    QSV = "qsv"
    NVENC = "nvenc"


HARDWARE_ACCELERATIONS = (HardwareAccel.VAAPI, HardwareAccel.QSV, HardwareAccel.NVENC)

# FFmpeg's software encoder for each video codec a playback decision can choose.
SOFTWARE_VIDEO_ENCODERS = {
    "h264": "libx264",
    "hevc": "libx265",
    "av1": "libsvtav1",
    "vp9": "libvpx-vp9",
}
HARDWARE_VIDEO_ENCODERS: dict[HardwareAccel, dict[str, str]] = {
    HardwareAccel.VAAPI: {"h264": "h264_vaapi", "hevc": "hevc_vaapi", "av1": "av1_vaapi"},
    HardwareAccel.QSV: {"h264": "h264_qsv", "hevc": "hevc_qsv", "av1": "av1_qsv"},
    HardwareAccel.NVENC: {"h264": "h264_nvenc", "hevc": "hevc_nvenc", "av1": "av1_nvenc"},
}
# (codec, 10 bit) combinations each acceleration is checked for. H.264 is
# 8-bit only in FRAMEHALL; 10-bit HEVC and AV1 keep HDR.
ENCODER_CHECKS = (
    ("h264", False),
    ("hevc", False),
    ("hevc", True),
    ("av1", False),
    ("av1", True),
)
# Codec order for transcodes when hardware encodes them: HEVC keeps HDR and
# needs less bandwidth, AV1 serves clients without HEVC, H.264 plays anywhere.
_CODEC_PREFERENCE = ("hevc", "av1", "h264")

_VENDORS = {"0x8086": "intel", "0x1002": "amd", "0x10de": "nvidia"}
_RENDER_NODE = re.compile(r"renderD\d+")
_SAFE_PATH = re.compile(r"[A-Za-z0-9_./-]+")
_NVIDIA_DEVICE = re.compile(r"nvidia(\d+)")
_GPU_INDEX = re.compile(r"\d{1,2}")
_TEST_SOURCE = "testsrc2=size=1280x720:rate=25"
_TEST_FRAMES = "10"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _check_device(acceleration: HardwareAccel, device: str | None) -> None:
    """Device strings go into FFmpeg options, so only plain names are accepted."""
    if device is None:
        return
    if acceleration is HardwareAccel.NONE:
        msg = "a device needs a hardware acceleration"
        raise ValueError(msg)
    if acceleration is HardwareAccel.NVENC:
        if not _GPU_INDEX.fullmatch(device):
            msg = "an NVENC device is a GPU index such as 0"
            raise ValueError(msg)
        return
    path = Path(device)
    if not (
        path.is_absolute() and _SAFE_PATH.fullmatch(device) and _RENDER_NODE.fullmatch(path.name)
    ):
        msg = "a VAAPI or QSV device is a DRM render node such as /dev/dri/renderD128"
        raise ValueError(msg)


class HardwareSettings(_Model):
    """Server configuration for hardware encoding (opt-in)."""

    acceleration: HardwareAccel = HardwareAccel.NONE
    device: str | None = Field(
        default=None,
        description="Render node (VAAPI, QSV) or GPU index (NVENC); default: the first that works",
    )
    allow_cpu_fallback: bool = Field(
        default=True, description="Encode on the CPU when the hardware encoder is not available"
    )

    @model_validator(mode="after")
    def _valid_device(self) -> HardwareSettings:
        _check_device(self.acceleration, self.device)
        return self


class VideoEncoder(_Model):
    """The encoder for one transcode: codec, where it runs and on which device."""

    codec: str
    acceleration: HardwareAccel = HardwareAccel.NONE
    device: str | None = None

    @model_validator(mode="after")
    def _valid(self) -> VideoEncoder:
        _check_device(self.acceleration, self.device)
        if self.acceleration in (HardwareAccel.VAAPI, HardwareAccel.QSV) and self.device is None:
            msg = f"{self.acceleration.value} needs a render node"
            raise ValueError(msg)
        return self

    @property
    def name(self) -> str | None:
        """FFmpeg's encoder name, or ``None`` when FRAMEHALL has none for the codec."""
        if self.acceleration is HardwareAccel.NONE:
            return SOFTWARE_VIDEO_ENCODERS.get(self.codec)
        return HARDWARE_VIDEO_ENCODERS[self.acceleration].get(self.codec)

    @property
    def hardware(self) -> bool:
        return self.acceleration is not HardwareAccel.NONE


class GpuDevice(_Model):
    """A GPU device node found on the server."""

    path: str
    vendor: str = Field(description="intel, amd, nvidia or unknown")
    vendor_id: str | None = None
    driver: str | None = None
    accessible: bool = Field(description="The server process may open it for reading and writing")


class CheckStatus(StrEnum):
    WORKING = "working"
    FAILED = "failed"
    NOT_BUILT = "not_built"
    NO_DEVICE = "no_device"
    NO_PERMISSION = "no_permission"


class EncoderCheck(_Model):
    """Result of checking one hardware encoder."""

    acceleration: HardwareAccel
    codec: str
    ten_bit: bool
    encoder: str
    device: str | None = None
    status: CheckStatus
    error: str | None = None


class HardwareReport(_Model):
    """What :func:`detect_hardware` found; serialisable for storage and the API."""

    ffmpeg_version: str | None = None
    ffmpeg_hwaccels: tuple[str, ...] = ()
    devices: tuple[GpuDevice, ...] = ()
    checks: tuple[EncoderCheck, ...] = ()

    def working(
        self,
        acceleration: HardwareAccel,
        codec: str,
        *,
        ten_bit: bool = False,
        device: str | None = None,
    ) -> EncoderCheck | None:
        """The successful check for this encoder (on ``device``, if given)."""
        for check in self.checks:
            if (
                check.status is CheckStatus.WORKING
                and check.acceleration is acceleration
                and check.codec == codec
                and check.ten_bit is ten_bit
                and (device is None or check.device == device)
            ):
                return check
        return None

    @property
    def available(self) -> tuple[HardwareAccel, ...]:
        """Accelerations with at least one working encoder."""
        found = {check.acceleration for check in self.checks if check.status is CheckStatus.WORKING}
        return tuple(
            acceleration for acceleration in HARDWARE_ACCELERATIONS if acceleration in found
        )


# --------------------------------------------------------------------------
# choosing an encoder


def choose_video_encoder(
    codec: str,
    *,
    ten_bit: bool,
    settings: HardwareSettings,
    report: HardwareReport | None,
) -> tuple[VideoEncoder, str | None]:
    """Encoder for one transcode and, when the CPU stands in for the GPU, why.

    Raises :class:`HardwareUnavailableError` when hardware encoding is
    configured, cannot be used for ``codec`` and CPU fallback is turned off.
    """
    software = VideoEncoder(codec=codec)
    if settings.acceleration is HardwareAccel.NONE:
        return software, None
    reason = _hardware_unavailable_reason(codec, ten_bit, settings, report)
    if reason is None and report is not None:
        check = report.working(
            settings.acceleration, codec, ten_bit=ten_bit, device=settings.device
        )
        if check is not None:
            return VideoEncoder(
                codec=codec, acceleration=settings.acceleration, device=check.device
            ), None
    reason = reason or "unknown"
    if not settings.allow_cpu_fallback:
        raise HardwareUnavailableError(reason)
    log.info("hardware_encoder_fallback", codec=codec, ten_bit=ten_bit, reason=reason)
    return software, reason


_CHECK_OUTCOMES = {
    CheckStatus.WORKING: "works",
    CheckStatus.FAILED: "failed the test encode",
    CheckStatus.NOT_BUILT: "is not built into FFmpeg",
    CheckStatus.NO_DEVICE: "found no device",
    CheckStatus.NO_PERMISSION: "may not open the device",
}


def _hardware_unavailable_reason(
    codec: str, ten_bit: bool, settings: HardwareSettings, report: HardwareReport | None
) -> str | None:
    acceleration = settings.acceleration.value
    depth = "10-bit " if ten_bit else ""
    if codec not in HARDWARE_VIDEO_ENCODERS[settings.acceleration]:
        return f"{acceleration} cannot encode {codec}"
    if report is None:
        return "the hardware has not been checked yet"
    if report.working(settings.acceleration, codec, ten_bit=ten_bit, device=settings.device):
        return None
    for check in report.checks:
        if (
            check.acceleration is settings.acceleration
            and check.codec == codec
            and check.ten_bit is ten_bit
            and (settings.device is None or check.device == settings.device)
        ):
            detail = f": {check.error}" if check.error else ""
            outcome = _CHECK_OUTCOMES[check.status]
            return f"{depth}{codec} encoding with {acceleration} {outcome}{detail}"
    return f"{depth}{codec} encoding with {acceleration} was not checked"


def cpu_fallback(encoder: VideoEncoder, settings: HardwareSettings) -> VideoEncoder | None:
    """After a hardware encode failed: the CPU encoder to retry with, if allowed."""
    if not encoder.hardware or not settings.allow_cpu_fallback:
        return None
    if encoder.codec not in SOFTWARE_VIDEO_ENCODERS:
        return None
    return VideoEncoder(codec=encoder.codec)


def preferred_video_codecs(
    settings: HardwareSettings, report: HardwareReport | None
) -> tuple[str, ...]:
    """``TranscodeSettings.video_encoders``: codecs the hardware encodes, then H.264.

    Without working hardware only H.264 is offered: CPU encoders for HEVC
    and AV1 are too slow for live transcoding.
    """
    if settings.acceleration is HardwareAccel.NONE or report is None:
        return ("h264",)
    codecs = [
        codec
        for codec in _CODEC_PREFERENCE
        if report.working(settings.acceleration, codec, device=settings.device)
    ]
    if "h264" not in codecs:
        codecs.append("h264")
    return tuple(codecs)


# --------------------------------------------------------------------------
# FFmpeg arguments shared with the command builder


def hardware_device_args(encoder: VideoEncoder) -> list[str]:
    """Global options that open the encoder's device (before the inputs)."""
    if encoder.acceleration is HardwareAccel.VAAPI:
        return ["-init_hw_device", f"vaapi=va:{encoder.device}", "-filter_hw_device", "va"]
    if encoder.acceleration is HardwareAccel.QSV:
        return [
            "-init_hw_device",
            f"vaapi=va:{encoder.device}",
            "-init_hw_device",
            "qsv=qs@va",
            "-filter_hw_device",
            "qs",
        ]
    return []


def upload_filters(encoder: VideoEncoder, *, ten_bit: bool) -> list[str]:
    """Last filters of the video chain: pixel format and, for VAAPI and QSV, the upload."""
    if encoder.acceleration is HardwareAccel.VAAPI:
        return ["format=p010le" if ten_bit else "format=nv12", "hwupload"]
    if encoder.acceleration is HardwareAccel.QSV:
        return ["format=p010le" if ten_bit else "format=nv12", "hwupload=extra_hw_frames=64"]
    if encoder.acceleration is HardwareAccel.NVENC:
        return ["format=p010le" if ten_bit else "format=yuv420p"]
    return ["format=yuv420p10le" if ten_bit else "format=yuv420p"]


def profile_args(encoder: VideoEncoder, *, ten_bit: bool) -> list[str]:
    """Encoder profile for HLS-compatible output (AV1 uses the encoder's default)."""
    if encoder.codec == "h264":
        return ["-profile:v", "high"]
    if encoder.codec == "hevc":
        return ["-profile:v", "main10" if ten_bit else "main"]
    return []


# --------------------------------------------------------------------------
# detection


async def detect_hardware(
    tools: MediaTools | None = None,
    *,
    accelerations: Sequence[HardwareAccel] = HARDWARE_ACCELERATIONS,
    device: str | None = None,
    dev_root: Path = Path("/dev"),
    sys_root: Path = Path("/sys"),
    proc_root: Path = Path("/proc"),
    time_limit: float = DEFAULT_CHECK_TIMEOUT,
) -> HardwareReport:
    """Find GPUs and check every hardware encoder with a short test encode.

    ``device`` restricts the checks to one render node (VAAPI, QSV) or GPU
    index (NVENC). The roots exist for tests. Raises
    :class:`MediaToolNotFoundError` when FFmpeg is missing; everything else
    is reported in the result.
    """
    tools = tools or MediaTools()
    version: str | None
    try:
        version = await tool_version(tools.ffmpeg, time_limit=time_limit)
    except MediaToolTimeoutError:
        version = None
    encoders = await _listed_names(tools, "-encoders", time_limit)
    hwaccels = await _listed_names(tools, "-hwaccels", time_limit)
    render_nodes = find_render_nodes(dev_root, sys_root)
    nvidia = find_nvidia_devices(dev_root, proc_root)

    checks: list[EncoderCheck] = []
    for acceleration in accelerations:
        if acceleration is HardwareAccel.NONE:
            continue
        target = _device_for(acceleration, device, render_nodes, nvidia)
        if acceleration is HardwareAccel.NVENC:
            device_name = _gpu_index(target)
        else:
            device_name = target.path if target is not None else None
        for codec, ten_bit in ENCODER_CHECKS:
            name = HARDWARE_VIDEO_ENCODERS[acceleration][codec]
            check = EncoderCheck(
                acceleration=acceleration,
                codec=codec,
                ten_bit=ten_bit,
                encoder=name,
                device=device_name,
                status=CheckStatus.FAILED,
            )
            checks.append(await _check(tools, check, target, name in encoders, time_limit))

    report = HardwareReport(
        ffmpeg_version=version,
        ffmpeg_hwaccels=tuple(sorted(hwaccels)),
        devices=(*render_nodes, *nvidia),
        checks=tuple(checks),
    )
    working = [
        f"{check.encoder}{' 10-bit' if check.ten_bit else ''}"
        for check in report.checks
        if check.status is CheckStatus.WORKING
    ]
    log.info("hardware_detected", devices=[item.path for item in report.devices], working=working)
    return report


async def _check(
    tools: MediaTools,
    check: EncoderCheck,
    target: GpuDevice | None,
    built: bool,
    time_limit: float,
) -> EncoderCheck:
    if not built:
        return check.model_copy(update={"status": CheckStatus.NOT_BUILT})
    if target is None:
        return check.model_copy(update={"status": CheckStatus.NO_DEVICE})
    if not target.accessible:
        error = f"{target.path} cannot be opened; add the server's user to the device's group"
        return check.model_copy(update={"status": CheckStatus.NO_PERMISSION, "error": error})
    try:
        encoder = VideoEncoder(
            codec=check.codec, acceleration=check.acceleration, device=check.device
        )
    except ValueError as exc:
        return check.model_copy(update={"error": f"unusable device name: {exc}"})
    argv = encoder_check_command(tools, encoder, ten_bit=check.ten_bit)
    try:
        result = await run_tool(argv, time_limit=time_limit)
    except MediaToolTimeoutError:
        error = f"the test encode did not finish within {time_limit:g} seconds"
        return check.model_copy(update={"error": error})
    except MediaToolError as exc:
        return check.model_copy(update={"error": exc.message})
    if result.returncode == 0:
        return check.model_copy(update={"status": CheckStatus.WORKING})
    lines = clean_stderr(result.stderr_text())
    error = "\n".join(lines[-3:]) or f"exit status {result.returncode}"
    return check.model_copy(update={"error": error})


def encoder_check_command(tools: MediaTools, encoder: VideoEncoder, *, ten_bit: bool) -> list[str]:
    """A short encode of a generated test picture that discards its output."""
    name = encoder.name
    if name is None:
        msg = f"no encoder for {encoder.codec}"
        raise ValueError(msg)
    argv = [tools.ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "error"]
    argv += hardware_device_args(encoder)
    argv += ["-f", "lavfi", "-i", _TEST_SOURCE]
    argv += ["-vf", ",".join(upload_filters(encoder, ten_bit=ten_bit))]
    argv += ["-c:v", name, *profile_args(encoder, ten_bit=ten_bit)]
    if encoder.acceleration is HardwareAccel.NVENC and encoder.device is not None:
        argv += ["-gpu", encoder.device]
    argv += ["-frames:v", _TEST_FRAMES, "-f", "null", "-"]
    return argv


async def _listed_names(tools: MediaTools, option: str, time_limit: float) -> set[str]:
    """Names from ``ffmpeg -encoders`` (second column) or ``ffmpeg -hwaccels`` (one per line)."""
    result = await run_tool([tools.ffmpeg, "-hide_banner", option], time_limit=time_limit)
    if result.returncode != 0:
        return set()
    text = result.stdout.decode("utf-8", errors="replace")
    names: set[str] = set()
    if option == "-encoders":
        _, _, listing = text.partition(" ------")
        for line in listing.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2:
                names.add(parts[1])
    else:
        names = {line.strip() for line in text.splitlines()[1:] if line.strip()}
    return names


def find_render_nodes(
    dev_root: Path = Path("/dev"), sys_root: Path = Path("/sys")
) -> list[GpuDevice]:
    """DRM render nodes (``/dev/dri/renderD*``) with vendor and kernel driver from sysfs."""
    directory = dev_root / "dri"
    try:
        names = sorted(
            (entry.name for entry in directory.iterdir() if _RENDER_NODE.fullmatch(entry.name)),
            key=lambda name: int(name.removeprefix("renderD")),
        )
    except OSError:
        return []
    devices = []
    for name in names:
        path = directory / name
        info = sys_root / "class" / "drm" / name / "device"
        vendor_id = _read_text(info / "vendor")
        driver = None
        try:
            driver = (info / "driver").resolve(strict=True).name
        except (OSError, RuntimeError):
            driver = None
        devices.append(
            GpuDevice(
                path=str(path),
                vendor=_VENDORS.get(vendor_id or "", "unknown"),
                vendor_id=vendor_id,
                driver=driver,
                accessible=os.access(path, os.R_OK | os.W_OK),
            )
        )
    return devices


def find_nvidia_devices(
    dev_root: Path = Path("/dev"), proc_root: Path = Path("/proc")
) -> list[GpuDevice]:
    """NVIDIA GPUs (``/dev/nvidiaN``) and the loaded driver version."""
    try:
        names = sorted(
            (entry.name for entry in dev_root.iterdir() if _NVIDIA_DEVICE.fullmatch(entry.name)),
            key=lambda name: int(name.removeprefix("nvidia")),
        )
    except OSError:
        return []
    version_line = (_read_text(proc_root / "driver" / "nvidia" / "version") or "").splitlines()
    match = re.search(r"Kernel Module\s+(\S+)", version_line[0]) if version_line else None
    driver = f"nvidia {match.group(1)}" if match else None
    control = dev_root / "nvidiactl"
    return [
        GpuDevice(
            path=str(dev_root / name),
            vendor="nvidia",
            vendor_id="0x10de",
            driver=driver,
            accessible=os.access(dev_root / name, os.R_OK | os.W_OK)
            and os.access(control, os.R_OK | os.W_OK),
        )
        for name in names
    ]


def _device_for(
    acceleration: HardwareAccel,
    wanted: str | None,
    render_nodes: Sequence[GpuDevice],
    nvidia: Sequence[GpuDevice],
) -> GpuDevice | None:
    if acceleration is HardwareAccel.NVENC:
        candidates = list(nvidia)
        if wanted is not None:
            candidates = [d for d in candidates if _gpu_index(d) == wanted]
    else:
        candidates = list(render_nodes)
        if wanted is not None:
            candidates = [d for d in candidates if d.path == wanted]
        if acceleration is HardwareAccel.QSV:
            # Quick Sync exists on Intel GPUs only.
            candidates = [d for d in candidates if d.vendor == "intel"]
    accessible = [d for d in candidates if d.accessible]
    found = accessible or candidates
    return found[0] if found else None


def _gpu_index(device: GpuDevice | None) -> str | None:
    if device is None:
        return None
    match = _NVIDIA_DEVICE.fullmatch(Path(device.path).name)
    return match.group(1) if match else None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip() or None
    except OSError:
        return None
