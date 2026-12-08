"""Detection of the server's own addresses and attached networks."""

from __future__ import annotations

import ipaddress
from pathlib import Path

from framehall.sources.netinfo import (
    detect,
    detect_gateways,
    detect_network_rules,
    parse_fib_trie,
    parse_gateways,
    parse_if_inet6,
    parse_route,
)
from framehall.sources.urls import NetworkScope, is_address_allowed

# Captured from a container attached to a Compose network (172.18.0.0/16)
# and the default bridge, with the host gateway 172.18.0.1.
ROUTE = """\
Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t010012AC\t0003\t0\t0\t0\t00000000\t0\t0\t0
eth0\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
eth1\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
broken\tzz\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
"""

FIB_TRIE = """\
Main:
  +-- 0.0.0.0/0 3 0 5
     |-- 0.0.0.0
        /0 universe UNICAST
     +-- 127.0.0.0/8 2 0 2
           |-- 127.0.0.1
              /32 host LOCAL
     +-- 172.18.0.0/16 2 0 2
           |-- 172.18.0.0
              /16 link UNICAST
           |-- 172.18.0.4
              /32 host LOCAL
        |-- 172.18.255.255
           /32 link BROADCAST
"""

IF_INET6 = """\
00000000000000000000000000000001 01 80 10 80       lo
fd4d6169707265000000000000000004 02 40 00 00     eth0
fe800000000000000042acfffe120004 02 40 20 80     eth0
"""


def test_parse_route_finds_connected_networks() -> None:
    assert parse_route(ROUTE) == {
        ipaddress.ip_network("172.18.0.0/16"),
        ipaddress.ip_network("172.17.0.0/16"),
    }


def test_parse_fib_trie_finds_own_addresses() -> None:
    assert parse_fib_trie(FIB_TRIE) == {
        ipaddress.ip_address("127.0.0.1"),
        ipaddress.ip_address("172.18.0.4"),
    }


def test_parse_if_inet6() -> None:
    addresses, networks = parse_if_inet6(IF_INET6 + "garbage line\n")
    assert ipaddress.ip_address("fd4d:6169:7072:6500::4") in addresses
    assert ipaddress.ip_network("fd4d:6169:7072:6500::/64") in networks
    assert ipaddress.ip_address("::1") in addresses


def test_detect_reads_proc_net(tmp_path: Path) -> None:
    (tmp_path / "route").write_text(ROUTE)
    (tmp_path / "fib_trie").write_text(FIB_TRIE)
    (tmp_path / "if_inet6").write_text(IF_INET6)
    own, connected = detect(tmp_path)
    assert ipaddress.ip_address("172.18.0.4") in own
    assert ipaddress.ip_network("172.18.0.0/16") in connected


def test_detect_without_proc_finds_nothing(tmp_path: Path) -> None:
    assert detect(tmp_path / "missing") == (frozenset(), frozenset())


def test_detected_rules_block_the_service_network_even_when_listed(tmp_path: Path) -> None:
    (tmp_path / "route").write_text(ROUTE)
    (tmp_path / "fib_trie").write_text(FIB_TRIE)
    rules = detect_network_rules(
        local_networks=[ipaddress.ip_network("192.168.1.0/24")],
        local_hosts=["NAS.Local."],
        proc_net=tmp_path,
    )
    assert rules.local_hosts == {"nas.local"}
    assert rules.local_ports == {80, 443}
    for address in ("172.18.0.2", "172.18.0.1", "172.17.0.1", "172.18.0.4"):
        assert not is_address_allowed(ipaddress.ip_address(address), NetworkScope.LOCAL, rules)
    assert is_address_allowed(ipaddress.ip_address("192.168.1.20"), NetworkScope.LOCAL, rules)


def test_routers_are_read_from_the_route_table(tmp_path: Path) -> None:
    assert parse_gateways(ROUTE) == {ipaddress.ip_address("172.18.0.1")}
    assert parse_gateways(ROUTE + "eth2\t00000000\tzzzz\t0003\t0\t0\t0\t00000000\n") == {
        ipaddress.ip_address("172.18.0.1")
    }
    assert parse_gateways("") == frozenset()
    (tmp_path / "route").write_text(ROUTE)
    assert detect_gateways(tmp_path) == {ipaddress.ip_address("172.18.0.1")}
    assert detect_gateways(tmp_path / "missing") == frozenset()
