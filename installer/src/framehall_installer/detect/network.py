"""Network interfaces, addresses, default route and host name.

``ip -json`` (iproute2, installed on every regular Debian system) is the
primary source. Without it (minimal images, containers) the kernel's own
tables are used: interface names and states from ``/sys/class/net``, IPv4
addresses from ``/proc/net/fib_trie`` matched to ``/proc/net/route``, IPv6
addresses from ``/proc/net/if_inet6``.
"""

from __future__ import annotations

import ipaddress
import json
import re
import struct
from dataclasses import dataclass

from framehall_installer.detect.errors import ParseError
from framehall_installer.detect.host import Host

IP_ADDR_ARGV = ("ip", "-json", "address", "show")
IP_ROUTE_ARGV = ("ip", "-json", "route", "show", "default")
HOSTNAME_PATH = "/proc/sys/kernel/hostname"
SYS_CLASS_NET = "/sys/class/net"
PROC_ROUTE = "/proc/net/route"
PROC_FIB_TRIE = "/proc/net/fib_trie"
PROC_IF_INET6 = "/proc/net/if_inet6"

# Interfaces created by container runtimes, hypervisors and VPNs.
_CONTAINER_PREFIXES = ("docker", "br-", "veth", "virbr", "lxcbr", "lxdbr", "cni", "flannel", "cali")
_VPN_PREFIXES = ("tailscale", "wg", "tun", "tap", "zt")


@dataclass(frozen=True, slots=True, kw_only=True)
class Address:
    address: str
    prefix_length: int | None
    family: str
    kind: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Interface:
    name: str
    state: str | None
    mac: str | None
    kind: str
    addresses: tuple[Address, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class NetworkInfo:
    hostname: str | None
    interfaces: tuple[Interface, ...]
    default_gateway: str | None
    default_interface: str | None
    source: str

    @property
    def lan_addresses(self) -> tuple[str, ...]:
        """Addresses other devices can use to reach this host.

        Loopback, link-local, container bridge and VPN addresses are left out.
        """
        return tuple(
            address.address
            for interface in self.interfaces
            if interface.kind in ("ethernet", "wireless", "other")
            for address in interface.addresses
            if address.kind in ("private", "global", "other")
        )


def classify_address(text: str) -> str:
    """``loopback``, ``link_local``, ``private`` (RFC 1918, ULA), ``global`` or ``other``."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return "other"
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "link_local"
    if ip.version == 6 and ip in ipaddress.ip_network("fc00::/7"):
        return "private"
    if ip.version == 4 and any(
        ip in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        return "private"
    if ip.is_global:
        return "global"
    return "other"


def classify_interface(name: str, link_type: str | None = None, wireless: bool = False) -> str:
    if link_type == "loopback" or name == "lo":
        return "loopback"
    if name.startswith(_CONTAINER_PREFIXES):
        return "container"
    if name.startswith(_VPN_PREFIXES):
        return "vpn"
    if wireless or name.startswith("wl"):
        return "wireless"
    if link_type in (None, "ether"):
        return "ethernet"
    return "other"


def _address(text: str, prefix: int | None) -> Address:
    family = "ipv6" if ":" in text else "ipv4"
    return Address(address=text, prefix_length=prefix, family=family, kind=classify_address(text))


def parse_ip_addr(text: str) -> tuple[Interface, ...]:
    """Parse ``ip -json address show``."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        msg = f"ip did not print JSON: {exc.msg}"
        raise ParseError(msg) from exc
    if not isinstance(data, list):
        msg = "ip printed unexpected JSON"
        raise ParseError(msg)
    interfaces = []
    for entry in data:
        if not isinstance(entry, dict) or "ifname" not in entry:
            continue
        addresses = tuple(
            _address(str(info["local"]), info.get("prefixlen"))
            for info in entry.get("addr_info", [])
            if isinstance(info, dict) and info.get("local")
        )
        state = entry.get("operstate")
        interfaces.append(
            Interface(
                name=str(entry["ifname"]),
                state=str(state).lower() if state else None,
                mac=entry.get("address"),
                kind=classify_interface(str(entry["ifname"]), entry.get("link_type")),
                addresses=addresses,
            )
        )
    return tuple(interfaces)


def parse_ip_route_default(text: str) -> tuple[str | None, str | None]:
    """Gateway and device of the first default route from ``ip -json route show default``."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        msg = f"ip did not print JSON: {exc.msg}"
        raise ParseError(msg) from exc
    if isinstance(data, list):
        for route in data:
            if isinstance(route, dict) and route.get("dst") == "default":
                return route.get("gateway"), route.get("dev")
    return None, None


def _hex_to_ipv4(value: str) -> ipaddress.IPv4Address:
    """/proc/net/route stores IPv4 addresses as little-endian hex."""
    return ipaddress.IPv4Address(struct.unpack("<I", bytes.fromhex(value))[0])


def parse_proc_route(text: str) -> list[tuple[str, ipaddress.IPv4Network | None, str | None]]:
    """Routes from /proc/net/route as (interface, connected network or None, gateway or None)."""
    routes: list[tuple[str, ipaddress.IPv4Network | None, str | None]] = []
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        iface, destination, gateway, mask = fields[0], fields[1], fields[2], fields[7]
        try:
            dest_ip, gw_ip, mask_ip = (_hex_to_ipv4(v) for v in (destination, gateway, mask))
        except (ValueError, struct.error):
            continue
        if int(dest_ip) == 0 and int(mask_ip) == 0:
            routes.append((iface, None, str(gw_ip)))
        elif int(gw_ip) == 0:
            network = ipaddress.IPv4Network(f"{dest_ip}/{mask_ip}", strict=False)
            routes.append((iface, network, None))
    return routes


def parse_fib_trie_local(text: str) -> list[str]:
    """Local IPv4 addresses (``/32 host LOCAL`` entries) from /proc/net/fib_trie."""
    addresses: list[str] = []
    last: str | None = None
    for line in text.splitlines():
        match = re.search(r"\|--\s+(\d+\.\d+\.\d+\.\d+)", line)
        if match:
            last = match.group(1)
            continue
        if last and re.search(r"/32 host LOCAL", line) and last not in addresses:
            addresses.append(last)
    return addresses


def parse_if_inet6(text: str) -> list[tuple[str, str, int]]:
    """(interface, address, prefix length) from /proc/net/if_inet6."""
    entries = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 6 or len(fields[0]) != 32:
            continue
        address = str(ipaddress.IPv6Address(bytes.fromhex(fields[0])))
        entries.append((fields[5], address, int(fields[2], 16)))
    return entries


def _from_kernel_tables(host: Host) -> tuple[tuple[Interface, ...], str | None, str | None]:
    names = host.list_dir(SYS_CLASS_NET)
    if names is None:
        msg = f"neither ip nor {SYS_CLASS_NET} is available"
        raise ParseError(msg)
    routes = parse_proc_route(host.read_text(PROC_ROUTE) or "")
    ipv4_local = parse_fib_trie_local(host.read_text(PROC_FIB_TRIE) or "")
    ipv6 = parse_if_inet6(host.read_text(PROC_IF_INET6) or "")

    per_interface: dict[str, list[Address]] = {name: [] for name in names}
    for text in ipv4_local:
        ip = ipaddress.IPv4Address(text)
        if ip.is_loopback:
            per_interface.setdefault("lo", []).append(_address(text, 8))
            continue
        for iface, network, _gateway in routes:
            if network is not None and ip in network:
                per_interface.setdefault(iface, []).append(_address(text, network.prefixlen))
                break
    for iface, text, prefix in ipv6:
        per_interface.setdefault(iface, []).append(_address(text, prefix))

    interfaces = []
    for name in names:
        base = f"{SYS_CLASS_NET}/{name}"
        state = (host.read_text(f"{base}/operstate") or "").strip() or None
        mac = (host.read_text(f"{base}/address") or "").strip() or None
        link_type = "loopback" if (host.read_text(f"{base}/type") or "").strip() == "772" else None
        interfaces.append(
            Interface(
                name=name,
                state=state,
                mac=mac,
                kind=classify_interface(name, link_type, host.exists(f"{base}/wireless")),
                addresses=tuple(per_interface.get(name, [])),
            )
        )
    gateway = next((gw for iface, net, gw in routes if net is None), None)
    device = next((iface for iface, net, gw in routes if net is None), None)
    return tuple(interfaces), gateway, device


def detect_network(host: Host) -> NetworkInfo:
    hostname = (host.read_text(HOSTNAME_PATH) or "").strip() or None
    addr = host.run(IP_ADDR_ARGV)
    if addr is not None and addr.ok:
        interfaces = parse_ip_addr(addr.stdout)
        route = host.run(IP_ROUTE_ARGV)
        gateway, device = (None, None)
        if route is not None and route.ok:
            gateway, device = parse_ip_route_default(route.stdout)
        return NetworkInfo(
            hostname=hostname,
            interfaces=interfaces,
            default_gateway=gateway,
            default_interface=device,
            source="ip",
        )
    interfaces, gateway, device = _from_kernel_tables(host)
    return NetworkInfo(
        hostname=hostname,
        interfaces=interfaces,
        default_gateway=gateway,
        default_interface=device,
        source="kernel",
    )
