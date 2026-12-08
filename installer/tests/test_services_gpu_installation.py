from __future__ import annotations

from framehall_installer.detect.gpu import NVIDIA_SMI_ARGV, detect_gpus, parse_nvidia_smi
from framehall_installer.detect.installation import (
    DOCKER_PS_ARGV,
    DOCKER_VOLUMES_ARGV,
    detect_existing_installation,
    parse_docker_ps,
)
from framehall_installer.detect.services import (
    CADDY_VERSION_ARGV,
    CADDYFILE_PATH,
    SERVICE_UNITS,
    SYSTEMCTL_ARGV,
    detect_caddy,
    detect_services,
    parse_systemctl_is_active,
)
from framehall_installer.detect.versions import Version
from tests.helpers import make_host

DRM = "/sys/class/drm"


def test_systemctl_states() -> None:
    text = "active\ninactive\ninactive\nactive\ninactive\ninactive\n"
    states = parse_systemctl_is_active(text, SERVICE_UNITS)
    assert [(s.unit, s.state) for s in states if s.state == "active"] == [
        ("docker", "active"),
        ("apache2", "active"),
    ]
    # Without systemd the output does not match the units.
    assert parse_systemctl_is_active("offline\n", SERVICE_UNITS) == ()
    assert detect_services(make_host(commands={SYSTEMCTL_ARGV: None})) == ()


def test_caddy() -> None:
    host = make_host(
        commands={CADDY_VERSION_ARGV: (0, "v2.10.2 h1:abc=\n", "")}, exists={CADDYFILE_PATH: True}
    )
    caddy = detect_caddy(host)
    assert caddy.installed
    assert caddy.version == Version(2, 10, 2)
    assert caddy.caddyfile_present
    absent = detect_caddy(make_host(commands={CADDY_VERSION_ARGV: None}))
    assert not absent.installed
    assert absent.version is None


def test_intel_and_nvidia_gpus() -> None:
    # Hand-written sysfs layout: an Intel iGPU (i915) and an NVIDIA card.
    host = make_host(
        dirs={
            DRM: ["card0", "card0-HDMI-A-1", "card1", "renderD128", "renderD129", "version"],
            f"{DRM}/card0/device/drm": ["card0", "renderD128"],
            f"{DRM}/card1/device/drm": ["card1", "renderD129"],
        },
        files={
            f"{DRM}/card0/device/vendor": "0x8086\n",
            f"{DRM}/card0/device/device": "0x46a6\n",
            f"{DRM}/card1/device/vendor": "0x10de\n",
            f"{DRM}/card1/device/device": "0x2504\n",
        },
        links={
            f"{DRM}/card0/device/driver": "../../../../bus/pci/drivers/i915",
            f"{DRM}/card1/device/driver": "../../../../bus/pci/drivers/nvidia",
        },
        commands={NVIDIA_SMI_ARGV: (0, "NVIDIA GeForce RTX 3060, 550.54.14, 12288\n", "")},
        exists={"/dev/nvidiactl": True},
    )
    gpu = detect_gpus(host)
    assert [(d.card, d.vendor, d.driver, d.render_node) for d in gpu.devices] == [
        ("card0", "Intel", "i915", "/dev/dri/renderD128"),
        ("card1", "NVIDIA", "nvidia", "/dev/dri/renderD129"),
    ]
    assert gpu.nvidia[0].memory_mib == 12288
    assert gpu.nvidia_device_nodes
    assert gpu.acceleration_candidates == ("qsv", "vaapi", "nvenc")


def test_nouveau_is_no_nvenc_candidate() -> None:
    host = make_host(
        dirs={DRM: ["card0"], f"{DRM}/card0/device/drm": ["card0", "renderD128"]},
        files={f"{DRM}/card0/device/vendor": "0x10de\n", f"{DRM}/card0/device/device": "0x1c82\n"},
        links={f"{DRM}/card0/device/driver": "../../../../bus/pci/drivers/nouveau"},
        commands={NVIDIA_SMI_ARGV: None},
    )
    gpu = detect_gpus(host)
    assert gpu.devices[0].driver == "nouveau"
    assert gpu.acceleration_candidates == ()


def test_no_gpu() -> None:
    gpu = detect_gpus(make_host(dirs={DRM: None}, commands={NVIDIA_SMI_ARGV: None}))
    assert gpu.devices == ()
    assert gpu.acceleration_candidates == ()


def test_nvidia_smi_parsing() -> None:
    assert parse_nvidia_smi("Tesla T4, 535.183.01, [N/A]\n\n")[0].memory_mib is None


def test_existing_installation() -> None:
    # Hand-written docker ps line in the {{json .}} format.
    ps_line = (
        '{"Command":"\\"framehall serve\\"","Image":"ghcr.io/luca-partikel/framehall-core:0.1.0",'
        '"Names":"framehall-core-1","State":"running","Status":"Up 2 hours"}\n'
    )
    host = make_host(
        dirs={"/srv/framehall": ["backups", "config", "database", "lost+found", "media"]},
        commands={
            DOCKER_PS_ARGV: (0, ps_line, ""),
            DOCKER_VOLUMES_ARGV: (0, "framehall_valkey-data\n", ""),
        },
    )
    existing = detect_existing_installation(host, docker_running=True)
    assert existing.found
    assert existing.directories == ("config", "database", "media", "backups")
    assert existing.containers[0].name == "framehall-core-1"
    assert existing.volumes == ("framehall_valkey-data",)

    fresh = detect_existing_installation(
        make_host(dirs={"/srv/framehall": None}), docker_running=False
    )
    assert not fresh.found
    assert not fresh.data_root_exists


def test_docker_ps_skips_garbage() -> None:
    assert parse_docker_ps("not json\n\n[1]\n") == ()
