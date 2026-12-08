"""Egress gateway: the downloader's only way to the internet (security review DL-2).

The ``downloader`` container runs internet-facing parsers (yt-dlp, deno,
FFmpeg). Its in-process checks (``check_destination``, the loopback
``EgressProxy``) protect against what FRAMEHALL itself asks for, not against
a compromised tool. So the container sits on an internal network without a
route out, and this gateway, a small service of its own, is the only thing
it can reach:

- It listens on the internal network it shares with the downloader and
  serves only clients from ``--clients`` (no password: it holds no secrets
  and mounts nothing).
- It resolves every name itself and connects only to public addresses on
  ports 80 and 443: loopback, private, link-local, shared (CGNAT),
  multicast, unique local (ULA), reserved and documentation ranges are
  refused, as are IPv4-mapped IPv6 addresses, this container's own
  addresses, the networks it is attached to and its routers (the Docker
  gateway, which is the host).
- It speaks the protocol of :class:`framehall.sources.egress.EgressProxy`:
  ``CONNECT host:port`` tunnels and plain HTTP in absolute form; refusals
  carry a reason code in ``X-Framehall-Refusal``; logs never name hosts.

Run it with ``python -m framehall.sources.gateway --listen 0.0.0.0:3128
--clients 172.30.10.0/24``; ``--check`` asks a running gateway for
``/healthz`` over loopback (container health check). The downloader finds
it through ``FRAMEHALL_SOURCES_EGRESS_GATEWAY`` (``host:port``).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ipaddress
import os
import signal
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final, get_args

import structlog

from framehall.config import LogFormat, LogLevel, Settings
from framehall.logging import configure_logging
from framehall.sources.egress import (
    GATEWAY_PORTS,
    HEALTH_PATH,
    Connector,
    EgressProxy,
    GatewayAddress,
    open_connection,
)
from framehall.sources.netinfo import PROC_NET, detect_gateways, detect_network_rules
from framehall.sources.urls import (
    IPNetwork,
    NetworkRules,
    NetworkScope,
    Resolver,
    UrlPolicy,
    system_resolver,
)

log = structlog.get_logger(__name__)

DEFAULT_LISTEN: Final = "0.0.0.0:3128"  # an internal network only
DEFAULT_MAX_CONNECTIONS: Final = 128
MAX_CLIENT_NETWORKS: Final = 16
CHECK_TIMEOUT: Final = 5.0


def gateway_rules(proc_net: Path = PROC_NET) -> NetworkRules:
    """Detected own addresses, attached networks and routers, all refused.

    Nothing is listed for the local scope, so only public addresses remain.
    """
    rules = detect_network_rules(proc_net=proc_net)
    return replace(rules, own_addresses=rules.own_addresses | detect_gateways(proc_net))


def gateway_policy(rules: NetworkRules) -> UrlPolicy:
    """Any host name, HTTP and HTTPS, ports 80 and 443, public addresses only."""
    return UrlPolicy(
        schemes=frozenset({"http", "https"}),
        ports=GATEWAY_PORTS,
        network_scope=NetworkScope.PUBLIC,
        network=rules,
    )


def create_gateway(
    *,
    listen: GatewayAddress,
    clients: Sequence[IPNetwork],
    rules: NetworkRules,
    resolver: Resolver = system_resolver,
    connector: Connector = open_connection,
    max_connections: int = DEFAULT_MAX_CONNECTIONS,
) -> EgressProxy:
    """The gateway; ``resolver`` and ``connector`` are test seams."""
    if not clients:
        msg = "at least one client network is required"
        raise ValueError(msg)
    return EgressProxy(
        gateway_policy(rules),
        resolver=resolver,
        connector=connector,
        max_connections=max_connections,
        host=listen.host,
        port=listen.port,
        authenticate=False,
        clients=clients,
        refuse_mapped=True,
    )


def parse_clients(text: str) -> tuple[IPNetwork, ...]:
    """Comma-separated client networks; ``0.0.0.0/0`` and ``::/0`` are refused."""
    networks: list[IPNetwork] = []
    for part in text.split(","):
        if not part.strip():
            continue
        network = ipaddress.ip_network(part.strip(), strict=True)
        if network.prefixlen == 0:
            msg = "client networks must not be the whole address space"
            raise ValueError(msg)
        networks.append(network)
    if not networks or len(networks) > MAX_CLIENT_NETWORKS:
        msg = f"give 1 to {MAX_CLIENT_NETWORKS} client networks"
        raise ValueError(msg)
    return tuple(networks)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m framehall.sources.gateway",
        description="Egress gateway for the FRAMEHALL downloader: public addresses, "
        "ports 80 and 443 only.",
    )
    parser.add_argument(
        "--listen",
        default=os.environ.get("FRAMEHALL_GATEWAY_LISTEN", DEFAULT_LISTEN),
        help="host:port to listen on (default %(default)s)",
    )
    parser.add_argument(
        "--clients",
        default=os.environ.get("FRAMEHALL_GATEWAY_CLIENTS"),
        help="comma-separated networks allowed to use the gateway (required)",
    )
    parser.add_argument(
        "--max-connections",
        type=int,
        default=DEFAULT_MAX_CONNECTIONS,
        help="concurrent connections (default %(default)s)",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("FRAMEHALL_LOG_LEVEL", "INFO"),
        choices=get_args(LogLevel),
    )
    parser.add_argument(
        "--log-format",
        default=os.environ.get("FRAMEHALL_LOG_FORMAT", "json"),
        choices=get_args(LogFormat),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="ask the gateway listening on this machine whether it is up, then exit",
    )
    return parser


async def check(listen: GatewayAddress) -> bool:
    """Whether a gateway answers ``/healthz`` on the loopback address of ``listen``'s port."""
    host = "::1" if ":" in listen.host else "127.0.0.1"
    try:
        async with asyncio.timeout(CHECK_TIMEOUT):
            reader, writer = await asyncio.open_connection(host, listen.port)
            try:
                writer.write(f"GET {HEALTH_PATH} HTTP/1.1\r\nHost: gateway\r\n\r\n".encode())
                await writer.drain()
                line = await reader.readline()
            finally:
                writer.close()
                with contextlib.suppress(OSError):
                    await writer.wait_closed()
    except (OSError, TimeoutError):
        return False
    return line.startswith(b"HTTP/1.1 200 ")


async def serve(gateway: EgressProxy, *, stop: asyncio.Event) -> None:
    async with gateway:
        log.info("source_gateway_started", port=gateway.port)
        await stop.wait()
    log.info("source_gateway_stopped")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        listen = GatewayAddress.parse(args.listen)
    except ValueError:
        parser.error("--listen: expected host:port")
    if args.check:
        return 0 if asyncio.run(check(listen)) else 1
    if not args.clients:
        parser.error("--clients is required")
    try:
        clients = parse_clients(args.clients)
    except ValueError as error:
        parser.error(f"--clients: {error}")
    if not 1 <= args.max_connections <= 4096:
        parser.error("--max-connections: 1 to 4096")
    # Only the log settings: the gateway has no database, secrets or other settings.
    logging_only = Settings.model_construct(log_level=args.log_level, log_format=args.log_format)
    configure_logging(logging_only)
    gateway = create_gateway(
        listen=listen,
        clients=clients,
        rules=gateway_rules(),
        max_connections=args.max_connections,
    )

    async def run() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)
        await serve(gateway, stop=stop)

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
