from __future__ import annotations

import pytest

from framehall_installer.detect.errors import ParseError
from framehall_installer.detect.host import ReplayHost
from framehall_installer.detect.network import (
    IP_ADDR_ARGV,
    IP_ROUTE_ARGV,
    classify_address,
    classify_interface,
    detect_network,
    parse_fib_trie_local,
    parse_if_inet6,
    parse_ip_addr,
    parse_ip_route_default,
    parse_proc_route,
)
from tests.helpers import make_host, system_recording, tool_output

# Hand-written in the format of iproute2's JSON output: a home server with
# wired and wireless interfaces, IPv6, a Docker bridge and a VPN.
IP_ADDR_HOME_SERVER = """[
 {"ifindex":1,"ifname":"lo","flags":["LOOPBACK","UP"],"operstate":"UNKNOWN",
  "link_type":"loopback","address":"00:00:00:00:00:00",
  "addr_info":[{"family":"inet","local":"127.0.0.1","prefixlen":8,"scope":"host"},
               {"family":"inet6","local":"::1","prefixlen":128,"scope":"host"}]},
 {"ifindex":2,"ifname":"enp3s0","flags":["UP"],"operstate":"UP","link_type":"ether",
  "address":"aa:bb:cc:00:11:22",
  "addr_info":[{"family":"inet","local":"192.168.1.20","prefixlen":24,"scope":"global"},
               {"family":"inet6","local":"fd12:3456:789a::20","prefixlen":64,"scope":"global"},
               {"family":"inet6","local":"2001:db8::20","prefixlen":64,"scope":"global"},
               {"family":"inet6","local":"fe80::a8bb:ccff:fe00:1122","prefixlen":64,
                "scope":"link"}]},
 {"ifindex":3,"ifname":"wlp2s0","flags":["UP"],"operstate":"DOWN","link_type":"ether",
  "address":"aa:bb:cc:00:11:33","addr_info":[]},
 {"ifindex":4,"ifname":"docker0","flags":["UP"],"operstate":"DOWN","link_type":"ether",
  "addr_info":[{"family":"inet","local":"172.17.0.1","prefixlen":16,"scope":"global"}]},
 {"ifindex":5,"ifname":"tailscale0","flags":["UP"],"operstate":"UNKNOWN","link_type":"none",
  "addr_info":[{"family":"inet","local":"100.101.102.103","prefixlen":32,"scope":"global"}]}
]"""


@pytest.mark.parametrize(
    ("address", "kind"),
    [
        ("127.0.0.1", "loopback"),
        ("::1", "loopback"),
        ("169.254.1.2", "link_local"),
        ("fe80::1", "link_local"),
        ("10.1.2.3", "private"),
        ("172.31.0.1", "private"),
        ("192.168.178.2", "private"),
        ("fd00::1", "private"),
        ("8.8.8.8", "global"),
        ("2a00:1450:4001::1", "global"),
        ("100.64.0.1", "other"),
        ("not an address", "other"),
    ],
)
def test_classify_address(address: str, kind: str) -> None:
    assert classify_address(address) == kind


@pytest.mark.parametrize(
    ("name", "link_type", "kind"),
    [
        ("lo", "loopback", "loopback"),
        ("eth0", "ether", "ethernet"),
        ("enp3s0", None, "ethernet"),
        ("wlp2s0", "ether", "wireless"),
        ("docker0", "ether", "container"),
        ("br-1a2b3c", "ether", "container"),
        ("veth12ab", "ether", "container"),
        ("tailscale0", "none", "vpn"),
        ("wg0", "none", "vpn"),
        ("bond0", "infiniband", "other"),
    ],
)
def test_classify_interface(name: str, link_type: str | None, kind: str) -> None:
    assert classify_interface(name, link_type) == kind


def test_ip_addr_captured() -> None:
    interfaces = {i.name: i for i in parse_ip_addr(tool_output("ip-address-iproute2-6.18.json"))}
    assert interfaces["lo"].kind == "loopback"
    assert interfaces["eth0"].state == "up"
    assert interfaces["eth0"].mac == "02:fc:00:00:00:01"
    assert [a.address for a in interfaces["eth0"].addresses] == ["192.0.2.2"]
    assert interfaces["eth0"].addresses[0].prefix_length == 24
    assert interfaces["docker0"].kind == "container"
    assert interfaces["ifb0"].addresses == ()


def test_ip_route_captured() -> None:
    gateway, device = parse_ip_route_default(tool_output("ip-route-default-iproute2-6.18.json"))
    assert (gateway, device) == ("192.0.2.1", "eth0")
    assert parse_ip_route_default("[]") == (None, None)


def test_lan_addresses_exclude_loopback_link_local_bridges_and_vpn() -> None:
    host = make_host(
        files={"/proc/sys/kernel/hostname": "mediaserver\n"},
        commands={
            IP_ADDR_ARGV: (0, IP_ADDR_HOME_SERVER, ""),
            IP_ROUTE_ARGV: (0, '[{"dst":"default","gateway":"192.168.1.1","dev":"enp3s0"}]', ""),
        },
    )
    network = detect_network(host)
    assert network.source == "ip"
    assert network.hostname == "mediaserver"
    assert network.default_gateway == "192.168.1.1"
    assert network.lan_addresses == ("192.168.1.20", "fd12:3456:789a::20", "2001:db8::20")


def test_ip_garbage() -> None:
    with pytest.raises(ParseError):
        parse_ip_addr('Object "address" is unknown, try "ip help".')
    with pytest.raises(ParseError):
        parse_ip_route_default("{")
    assert parse_ip_addr("[]") == ()


def test_kernel_tables_from_recording() -> None:
    # The minimal images have no iproute2: addresses come from /proc.
    network = detect_network(ReplayHost(system_recording("debian-12-minimal.json")))
    assert network.source == "kernel"
    eth0 = next(interface for interface in network.interfaces if interface.name == "eth0")
    assert eth0.state == "up"
    assert [(a.address, a.prefix_length) for a in eth0.addresses] == [("172.17.0.2", 16)]
    assert network.default_gateway == "172.17.0.1"
    assert network.default_interface == "eth0"
    assert network.lan_addresses == ("172.17.0.2",)


def test_proc_route_and_fib_trie() -> None:
    routes = parse_proc_route(
        "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
        "eth0\t00000000\t010200C0\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
        "eth0\t000200C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n"
        "broken line\n"
    )
    assert routes[0] == ("eth0", None, "192.0.2.1")
    assert str(routes[1][1]) == "192.0.2.0/24"
    trie = "  |-- 192.0.2.0\n     /24 link UNICAST\n  |-- 192.0.2.2\n     /32 host LOCAL\n"
    assert parse_fib_trie_local(trie) == ["192.0.2.2"]


def test_if_inet6() -> None:
    # Hand-written in the /proc/net/if_inet6 format.
    text = (
        "fe800000000000000a0027fffe123456 02 40 20 80     eth0\n"
        "00000000000000000000000000000001 01 80 10 80       lo\n"
    )
    assert parse_if_inet6(text) == [("eth0", "fe80::a00:27ff:fe12:3456", 64), ("lo", "::1", 128)]


def test_no_network_information() -> None:
    host = make_host(commands={IP_ADDR_ARGV: None}, dirs={"/sys/class/net": None})
    with pytest.raises(ParseError):
        detect_network(host)
