"""Detect the server's own addresses and attached networks (Linux).

The Source Manager refuses these as destinations (see
:class:`framehall.sources.urls.NetworkRules`): inside Docker they are the
FRAMEHALL service network and the host gateway. Detection reads
``/proc/net`` and needs no extra privileges; on other systems it finds
nothing and logs a warning, and only the static rules apply.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from pathlib import Path
from typing import Final

import structlog

from framehall.sources.urls import IPAddress, IPNetwork, NetworkRules

log = structlog.get_logger(__name__)

PROC_NET: Final = Path("/proc/net")


def _hex_le_ipv4(value: str) -> ipaddress.IPv4Address:
    return ipaddress.IPv4Address(int(value, 16).to_bytes(4, "little"))


def parse_route(text: str) -> frozenset[IPNetwork]:
    """Directly connected IPv4 networks from ``/proc/net/route``."""
    networks: set[IPNetwork] = set()
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        destination, gateway, mask = fields[1], fields[2], fields[7]
        try:
            if int(gateway, 16) != 0 or int(destination, 16) == 0:
                continue
            network = ipaddress.IPv4Network(
                f"{_hex_le_ipv4(destination)}/{_hex_le_ipv4(mask)}", strict=False
            )
        except ValueError:
            continue
        networks.add(network)
    return frozenset(networks)


def parse_gateways(text: str) -> frozenset[IPAddress]:
    """IPv4 next hops (the default gateway and other routers) from ``/proc/net/route``."""
    gateways: set[IPAddress] = set()
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        try:
            if int(fields[2], 16) == 0:
                continue
            gateways.add(_hex_le_ipv4(fields[2]))
        except ValueError:
            continue
    return frozenset(gateways)


def detect_gateways(proc_net: Path = PROC_NET) -> frozenset[IPAddress]:
    """The routers this machine or container sends traffic through (IPv4)."""
    route = _read(proc_net / "route")
    return parse_gateways(route) if route is not None else frozenset()


def parse_fib_trie(text: str) -> frozenset[IPAddress]:
    """The server's own IPv4 addresses from ``/proc/net/fib_trie``."""
    addresses: set[IPAddress] = set()
    last: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|--"):
            last = stripped[3:].strip()
        elif stripped == "/32 host LOCAL" and last is not None:
            try:
                addresses.add(ipaddress.IPv4Address(last))
            except ValueError:
                continue
    return frozenset(addresses)


def parse_if_inet6(text: str) -> tuple[frozenset[IPAddress], frozenset[IPNetwork]]:
    """Own IPv6 addresses and their networks from ``/proc/net/if_inet6``."""
    addresses: set[IPAddress] = set()
    networks: set[IPNetwork] = set()
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 6 or len(fields[0]) != 32:
            continue
        try:
            address = ipaddress.IPv6Address(int(fields[0], 16))
            prefix = int(fields[2], 16)
            network = ipaddress.IPv6Network(f"{address}/{prefix}", strict=False)
        except ValueError:
            continue
        addresses.add(address)
        if prefix > 0:
            networks.add(network)
    return frozenset(addresses), frozenset(networks)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii", errors="replace")
    except OSError:
        return None


def detect(proc_net: Path = PROC_NET) -> tuple[frozenset[IPAddress], frozenset[IPNetwork]]:
    """Own addresses and attached networks of this machine or container."""
    own: set[IPAddress] = set()
    connected: set[IPNetwork] = set()
    found = False
    if (route := _read(proc_net / "route")) is not None:
        connected |= parse_route(route)
        found = True
    if (trie := _read(proc_net / "fib_trie")) is not None:
        own |= parse_fib_trie(trie)
        found = True
    if (inet6 := _read(proc_net / "if_inet6")) is not None:
        addresses, networks = parse_if_inet6(inet6)
        own |= addresses
        connected |= networks
        found = True
    if not found:
        log.warning("source_network_detection_unavailable")
    return frozenset(own), frozenset(connected)


def detect_network_rules(
    *,
    local_networks: Iterable[IPNetwork] = (),
    local_hosts: Iterable[str] = (),
    local_ports: Iterable[int] | None = None,
    denied_networks: Iterable[IPNetwork] = (),
    proc_net: Path = PROC_NET,
) -> NetworkRules:
    """Network rules from administrator settings plus detected facts."""
    own, connected = detect(proc_net)
    defaults = NetworkRules()
    return NetworkRules(
        local_networks=frozenset(local_networks),
        local_hosts=frozenset(host.lower().rstrip(".") for host in local_hosts),
        local_ports=frozenset(local_ports) if local_ports is not None else defaults.local_ports,
        denied_networks=frozenset(denied_networks),
        own_addresses=own,
        connected_networks=connected,
    )
