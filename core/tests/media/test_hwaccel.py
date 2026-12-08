"""Work package M5: hardware encoder detection, choice and CPU fallback.

Detection runs against simulated device trees (``/dev``, ``/sys``, ``/proc``
in a temporary directory) and a fake FFmpeg whose encoders succeed, fail or
hang as each test says. The last tests use the real FFmpeg on a machine
without a usable GPU: the test encode fails and transcoding falls back to
the CPU from start to finish.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, TypedDict

import pytest

from framehall.media import (
    ENCODER_CHECKS,
    HLS_PLAYLIST,
    AudioCodecSupport,
    CheckStatus,
    ClientCapabilities,
    EncoderCheck,
    FrameRate,
    HardwareAccel,
    HardwareReport,
    HardwareSettings,
    HardwareUnavailableError,
    MediaAnalysis,
    MediaKind,
    MediaTools,
    PlaybackMode,
    PlaybackRequest,
    TranscodeError,
    TranscodeSettings,
    VideoCodecSupport,
    VideoEncoder,
    VideoStream,
    analyze_file,
    build_hls_command,
    choose_video_encoder,
    cpu_fallback,
    decide_playback,
    detect_hardware,
    encoder_check_command,
    find_nvidia_devices,
    find_render_nodes,
    preferred_video_codecs,
    run_ffmpeg,
)

VAAPI = HardwareAccel.VAAPI
QSV = HardwareAccel.QSV
NVENC = HardwareAccel.NVENC
ALL_HARDWARE_ENCODERS = [
    f"{codec}_{family}" for family in ("vaapi", "qsv", "nvenc") for codec in ("h264", "hevc", "av1")
]


# --------------------------------------------------------------------------
# simulated machine


class Roots(TypedDict):
    dev_root: Path
    sys_root: Path
    proc_root: Path


class Machine:
    """A temporary /dev, /sys and /proc tree."""

    def __init__(self, root: Path) -> None:
        self.dev = root / "dev"
        self.sys = root / "sys"
        self.proc = root / "proc"
        for directory in (self.dev, self.sys, self.proc):
            directory.mkdir(parents=True)

    def render_node(self, number: int, vendor_id: str | None, driver: str | None) -> str:
        node = self.dev / "dri" / f"renderD{number}"
        node.parent.mkdir(exist_ok=True)
        node.write_bytes(b"")
        info = self.sys / "class" / "drm" / node.name / "device"
        info.mkdir(parents=True)
        if vendor_id is not None:
            (info / "vendor").write_text(f"{vendor_id}\n", encoding="utf-8")
        if driver is not None:
            target = self.sys / "bus" / "pci" / "drivers" / driver
            target.mkdir(parents=True, exist_ok=True)
            (info / "driver").symlink_to(target)
        return str(node)

    def nvidia(self, count: int, version: str | None = "550.54.14") -> None:
        for index in range(count):
            (self.dev / f"nvidia{index}").write_bytes(b"")
        (self.dev / "nvidiactl").write_bytes(b"")
        (self.dev / "nvidia-uvm").write_bytes(b"")
        if version is not None:
            path = self.proc / "driver" / "nvidia" / "version"
            path.parent.mkdir(parents=True)
            path.write_text(
                f"NVRM version: NVIDIA UNIX x86_64 Kernel Module  {version}  Thu Feb 22 2024\n"
                "GCC version:  gcc version 12.2.0\n",
                encoding="utf-8",
            )

    def roots(self) -> Roots:
        return {"dev_root": self.dev, "sys_root": self.sys, "proc_root": self.proc}


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path / "machine")


FAKE_FFMPEG = """
import json, sys, time
config = json.load(open(CONFIG))
argv = sys.argv[1:]
if "-version" in argv:
    print("ffmpeg version 6.1.1-fake Copyright (c) 2000-2023 the FFmpeg developers")
    sys.exit(0)
if "-encoders" in argv:
    print("Encoders:\\n V..... = Video\\n ------")
    for name in config["built"]:
        print(f" V....D {name:20} fake encoder")
    sys.exit(0)
if "-hwaccels" in argv:
    print("Hardware acceleration methods:")
    print("\\n".join(config["hwaccels"]))
    sys.exit(0)
with open(LOG, "a") as log:
    log.write(json.dumps(argv) + "\\n")
encoder = argv[argv.index("-c:v") + 1]
ten_bit = "p010le" in argv[argv.index("-vf") + 1]
outcomes = config["outcomes"]
outcome = outcomes.get(encoder + (":10" if ten_bit else ""), outcomes.get(encoder, "ok"))
if outcome == "hang":
    time.sleep(60)
if outcome == "fail":
    sys.stderr.write("[" + encoder + " @ 0x5612] No usable encoding profile found.\\n")
    sys.stderr.write("Error while opening encoder\\n")
    sys.exit(187)
sys.exit(0)
"""


class FakeFfmpeg:
    def __init__(self, directory: Path) -> None:
        self.config_path = directory / "fake-ffmpeg.json"
        self.log_path = directory / "fake-ffmpeg.log"
        self.script = directory / "fake-ffmpeg"
        body = f"CONFIG = {str(self.config_path)!r}\nLOG = {str(self.log_path)!r}\n{FAKE_FFMPEG}"
        self.script.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        self.script.chmod(self.script.stat().st_mode | stat.S_IXUSR)
        self.configure()

    def configure(
        self,
        built: list[str] | None = None,
        outcomes: dict[str, str] | None = None,
        hwaccels: tuple[str, ...] = ("vaapi", "qsv", "cuda"),
    ) -> None:
        config = {
            "built": ALL_HARDWARE_ENCODERS if built is None else built,
            "outcomes": outcomes or {},
            "hwaccels": list(hwaccels),
        }
        self.config_path.write_text(json.dumps(config), encoding="utf-8")

    @property
    def tools(self) -> MediaTools:
        return MediaTools(ffprobe="ffprobe", ffmpeg=str(self.script))

    def runs(self) -> list[list[str]]:
        if not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]


@pytest.fixture
def ffmpeg(tmp_path: Path) -> FakeFfmpeg:
    return FakeFfmpeg(tmp_path)


def statuses(report: HardwareReport, acceleration: HardwareAccel) -> dict[str, CheckStatus]:
    return {
        f"{check.codec}{'-10' if check.ten_bit else ''}": check.status
        for check in report.checks
        if check.acceleration is acceleration
    }


# --------------------------------------------------------------------------
# device discovery


def test_render_nodes(machine: Machine) -> None:
    machine.render_node(129, "0x1002", "amdgpu")
    machine.render_node(128, "0x8086", "i915")
    machine.render_node(1000, None, None)
    (machine.dev / "dri" / "card0").write_bytes(b"")
    devices = find_render_nodes(machine.dev, machine.sys)
    assert [Path(device.path).name for device in devices] == [
        "renderD128",
        "renderD129",
        "renderD1000",
    ]
    intel, amd, unknown = devices
    assert (intel.vendor, intel.vendor_id, intel.driver, intel.accessible) == (
        "intel",
        "0x8086",
        "i915",
        True,
    )
    assert (amd.vendor, amd.driver) == ("amd", "amdgpu")
    assert (unknown.vendor, unknown.vendor_id, unknown.driver) == ("unknown", None, None)


def test_no_devices(machine: Machine) -> None:
    assert find_render_nodes(machine.dev, machine.sys) == []
    assert find_nvidia_devices(machine.dev, machine.proc) == []
    assert find_render_nodes(machine.dev / "missing", machine.sys) == []
    assert find_nvidia_devices(machine.dev / "missing", machine.proc) == []


def test_nvidia_devices(machine: Machine) -> None:
    machine.nvidia(2)
    devices = find_nvidia_devices(machine.dev, machine.proc)
    assert [Path(device.path).name for device in devices] == ["nvidia0", "nvidia1"]
    assert devices[0].driver == "nvidia 550.54.14"
    assert devices[0].vendor == "nvidia"
    assert devices[0].accessible


def test_nvidia_without_driver_information(machine: Machine) -> None:
    machine.nvidia(1, version=None)
    (device,) = find_nvidia_devices(machine.dev, machine.proc)
    assert device.driver is None


def test_access_is_checked(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    node = machine.render_node(128, "0x8086", "i915")
    real_access = os.access
    monkeypatch.setattr(
        "framehall.media.hwaccel.os.access",
        lambda path, mode: False if str(path) == node else real_access(path, mode),
    )
    (device,) = find_render_nodes(machine.dev, machine.sys)
    assert not device.accessible


# --------------------------------------------------------------------------
# detection with a simulated FFmpeg


async def test_intel_gpu(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    node = machine.render_node(128, "0x8086", "i915")
    ffmpeg.configure(outcomes={"av1_vaapi": "fail", "av1_qsv:10": "fail"})
    report = await detect_hardware(ffmpeg.tools, **machine.roots())

    assert report.ffmpeg_version == "6.1.1-fake"
    assert report.ffmpeg_hwaccels == ("cuda", "qsv", "vaapi")
    assert [device.path for device in report.devices] == [node]
    assert statuses(report, VAAPI) == {
        "h264": CheckStatus.WORKING,
        "hevc": CheckStatus.WORKING,
        "hevc-10": CheckStatus.WORKING,
        "av1": CheckStatus.FAILED,
        "av1-10": CheckStatus.FAILED,
    }
    assert statuses(report, QSV)["av1"] is CheckStatus.WORKING
    assert statuses(report, QSV)["av1-10"] is CheckStatus.FAILED
    assert set(statuses(report, NVENC).values()) == {CheckStatus.NO_DEVICE}
    assert report.available == (VAAPI, QSV)

    failed = next(c for c in report.checks if c.encoder == "av1_vaapi" and not c.ten_bit)
    assert failed.device == node
    assert (
        failed.error == "[av1_vaapi] No usable encoding profile found.\nError while opening encoder"
    )
    assert len(ffmpeg.runs()) == 2 * len(ENCODER_CHECKS)


async def test_test_encode_commands(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    node = machine.render_node(128, "0x8086", "i915")
    machine.nvidia(1)
    await detect_hardware(ffmpeg.tools, **machine.roots())
    runs = {
        (run[run.index("-c:v") + 1], "p010le" in run[run.index("-vf") + 1]): run
        for run in ffmpeg.runs()
    }

    vaapi = runs[("hevc_vaapi", True)]
    assert vaapi[vaapi.index("-init_hw_device") + 1] == f"vaapi=va:{node}"
    assert vaapi[vaapi.index("-filter_hw_device") + 1] == "va"
    assert vaapi[vaapi.index("-vf") + 1] == "format=p010le,hwupload"
    assert vaapi[vaapi.index("-profile:v") + 1] == "main10"
    assert vaapi[vaapi.index("-i") - 2 : vaapi.index("-i") + 2] == [
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=1280x720:rate=25",
    ]
    assert vaapi[-3:] == ["-f", "null", "-"]

    qsv = runs[("h264_qsv", False)]
    assert [qsv[i + 1] for i, arg in enumerate(qsv) if arg == "-init_hw_device"] == [
        f"vaapi=va:{node}",
        "qsv=qs@va",
    ]
    assert qsv[qsv.index("-filter_hw_device") + 1] == "qs"
    assert qsv[qsv.index("-vf") + 1] == "format=nv12,hwupload=extra_hw_frames=64"
    assert qsv[qsv.index("-profile:v") + 1] == "high"

    nvenc = runs[("av1_nvenc", True)]
    assert "-init_hw_device" not in nvenc
    assert nvenc[nvenc.index("-vf") + 1] == "format=p010le"
    assert nvenc[nvenc.index("-gpu") + 1] == "0"
    assert "-profile:v" not in nvenc


async def test_amd_gpu_has_no_quick_sync(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    machine.render_node(128, "0x1002", "amdgpu")
    report = await detect_hardware(ffmpeg.tools, accelerations=(VAAPI, QSV), **machine.roots())
    assert set(statuses(report, VAAPI).values()) == {CheckStatus.WORKING}
    assert set(statuses(report, QSV).values()) == {CheckStatus.NO_DEVICE}
    assert report.available == (VAAPI,)


async def test_encoders_missing_from_ffmpeg(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    machine.render_node(128, "0x8086", "i915")
    ffmpeg.configure(built=["h264_vaapi", "hevc_vaapi"])
    report = await detect_hardware(ffmpeg.tools, accelerations=(VAAPI, QSV), **machine.roots())
    assert statuses(report, VAAPI)["av1"] is CheckStatus.NOT_BUILT
    assert set(statuses(report, QSV).values()) == {CheckStatus.NOT_BUILT}
    assert len(ffmpeg.runs()) == 3  # h264, hevc, hevc 10-bit


async def test_hanging_test_encode_is_stopped(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    machine.render_node(128, "0x8086", "i915")
    ffmpeg.configure(outcomes={"h264_vaapi": "hang"})
    report = await detect_hardware(
        ffmpeg.tools, accelerations=(VAAPI,), time_limit=1.0, **machine.roots()
    )
    check = next(c for c in report.checks if c.encoder == "h264_vaapi")
    assert check.status is CheckStatus.FAILED
    assert check.error == "the test encode did not finish within 1 seconds"
    assert statuses(report, VAAPI)["hevc"] is CheckStatus.WORKING


async def test_device_without_permission(
    machine: Machine, ffmpeg: FakeFfmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = machine.render_node(128, "0x8086", "i915")
    monkeypatch.setattr("framehall.media.hwaccel.os.access", lambda path, mode: False)
    report = await detect_hardware(ffmpeg.tools, accelerations=(VAAPI,), **machine.roots())
    assert set(statuses(report, VAAPI).values()) == {CheckStatus.NO_PERMISSION}
    assert report.checks[0].error == (
        f"{node} cannot be opened; add the server's user to the device's group"
    )
    assert ffmpeg.runs() == []


async def test_accessible_device_is_preferred(
    machine: Machine, ffmpeg: FakeFfmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = machine.render_node(128, "0x8086", "i915")
    second = machine.render_node(129, "0x8086", "i915")
    monkeypatch.setattr("framehall.media.hwaccel.os.access", lambda path, mode: str(path) != first)
    report = await detect_hardware(ffmpeg.tools, accelerations=(VAAPI,), **machine.roots())
    assert {check.device for check in report.checks} == {second}


async def test_configured_device_only(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    machine.render_node(128, "0x1002", "amdgpu")
    intel = machine.render_node(129, "0x8086", "i915")
    machine.nvidia(2)
    report = await detect_hardware(
        ffmpeg.tools, accelerations=(VAAPI,), device=intel, **machine.roots()
    )
    assert {check.device for check in report.checks} == {intel}
    report = await detect_hardware(
        ffmpeg.tools, accelerations=(NVENC,), device="1", **machine.roots()
    )
    assert {check.device for check in report.checks} == {"1"}
    missing = await detect_hardware(
        ffmpeg.tools, accelerations=(NVENC,), device="7", **machine.roots()
    )
    assert set(statuses(missing, NVENC).values()) == {CheckStatus.NO_DEVICE}


async def test_nvidia_gpu(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    machine.nvidia(1)
    ffmpeg.configure(outcomes={"av1_nvenc": "fail"})
    report = await detect_hardware(ffmpeg.tools, **machine.roots())
    assert report.available == (NVENC,)
    assert statuses(report, NVENC)["hevc-10"] is CheckStatus.WORKING
    assert statuses(report, NVENC)["av1"] is CheckStatus.FAILED
    assert set(statuses(report, VAAPI).values()) == {CheckStatus.NO_DEVICE}


async def test_report_round_trips_through_json(machine: Machine, ffmpeg: FakeFfmpeg) -> None:
    machine.render_node(128, "0x8086", "i915")
    machine.nvidia(1)
    report = await detect_hardware(ffmpeg.tools, **machine.roots())
    assert HardwareReport.model_validate_json(report.model_dump_json()) == report
    assert report.model_dump(mode="json")["checks"][0]["status"] == "working"


# --------------------------------------------------------------------------
# choosing an encoder and falling back


NODE = "/dev/dri/renderD128"


def report_with(
    *working: tuple[HardwareAccel, str, bool], failed: str = "driver error"
) -> HardwareReport:
    checks = []
    for acceleration in (VAAPI, NVENC):
        device = "0" if acceleration is NVENC else NODE
        for codec, ten_bit in ENCODER_CHECKS:
            ok = (acceleration, codec, ten_bit) in working
            checks.append(
                EncoderCheck(
                    acceleration=acceleration,
                    codec=codec,
                    ten_bit=ten_bit,
                    encoder=f"{codec}_{acceleration.value}",
                    device=device,
                    status=CheckStatus.WORKING if ok else CheckStatus.FAILED,
                    error=None if ok else failed,
                )
            )
    return HardwareReport(checks=tuple(checks))


def test_cpu_when_hardware_is_off() -> None:
    encoder, reason = choose_video_encoder(
        "hevc", ten_bit=True, settings=HardwareSettings(), report=report_with((VAAPI, "hevc", True))
    )
    assert encoder == VideoEncoder(codec="hevc")
    assert encoder.name == "libx265"
    assert reason is None


def test_hardware_when_it_works() -> None:
    settings = HardwareSettings(acceleration=VAAPI)
    report = report_with((VAAPI, "hevc", True))
    encoder, reason = choose_video_encoder("hevc", ten_bit=True, settings=settings, report=report)
    assert encoder == VideoEncoder(codec="hevc", acceleration=VAAPI, device=NODE)
    assert encoder.name == "hevc_vaapi"
    assert reason is None


@pytest.mark.parametrize(
    ("codec", "ten_bit", "settings", "report", "reason"),
    [
        (
            "hevc",
            True,
            HardwareSettings(acceleration=VAAPI),
            report_with((VAAPI, "hevc", False)),
            "10-bit hevc encoding with vaapi failed the test encode: driver error",
        ),
        (
            "h264",
            False,
            HardwareSettings(acceleration=VAAPI),
            None,
            "the hardware has not been checked yet",
        ),
        (
            "vp9",
            False,
            HardwareSettings(acceleration=VAAPI),
            report_with((VAAPI, "h264", False)),
            "vaapi cannot encode vp9",
        ),
        (
            "h264",
            False,
            HardwareSettings(acceleration=QSV),
            report_with((VAAPI, "h264", False)),
            "h264 encoding with qsv was not checked",
        ),
        (
            "av1",
            False,
            HardwareSettings(acceleration=NVENC),
            HardwareReport(
                checks=(
                    EncoderCheck(
                        acceleration=NVENC,
                        codec="av1",
                        ten_bit=False,
                        encoder="av1_nvenc",
                        device="0",
                        status=CheckStatus.NO_PERMISSION,
                        error="/dev/nvidia0 cannot be opened",
                    ),
                )
            ),
            "av1 encoding with nvenc may not open the device: /dev/nvidia0 cannot be opened",
        ),
        (
            "hevc",
            False,
            HardwareSettings(acceleration=QSV),
            HardwareReport(
                checks=(
                    EncoderCheck(
                        acceleration=QSV,
                        codec="hevc",
                        ten_bit=False,
                        encoder="hevc_qsv",
                        status=CheckStatus.NOT_BUILT,
                    ),
                )
            ),
            "hevc encoding with qsv is not built into FFmpeg",
        ),
        (
            "h264",
            False,
            HardwareSettings(acceleration=VAAPI, device="/dev/dri/renderD129"),
            report_with((VAAPI, "h264", False)),
            "h264 encoding with vaapi was not checked",
        ),
    ],
)
def test_cpu_fallback_reasons(
    codec: str,
    ten_bit: bool,
    settings: HardwareSettings,
    report: HardwareReport | None,
    reason: str,
) -> None:
    encoder, why = choose_video_encoder(codec, ten_bit=ten_bit, settings=settings, report=report)
    assert encoder == VideoEncoder(codec=codec)
    assert why == reason

    strict = settings.model_copy(update={"allow_cpu_fallback": False})
    with pytest.raises(HardwareUnavailableError, match=re.escape(reason)) as caught:
        choose_video_encoder(codec, ten_bit=ten_bit, settings=strict, report=report)
    assert caught.value.code == "media_hardware_unavailable"


def test_nvenc_device_is_the_gpu_index() -> None:
    settings = HardwareSettings(acceleration=NVENC, device="0")
    encoder, reason = choose_video_encoder(
        "h264", ten_bit=False, settings=settings, report=report_with((NVENC, "h264", False))
    )
    assert encoder == VideoEncoder(codec="h264", acceleration=NVENC, device="0")
    assert reason is None


def test_cpu_fallback_after_a_failed_run() -> None:
    hardware = VideoEncoder(codec="hevc", acceleration=VAAPI, device=NODE)
    assert cpu_fallback(hardware, HardwareSettings(acceleration=VAAPI)) == VideoEncoder(
        codec="hevc"
    )
    strict = HardwareSettings(acceleration=VAAPI, allow_cpu_fallback=False)
    assert cpu_fallback(hardware, strict) is None
    assert cpu_fallback(VideoEncoder(codec="hevc"), HardwareSettings()) is None


@pytest.mark.parametrize(
    ("settings", "report", "codecs"),
    [
        (HardwareSettings(), report_with((VAAPI, "hevc", False)), ("h264",)),
        (HardwareSettings(acceleration=VAAPI), None, ("h264",)),
        (
            HardwareSettings(acceleration=VAAPI),
            report_with((VAAPI, "hevc", False), (VAAPI, "h264", False)),
            ("hevc", "h264"),
        ),
        (
            HardwareSettings(acceleration=VAAPI),
            report_with((VAAPI, "hevc", False), (VAAPI, "av1", False), (VAAPI, "h264", False)),
            ("hevc", "av1", "h264"),
        ),
        (
            HardwareSettings(acceleration=VAAPI),
            report_with((VAAPI, "hevc", False)),
            ("hevc", "h264"),
        ),
        (HardwareSettings(acceleration=NVENC), report_with((VAAPI, "hevc", False)), ("h264",)),
    ],
)
def test_preferred_codecs(
    settings: HardwareSettings, report: HardwareReport | None, codecs: tuple[str, ...]
) -> None:
    assert preferred_video_codecs(settings, report) == codecs


def test_hardware_codecs_drive_the_playback_decision() -> None:
    analysis = MediaAnalysis(
        media_kind=MediaKind.VIDEO,
        container="mpegts",
        format_names=("mpegts",),
        duration_seconds=60.0,
        size_bytes=1000,
        video_streams=(
            VideoStream(
                index=0,
                codec="mpeg2video",
                width=1920,
                height=1080,
                bit_depth=8,
                frame_rate=FrameRate(numerator=25, denominator=1),
                interlaced=False,
            ),
        ),
    )
    client = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec="h264"), VideoCodecSupport(codec="hevc")),
    )
    settings = HardwareSettings(acceleration=VAAPI)

    for report, codec, name in [
        (report_with((VAAPI, "hevc", False), (VAAPI, "h264", False)), "hevc", "hevc_vaapi"),
        (report_with((VAAPI, "h264", False)), "h264", "h264_vaapi"),
        (report_with(), "h264", "libx264"),
    ]:
        transcode = TranscodeSettings(video_encoders=preferred_video_codecs(settings, report))
        decision = decide_playback(analysis, client, PlaybackRequest(), transcode)
        assert decision.mode is PlaybackMode.TRANSCODE
        assert decision.video is not None
        assert decision.video.codec == codec
        encoder, _ = choose_video_encoder(
            decision.video.codec,
            ten_bit=decision.video.bit_depth == 10,
            settings=settings,
            report=report,
        )
        assert encoder.name == name


@pytest.mark.parametrize(
    ("acceleration", "device"),
    [
        (VAAPI, "/dev/dri/card0"),
        (VAAPI, "renderD128"),
        (VAAPI, "/dev/dri/renderD128,driver=iHD"),
        (QSV, "/dev/dri/renderD128 "),
        (NVENC, "/dev/nvidia0"),
        (NVENC, "123"),
        (HardwareAccel.NONE, "/dev/dri/renderD128"),
    ],
)
def test_device_names_are_checked(acceleration: HardwareAccel, device: str) -> None:
    with pytest.raises(ValueError, match=r"device|render node|GPU index"):
        HardwareSettings(acceleration=acceleration, device=device)
    with pytest.raises(ValueError, match=r"device|render node|GPU index"):
        VideoEncoder(codec="h264", acceleration=acceleration, device=device)


def test_vaapi_encoder_needs_a_device() -> None:
    with pytest.raises(ValueError, match="needs a render node"):
        VideoEncoder(codec="h264", acceleration=QSV)
    assert VideoEncoder(codec="h264", acceleration=NVENC).name == "h264_nvenc"
    assert VideoEncoder(codec="vp9", acceleration=NVENC).name is None
    assert VideoEncoder(codec="mpeg2video").name is None


def test_encoder_check_command_needs_a_known_encoder() -> None:
    with pytest.raises(ValueError, match="no encoder for vp9"):
        encoder_check_command(
            MediaTools(), VideoEncoder(codec="vp9", acceleration=VAAPI, device=NODE), ten_bit=False
        )


# --------------------------------------------------------------------------
# real FFmpeg without a usable GPU


async def test_real_detection_falls_back_to_cpu(machine: Machine, media_tools: MediaTools) -> None:
    """A render node that is no GPU: FFmpeg's own VAAPI setup fails."""
    node = machine.render_node(128, "0x8086", "i915")
    report = await detect_hardware(media_tools, accelerations=(VAAPI,), **machine.roots())
    assert report.ffmpeg_version
    assert "vaapi" in report.ffmpeg_hwaccels
    check = report.checks[0]
    assert (check.encoder, check.device, check.status) == ("h264_vaapi", node, CheckStatus.FAILED)
    assert check.error
    assert "init_hw_device" in check.error

    settings = HardwareSettings(acceleration=VAAPI)
    encoder, reason = choose_video_encoder("h264", ten_bit=False, settings=settings, report=report)
    assert encoder == VideoEncoder(codec="h264")
    assert reason is not None
    assert reason.startswith("h264 encoding with vaapi failed the test encode: ")


@pytest.mark.parametrize("acceleration", [VAAPI, QSV, NVENC])
async def test_failed_hardware_transcode_is_retried_on_the_cpu(
    acceleration: HardwareAccel,
    machine: Machine,
    test_media: dict[str, Path],
    media_root: Path,
    media_tools: MediaTools,
    tmp_path: Path,
) -> None:
    node = machine.render_node(128, "0x8086", "i915")
    device = "0" if acceleration is NVENC else node
    source = test_media["hevc_multi_mkv"]
    analysis = await analyze_file(source, allowed_roots=[media_root], tools=media_tools)
    browser = ClientCapabilities(
        containers=("mp4",),
        video_codecs=(VideoCodecSupport(codec="h264"),),
        audio_codecs=(AudioCodecSupport(codec="aac"),),
    )
    decision = decide_playback(analysis, browser, PlaybackRequest(audio_stream_index=2))
    assert decision.mode is PlaybackMode.TRANSCODE
    output = tmp_path / "hls"
    output.mkdir()

    def build(encoder: VideoEncoder) -> Any:
        return build_hls_command(
            source,
            analysis,
            decision,
            output,
            allowed_roots=[media_root],
            tools=media_tools,
            video_encoder=encoder,
        )

    settings = HardwareSettings(acceleration=acceleration)
    hardware = VideoEncoder(codec="h264", acceleration=acceleration, device=device)
    with pytest.raises(TranscodeError) as caught:
        await run_ffmpeg(build(hardware), time_limit=60)
    assert caught.value.detail

    software = cpu_fallback(hardware, settings)
    assert software == VideoEncoder(codec="h264")
    await run_ffmpeg(build(software), time_limit=60)
    playlist = (output / HLS_PLAYLIST).read_text(encoding="utf-8")
    assert playlist.endswith("#EXT-X-ENDLIST\n")
    assert "segment_00000.m4s" in playlist
