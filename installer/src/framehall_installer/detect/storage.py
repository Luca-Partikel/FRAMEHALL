"""Block devices, mounted filesystems and free space."""

from __future__ import annotations

import json
import posixpath
from dataclasses import dataclass
from typing import Any

from framehall_installer.detect.errors import ParseError
from framehall_installer.detect.host import DiskUsage, Host

LSBLK_ARGV = (
    "lsblk",
    "--json",
    "--bytes",
    "--output",
    "NAME,KNAME,PATH,TYPE,SIZE,ROTA,RM,RO,MODEL,TRAN,FSTYPE,MOUNTPOINTS",
)
FINDMNT_ARGV = (
    "findmnt",
    "--json",
    "--list",
    "--bytes",
    "--output",
    "TARGET,SOURCE,FSTYPE,OPTIONS,SIZE,AVAIL,USED",
)

# Kernel and virtual filesystems that never hold FRAMEHALL data.
PSEUDO_FILESYSTEMS = frozenset(
    {
        "autofs",
        "binfmt_misc",
        "bpf",
        "cgroup",
        "cgroup2",
        "configfs",
        "debugfs",
        "devpts",
        "devtmpfs",
        "efivarfs",
        "fuse.gvfsd-fuse",
        "fuse.lxcfs",
        "fuse.portal",
        "fusectl",
        "hugetlbfs",
        "mqueue",
        "nsfs",
        "overlay",
        "proc",
        "pstore",
        "ramfs",
        "rpc_pipefs",
        "securityfs",
        "squashfs",
        "sysfs",
        "tmpfs",
        "tracefs",
    }
)
# Mounts that belong to container runtimes or snaps, not to the user's storage.
IGNORED_TARGET_PREFIXES = ("/var/lib/docker/", "/run/docker/", "/snap/", "/var/snap/")

NETWORK_FILESYSTEMS = frozenset(
    {"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "ceph", "glusterfs", "fuse.sshfs", "fuse.rclone"}
)
# Filesystems without Unix ownership and modes: unsuitable for the database
# and configuration, workable for media with the right mount options.
NO_UNIX_PERMISSIONS = frozenset({"vfat", "msdos", "exfat", "ntfs", "fuseblk"})


@dataclass(frozen=True, slots=True, kw_only=True)
class BlockDevice:
    name: str
    path: str | None
    type: str
    size_bytes: int | None
    rotational: bool | None
    removable: bool | None
    read_only: bool | None
    model: str | None
    transport: str | None
    fstype: str | None
    mountpoints: tuple[str, ...]
    children: tuple[BlockDevice, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Mount:
    target: str
    source: str | None
    fstype: str
    options: tuple[str, ...]
    size_bytes: int | None
    available_bytes: int | None
    used_bytes: int | None

    @property
    def read_only(self) -> bool:
        return "ro" in self.options

    @property
    def network(self) -> bool:
        return self.fstype in NETWORK_FILESYSTEMS

    @property
    def unix_permissions(self) -> bool:
        return self.fstype not in NO_UNIX_PERMISSIONS


@dataclass(frozen=True, slots=True, kw_only=True)
class PathSpace:
    """Free space for a path that may not exist yet (measured at its nearest existing parent)."""

    path: str
    measured_at: str
    usage: DiskUsage
    mount: Mount | None


def _as_int(value: Any) -> int | None:
    """lsblk and findmnt print numbers as JSON numbers or strings, depending on version."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value in ("1", 1):
        return True
    if value in ("0", 0):
        return False
    return None


def _as_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _block_device(data: dict[str, Any]) -> BlockDevice:
    raw_mounts = data.get("mountpoints")
    if raw_mounts is None and "mountpoint" in data:
        raw_mounts = [data["mountpoint"]]
    mountpoints = tuple(m for m in (raw_mounts or []) if isinstance(m, str) and m)
    return BlockDevice(
        name=str(data.get("name", "")),
        path=_as_str(data.get("path")),
        type=str(data.get("type", "")),
        size_bytes=_as_int(data.get("size")),
        rotational=_as_bool(data.get("rota")),
        removable=_as_bool(data.get("rm")),
        read_only=_as_bool(data.get("ro")),
        model=_as_str(data.get("model")),
        transport=_as_str(data.get("tran")),
        fstype=_as_str(data.get("fstype")),
        mountpoints=mountpoints,
        children=tuple(_block_device(child) for child in data.get("children", [])),
    )


def _load_json(text: str, tool: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        msg = f"{tool} did not print JSON: {exc.msg}"
        raise ParseError(msg) from exc
    if not isinstance(data, dict):
        msg = f"{tool} printed unexpected JSON"
        raise ParseError(msg)
    return data


def parse_lsblk(text: str) -> tuple[BlockDevice, ...]:
    data = _load_json(text, "lsblk")
    return tuple(_block_device(device) for device in data.get("blockdevices", []))


def parse_findmnt(text: str) -> tuple[Mount, ...]:
    data = _load_json(text, "findmnt")
    mounts = []
    for entry in data.get("filesystems", []):
        target = _as_str(entry.get("target"))
        if target is None:
            continue
        mounts.append(
            Mount(
                target=target,
                source=_as_str(entry.get("source")),
                fstype=_as_str(entry.get("fstype")) or "unknown",
                options=tuple((_as_str(entry.get("options")) or "").split(",")),
                size_bytes=_as_int(entry.get("size")),
                available_bytes=_as_int(entry.get("avail")),
                used_bytes=_as_int(entry.get("used")),
            )
        )
    return tuple(mounts)


def is_storage_mount(mount: Mount) -> bool:
    """Whether a mount can hold user data (not a pseudo or runtime filesystem)."""
    if mount.fstype in PSEUDO_FILESYSTEMS:
        return False
    return not mount.target.startswith(IGNORED_TARGET_PREFIXES)


def storage_mounts(mounts: tuple[Mount, ...]) -> tuple[Mount, ...]:
    return tuple(mount for mount in mounts if is_storage_mount(mount))


def mount_for_path(mounts: tuple[Mount, ...], path: str) -> Mount | None:
    """The mount that holds ``path``: the last-mounted entry with the longest matching target."""
    path = posixpath.normpath(path)
    best: Mount | None = None
    for mount in mounts:
        target = mount.target
        contains = path == target or path.startswith(target.rstrip("/") + "/")
        # Later entries in the mount table shadow earlier ones at the same target.
        if contains and (best is None or len(target) >= len(best.target)):
            best = mount
    return best


def detect_block_devices(host: Host) -> tuple[BlockDevice, ...]:
    result = host.run(LSBLK_ARGV)
    if result is None:
        msg = "lsblk is not installed (package util-linux)"
        raise ParseError(msg)
    if not result.ok:
        msg = f"lsblk failed: {result.stderr.strip() or result.returncode}"
        raise ParseError(msg)
    return parse_lsblk(result.stdout)


def detect_mounts(host: Host) -> tuple[Mount, ...]:
    result = host.run(FINDMNT_ARGV)
    if result is None:
        msg = "findmnt is not installed (package mount)"
        raise ParseError(msg)
    if not result.ok:
        msg = f"findmnt failed: {result.stderr.strip() or result.returncode}"
        raise ParseError(msg)
    return parse_findmnt(result.stdout)


def space_for_path(host: Host, path: str, mounts: tuple[Mount, ...]) -> PathSpace | None:
    """Free space where ``path`` would live, walking up to its nearest existing parent."""
    candidate = posixpath.normpath(path)
    while True:
        usage = host.disk_usage(candidate) if host.exists(candidate) else None
        if usage is not None:
            return PathSpace(
                path=path,
                measured_at=candidate,
                usage=usage,
                mount=mount_for_path(mounts, candidate),
            )
        if candidate == "/":
            return None
        candidate = posixpath.dirname(candidate)
