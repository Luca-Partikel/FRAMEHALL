from __future__ import annotations

from framehall_installer.detect.ports import (
    PROC_TCP,
    PROC_TCP6,
    SS_ARGV,
    Listener,
    detect_ports,
    find_conflicts,
    parse_proc_net_tcp,
    parse_ss,
)
from tests.helpers import make_host, tool_output

# Hand-written in the ss format: IPv6 and scoped listeners, two processes.
SS_IPV6 = (
    'LISTEN 0 511 [::]:80 [::]:* users:(("nginx",pid=812,fd=7),("nginx",pid=811,fd=7))\n'
    "LISTEN 0 4096 127.0.0.53%lo:53 0.0.0.0:* "
    'users:(("systemd-resolve",pid=401,fd=14))\n'
    "LISTEN 0 4096 *:443 *:*\n"
    "ESTAB 0 0 192.168.1.20:22 192.168.1.5:50000\n"
)
# Hand-written /proc/net/tcp6 lines: [::]:8080 listening, [::1]:5432 established.
PROC_TCP6_TEXT = (
    "  sl  local_address                         remote_address                        st\n"
    "   0: 00000000000000000000000000000000:1F90 00000000000000000000000000000000:0000 0A\n"
    "   1: 00000000000000000000000001000000:1538 00000000000000000000000001000000:D2A4 01\n"
)


def test_ss_captured() -> None:
    listeners = {
        listener.port: listener for listener in parse_ss(tool_output("ss-iproute2-6.18.txt"))
    }
    assert listeners[8080] == Listener(address="0.0.0.0", port=8080, process="python3", pid=14550)  # noqa: S104
    assert listeners[6379].process == "docker-proxy"
    assert listeners[6379].address == "127.0.0.1"
    assert listeners[2024].process is None


def test_ss_ipv6_scopes_and_states() -> None:
    listeners = parse_ss(SS_IPV6)
    assert [(item.address, item.port, item.process) for item in listeners] == [
        ("::", 80, "nginx"),
        ("127.0.0.53", 53, "systemd-resolve"),
        ("*", 443, None),
    ]


def test_proc_net_tcp_captured() -> None:
    listeners = parse_proc_net_tcp(tool_output("proc-net-tcp.txt"))
    assert Listener(address="127.0.0.1", port=8080, process=None, pid=None) in listeners
    assert all(listener.port > 0 for listener in listeners)


def test_proc_net_tcp6() -> None:
    assert parse_proc_net_tcp(PROC_TCP6_TEXT) == (
        Listener(address="::", port=8080, process=None, pid=None),
    )


def test_conflicts_count_any_listener() -> None:
    listeners = parse_ss(SS_IPV6)
    conflicts = find_conflicts(listeners, [80, 443, 8080, 80])
    assert [conflict.port for conflict in conflicts] == [80, 443]
    assert conflicts[0].listeners[0].process == "nginx"


def test_detect_prefers_ss_and_falls_back_to_proc() -> None:
    with_ss = make_host(commands={SS_ARGV: (0, SS_IPV6, "")})
    report = detect_ports(with_ss)
    assert report.source == "ss"
    assert [conflict.port for conflict in report.conflicts] == [80, 443]

    without_ss = make_host(
        commands={SS_ARGV: None},
        files={PROC_TCP: tool_output("proc-net-tcp.txt"), PROC_TCP6: PROC_TCP6_TEXT},
    )
    report = detect_ports(without_ss, ports=[8080])
    assert report.source == "proc"
    (conflict,) = report.conflicts
    assert {listener.address for listener in conflict.listeners} == {"127.0.0.1", "::"}
