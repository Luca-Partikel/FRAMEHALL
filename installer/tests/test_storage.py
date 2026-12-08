from __future__ import annotations

import pytest

from framehall_installer.detect.errors import ParseError
from framehall_installer.detect.host import DiskUsage
from framehall_installer.detect.storage import (
    FINDMNT_ARGV,
    LSBLK_ARGV,
    Mount,
    detect_block_devices,
    detect_mounts,
    mount_for_path,
    parse_findmnt,
    parse_lsblk,
    space_for_path,
    storage_mounts,
)
from tests.helpers import make_host, recorded_command, tool_output

# Hand-written in the format of util-linux before 2.37 printed JSON numbers
# and booleans: everything as strings, a single "mountpoint".
OLD_STYLE_LSBLK = """{
   "blockdevices": [
      {"name": "sda", "kname": "sda", "path": "/dev/sda", "type": "disk", "size": "4000787030016",
       "rota": "1", "rm": "0", "ro": "0", "model": "WDC WD40EFRX-68N32N0", "tran": "sata",
       "fstype": null, "mountpoint": null,
       "children": [
          {"name": "sda1", "kname": "sda1", "path": "/dev/sda1", "type": "part",
           "size": "4000785104896", "rota": "1", "rm": "0", "ro": "0", "model": null,
           "tran": null, "fstype": "ext4", "mountpoint": "/mnt/media"}
       ]}
   ]
}"""


def _mount(target: str, fstype: str = "ext4", options: str = "rw") -> Mount:
    return Mount(
        target=target,
        source="/dev/sda1",
        fstype=fstype,
        options=tuple(options.split(",")),
        size_bytes=None,
        available_bytes=None,
        used_bytes=None,
    )


def test_lsblk_util_linux_2_39() -> None:
    devices = parse_lsblk(tool_output("lsblk-util-linux-2.39.json"))
    by_name = {device.name: device for device in devices}
    vda = by_name["vda"]
    assert vda.type == "disk"
    assert vda.size_bytes == 274877906944
    assert vda.rotational is True
    assert vda.transport == "virtio"
    assert set(vda.mountpoints) == {"/", "/var/lib/docker"}
    assert by_name["zram0"].mountpoints == ()


@pytest.mark.parametrize(
    "system", ["debian-12-minimal.json", "debian-13-docker.json", "ubuntu-22.04-minimal.json"]
)
def test_lsblk_recorded_versions(system: str) -> None:
    result = recorded_command(system, LSBLK_ARGV)
    assert result["returncode"] == 0
    devices = parse_lsblk(result["stdout"])
    assert any(device.type == "disk" and device.size_bytes for device in devices)


def test_lsblk_old_style_strings_and_children() -> None:
    (disk,) = parse_lsblk(OLD_STYLE_LSBLK)
    assert disk.size_bytes == 4000787030016
    assert disk.rotational is True
    assert disk.removable is False
    assert disk.model == "WDC WD40EFRX-68N32N0"
    (part,) = disk.children
    assert part.fstype == "ext4"
    assert part.mountpoints == ("/mnt/media",)


def test_lsblk_garbage() -> None:
    with pytest.raises(ParseError):
        parse_lsblk("lsblk: unknown column: MOUNTPOINTS")
    with pytest.raises(ParseError):
        parse_lsblk("[]")


def test_lsblk_missing_or_failing() -> None:
    with pytest.raises(ParseError, match="not installed"):
        detect_block_devices(make_host(commands={LSBLK_ARGV: None}))
    with pytest.raises(ParseError, match="unknown column"):
        detect_block_devices(
            make_host(commands={LSBLK_ARGV: (1, "", "lsblk: unknown column: MOUNTPOINTS")})
        )


def test_findmnt_recorded() -> None:
    result = recorded_command("debian-13-docker.json", FINDMNT_ARGV)
    mounts = parse_findmnt(result["stdout"])
    root = next(mount for mount in mounts if mount.target == "/")
    assert root.fstype == "overlay"
    assert root.size_bytes is not None
    assert root.available_bytes is not None
    # Pseudo filesystems and the container root are not user storage.
    kept = {mount.fstype for mount in storage_mounts(mounts)}
    assert not kept & {"proc", "sysfs", "tmpfs", "overlay", "cgroup2", "devpts", "mqueue"}


def test_storage_mount_flags() -> None:
    mounts = (
        _mount("/", "ext4"),
        _mount("/srv/media", "nfs4"),
        _mount("/mnt/usb", "exfat"),
        _mount("/mnt/backup", "ext4", "ro,relatime"),
        _mount("/var/lib/docker/rootfs/overlayfs/abc", "ext4"),
        _mount("/snap/core22/1234", "squashfs"),
    )
    kept = storage_mounts(mounts)
    assert [mount.target for mount in kept] == ["/", "/srv/media", "/mnt/usb", "/mnt/backup"]
    assert kept[1].network
    assert not kept[2].unix_permissions
    assert kept[3].read_only
    assert not kept[0].read_only


def test_mount_for_path() -> None:
    mounts = (_mount("/"), _mount("/srv"), _mount("/srv/framehall/media"), _mount("/srvx"))
    assert mount_for_path(mounts, "/srv/framehall/config") == mounts[1]
    assert mount_for_path(mounts, "/srv/framehall/media/movies") == mounts[2]
    assert mount_for_path(mounts, "/srvx/a") == mounts[3]
    assert mount_for_path(mounts, "/home/user") == mounts[0]
    assert mount_for_path((), "/srv") is None


def test_space_for_path_walks_up_to_existing_parent() -> None:
    host = make_host(
        exists={"/srv/framehall": False, "/srv": True}, disk_usage={"/srv": (1000, 400, 600)}
    )
    space = space_for_path(host, "/srv/framehall", (_mount("/"),))
    assert space is not None
    assert space.measured_at == "/srv"
    assert space.usage == DiskUsage(1000, 400, 600)
    assert space.mount is not None
    assert space.mount.target == "/"


def test_space_for_path_unknown() -> None:
    host = make_host(exists={"/srv/framehall": False, "/srv": False, "/": False})
    assert space_for_path(host, "/srv/framehall", ()) is None


def test_findmnt_missing() -> None:
    with pytest.raises(ParseError, match="not installed"):
        detect_mounts(make_host(commands={FINDMNT_ARGV: None}))
