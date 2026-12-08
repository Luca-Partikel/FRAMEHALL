"""Listening TCP ports and conflicts with the ports FRAMEHALL needs.

``ss`` (iproute2) also names the owning process when run as root. Without
it, ``/proc/net/tcp`` and ``/proc/net/tcp6`` list the listening sockets.
"""

from __future__ import annotations

import ipaddress
import re
import struct
from collections.abc import Iterable
from dataclasses import dataclass

from framehall_installer.detect.host import Host

SS_ARGV = ("ss", "--no-header", "--tcp", "--listening", "--numeric", "--processes")
PROC_TCP = "/proc/net/tcp"
PROC_TCP6 = "/proc/net/tcp6"
TCP_LISTEN_STATE = "0A"

# HTTP and HTTPS for a managed reverse proxy, 8080 for Core without one.
DEFAULT_PORTS = (80, 443, 8080)

_PROCESS_RE = re.compile(r'\("([^"]+)",pid=(\d+)')


@dataclass(frozen=True, slots=True, kw_only=True)
class Listener:
    address: str
    port: int
    process: str | None
    pid: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PortConflict:
    port: int
    listeners: tuple[Listener, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class PortsInfo:
    listeners: tuple[Listener, ...]
    conflicts: tuple[PortConflict, ...]
    source: str


def _split_host_port(text: str) -> tuple[str, int] | None:
    host, sep, port = text.rpartition(":")
    if not sep or not port.isdigit():
        return None
    host = host.strip("[]")
    host = host.split("%", 1)[0]  # "127.0.0.53%lo"
    return host, int(port)


def parse_ss(text: str) -> tuple[Listener, ...]:
    """Parse ``ss -H -t -l -n -p``: State Recv-Q Send-Q Local Peer [Process]."""
    listeners = []
    for line in text.splitlines():
        fields = line.split(None, 5)
        if len(fields) < 5 or fields[0] != "LISTEN":
            continue
        parsed = _split_host_port(fields[3])
        if parsed is None:
            continue
        process = pid = None
        if len(fields) == 6:
            match = _PROCESS_RE.search(fields[5])
            if match:
                process, pid = match.group(1), int(match.group(2))
        listeners.append(Listener(address=parsed[0], port=parsed[1], process=process, pid=pid))
    return tuple(listeners)


def _decode_proc_address(value: str) -> str:
    """Kernel hex address: IPv4 one little-endian word, IPv6 four of them."""
    raw = bytes.fromhex(value)
    if len(raw) == 4:
        return str(ipaddress.IPv4Address(struct.unpack("<I", raw)[0]))
    words = struct.unpack("<4I", raw)
    return str(ipaddress.IPv6Address(b"".join(struct.pack(">I", word) for word in words)))


def parse_proc_net_tcp(text: str) -> tuple[Listener, ...]:
    """Listening sockets from /proc/net/tcp or /proc/net/tcp6."""
    listeners = []
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 4 or fields[3] != TCP_LISTEN_STATE:
            continue
        address, _, port = fields[1].partition(":")
        try:
            listeners.append(
                Listener(
                    address=_decode_proc_address(address),
                    port=int(port, 16),
                    process=None,
                    pid=None,
                )
            )
        except (ValueError, struct.error):
            continue
    return tuple(listeners)


def find_conflicts(listeners: Iterable[Listener], ports: Iterable[int]) -> tuple[PortConflict, ...]:
    """Ports in use. Any listener counts: binding 0.0.0.0 fails while 127.0.0.1 holds the port."""
    by_port: dict[int, list[Listener]] = {}
    for listener in listeners:
        by_port.setdefault(listener.port, []).append(listener)
    return tuple(
        PortConflict(port=port, listeners=tuple(by_port[port]))
        for port in sorted(set(ports))
        if port in by_port
    )


def _unique(listeners: Iterable[Listener]) -> tuple[Listener, ...]:
    seen: dict[tuple[str, int], Listener] = {}
    for listener in listeners:
        key = (listener.address, listener.port)
        if key not in seen or (seen[key].process is None and listener.process is not None):
            seen[key] = listener
    return tuple(sorted(seen.values(), key=lambda item: (item.port, item.address)))


def detect_ports(host: Host, ports: Iterable[int] = DEFAULT_PORTS) -> PortsInfo:
    wanted = tuple(ports)
    result = host.run(SS_ARGV)
    if result is not None and result.ok:
        listeners = _unique(parse_ss(result.stdout))
        source = "ss"
    else:
        found: list[Listener] = []
        for path in (PROC_TCP, PROC_TCP6):
            text = host.read_text(path)
            if text is not None:
                found.extend(parse_proc_net_tcp(text))
        listeners = _unique(found)
        source = "proc"
    return PortsInfo(
        listeners=listeners, conflicts=find_conflicts(listeners, wanted), source=source
    )
