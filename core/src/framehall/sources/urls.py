"""URL validation and protection against server-side request forgery (SSRF).

Every URL a user submits for a source, and every redirect target, passes two
checks before FRAMEHALL contacts it:

1. :func:`validate_url` checks the text: scheme allowlist, no credentials, no
   whitespace or control characters, a host in canonical form (IDNA,
   lower-case, no numeric shorthand such as ``2130706433`` or ``0x7f.1``),
   optional host and port allowlists, and literal IP addresses.
2. :func:`check_destination` resolves the host and refuses the URL if *any*
   resolved address is not allowed. The caller connects only to the returned
   addresses, so a DNS answer that changes between check and connection (DNS
   rebinding) cannot redirect the request.

Remote providers use :attr:`NetworkScope.PUBLIC`: only globally routable
addresses. :attr:`NetworkScope.LOCAL`, for sources on the administrator's own
network, also allows the private ranges (RFC 1918, RFC 6598, RFC 4193). No
scope allows loopback, link-local (which includes cloud metadata services),
unspecified, multicast, documentation or reserved addresses, or single-label
host names such as the Compose service names ``postgres`` and ``redis``.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final
from urllib.parse import urljoin, urlsplit, urlunsplit

from framehall.sources.errors import UrlRejectedError, UrlRejection

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolver = Callable[[str, int], Awaitable[Sequence[str]]]
"""Resolves ``(host, port)`` to address strings; injectable for tests."""

MAX_URL_LENGTH: Final = 2048
MAX_REDIRECTS: Final = 5
RESOLVE_TIMEOUT_SECONDS: Final = 5.0

_DEFAULT_PORTS: Final = {"http": 80, "https": 443}

_V4 = ipaddress.IPv4Network
_V6 = ipaddress.IPv6Network

# Never reachable from a source, in any scope.
_ALWAYS_BLOCKED: Final[tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]] = (
    _V4("0.0.0.0/8"),  # "this network", includes the unspecified address
    _V4("127.0.0.0/8"),  # loopback
    _V4("169.254.0.0/16"),  # link-local, cloud metadata endpoints
    _V4("192.0.0.0/24"),  # IETF protocol assignments
    _V4("192.0.2.0/24"),  # documentation
    _V4("192.88.99.0/24"),  # deprecated 6to4 relay anycast
    _V4("198.18.0.0/15"),  # benchmarking
    _V4("198.51.100.0/24"),  # documentation
    _V4("203.0.113.0/24"),  # documentation
    _V4("224.0.0.0/4"),  # multicast
    _V4("240.0.0.0/4"),  # reserved, includes broadcast
    _V6("::/127"),  # unspecified and loopback
    _V6("100::/64"),  # discard-only
    _V6("2001:db8::/32"),  # documentation
    _V6("fe80::/10"),  # link-local
    _V6("fec0::/10"),  # deprecated site-local
    _V6("ff00::/8"),  # multicast
)

# The administrator's own network: allowed only in NetworkScope.LOCAL.
_LOCAL_NETWORKS: Final[tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]] = (
    _V4("10.0.0.0/8"),
    _V4("172.16.0.0/12"),
    _V4("192.168.0.0/16"),
    _V4("100.64.0.0/10"),  # carrier-grade NAT, also used by overlay VPNs
    _V6("fc00::/7"),  # unique local addresses
)

_NAT64: Final = _V6("64:ff9b::/96")
_IPV4_COMPATIBLE: Final = _V6("::/96")

# Names that always mean "this machine" or a private naming scope.
_INTERNAL_SUFFIXES: Final = ("localhost", "localdomain")
_PRIVATE_SUFFIXES: Final = ("local", "lan", "internal", "intranet", "home.arpa", "corp")


class NetworkScope(StrEnum):
    PUBLIC = "public"
    LOCAL = "local"


@dataclass(frozen=True, slots=True)
class UrlPolicy:
    """What a provider accepts.

    ``hosts`` lists domains; a URL matches a domain or any of its subdomains.
    An empty ``hosts`` accepts any host that passes the network checks.
    ``ports`` of ``None`` accepts any port.
    """

    schemes: frozenset[str] = frozenset({"https", "http"})
    hosts: frozenset[str] = frozenset()
    ports: frozenset[int] | None = None
    network_scope: NetworkScope = NetworkScope.PUBLIC
    allow_insecure_redirects: bool = False


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    """A URL that passed :func:`validate_url`, in normalised form."""

    url: str
    scheme: str
    host: str
    port: int
    path: str
    query: str
    ip: IPAddress | None


def _reject(reason: UrlRejection) -> UrlRejectedError:
    return UrlRejectedError(reason)


def _embedded_ipv4(address: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address a translation address points to, if any."""
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    if address in _NAT64:
        return ipaddress.IPv4Address(int(address) & 0xFFFF_FFFF)
    return None


def _is_tunnel_address(address: ipaddress.IPv6Address) -> bool:
    """6to4, Teredo and IPv4-compatible addresses: deprecated, never accepted."""
    return (
        address.sixtofour is not None
        or address.teredo is not None
        or (address in _IPV4_COMPATIBLE and int(address) > 1)
    )


def is_address_allowed(address: IPAddress, scope: NetworkScope) -> bool:
    """Whether a source in ``scope`` may connect to ``address``."""
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id:
            return False
        embedded = _embedded_ipv4(address)
        if embedded is not None:
            return is_address_allowed(embedded, scope)
        if _is_tunnel_address(address):
            return False
    if any(address in network for network in _ALWAYS_BLOCKED):
        return False
    if any(address in network for network in _LOCAL_NETWORKS):
        return scope is NetworkScope.LOCAL
    return address.is_global and not address.is_multicast


def _looks_numeric(host: str) -> bool:
    """Hosts that resolvers read as an IPv4 address in shorthand or another base."""
    last_label = host.rsplit(".", 1)[-1]
    if last_label.isdigit() or (last_label.startswith("0x") and len(last_label) > 2):
        return True
    try:
        socket.inet_aton(host)
    except OSError:
        return False
    return True


def _valid_label(label: str) -> bool:
    if not 1 <= len(label) <= 63:
        return False
    if label.startswith("-") or label.endswith("-"):
        return False
    return all(char.isascii() and (char.isalnum() or char in "-_") for char in label)


def _normalise_host_name(raw_host: str) -> str:
    host = raw_host[:-1] if raw_host.endswith(".") else raw_host
    if not host:
        raise _reject(UrlRejection.HOST_MISSING)
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise _reject(UrlRejection.INVALID) from None
    labels = ascii_host.split(".")
    if len(ascii_host) > 253 or not all(_valid_label(label) for label in labels):
        raise _reject(UrlRejection.INVALID)
    return ascii_host


def _host_matches(host: str, domains: frozenset[str]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _check_host_name(host: str, policy: UrlPolicy) -> None:
    if _looks_numeric(host):
        raise _reject(UrlRejection.AMBIGUOUS_HOST)
    if "." not in host or _host_matches(host, frozenset(_INTERNAL_SUFFIXES)):
        raise _reject(UrlRejection.INTERNAL_HOST)
    if policy.network_scope is NetworkScope.PUBLIC and _host_matches(
        host, frozenset(_PRIVATE_SUFFIXES)
    ):
        raise _reject(UrlRejection.INTERNAL_HOST)
    if policy.hosts and not _host_matches(host, policy.hosts):
        raise _reject(UrlRejection.HOST_NOT_ALLOWED)


def _check_characters(raw: str) -> None:
    if len(raw) > MAX_URL_LENGTH:
        raise _reject(UrlRejection.TOO_LONG)
    for char in raw:
        if char.isspace() or char == "\\" or ord(char) < 0x20 or ord(char) == 0x7F:
            raise _reject(UrlRejection.INVALID)
        if not char.isprintable():
            raise _reject(UrlRejection.INVALID)


def validate_url(raw: str, policy: UrlPolicy) -> ValidatedUrl:
    """Validate ``raw`` against ``policy`` without network access.

    Raises :class:`UrlRejectedError` with the first reason found.
    """
    _check_characters(raw)
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise _reject(UrlRejection.INVALID) from None

    scheme = parts.scheme.lower()
    if scheme not in policy.schemes or scheme not in _DEFAULT_PORTS:
        raise _reject(UrlRejection.SCHEME_NOT_ALLOWED)
    if "@" in parts.netloc:
        raise _reject(UrlRejection.CREDENTIALS)
    raw_host = parts.hostname
    if not raw_host:
        raise _reject(UrlRejection.HOST_MISSING)
    if port == 0:
        raise _reject(UrlRejection.INVALID)
    effective_port = port if port is not None else _DEFAULT_PORTS[scheme]
    if policy.ports is not None and effective_port not in policy.ports:
        raise _reject(UrlRejection.PORT_NOT_ALLOWED)

    ip: IPAddress | None
    if "%" in raw_host:
        raise _reject(UrlRejection.INVALID)
    try:
        ip = ipaddress.ip_address(raw_host)
    except ValueError:
        ip = None

    if ip is None:
        host = _normalise_host_name(raw_host)
        _check_host_name(host, policy)
        netloc_host = host
    else:
        if policy.hosts:
            raise _reject(UrlRejection.HOST_NOT_ALLOWED)
        if not is_address_allowed(ip, policy.network_scope):
            raise _reject(UrlRejection.ADDRESS_NOT_ALLOWED)
        host = ip.compressed
        netloc_host = f"[{host}]" if ip.version == 6 else host

    netloc = netloc_host if port is None else f"{netloc_host}:{port}"
    path = parts.path or "/"
    url = urlunsplit((scheme, netloc, path, parts.query, ""))
    return ValidatedUrl(
        url=url,
        scheme=scheme,
        host=host,
        port=effective_port,
        path=path,
        query=parts.query,
        ip=ip,
    )


async def system_resolver(host: str, port: int) -> Sequence[str]:
    """Resolve with the operating system's resolver (``getaddrinfo``)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def check_destination(
    url: ValidatedUrl,
    policy: UrlPolicy,
    *,
    resolver: Resolver = system_resolver,
) -> tuple[IPAddress, ...]:
    """Resolve ``url`` and return its addresses if every one of them is allowed.

    Callers must connect only to the returned addresses. One disallowed
    address rejects the whole URL, so a host cannot mix public and internal
    records to slip through.
    """
    if url.ip is not None:
        return (url.ip,)
    try:
        async with asyncio.timeout(RESOLVE_TIMEOUT_SECONDS):
            raw_addresses = await resolver(url.host, url.port)
    except (OSError, UnicodeError, TimeoutError):
        raise _reject(UrlRejection.RESOLUTION_FAILED) from None
    if not raw_addresses:
        raise _reject(UrlRejection.RESOLUTION_FAILED)

    addresses: list[IPAddress] = []
    for raw in raw_addresses:
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            raise _reject(UrlRejection.ADDRESS_NOT_ALLOWED) from None
        if not is_address_allowed(address, policy.network_scope):
            raise _reject(UrlRejection.ADDRESS_NOT_ALLOWED)
        if address not in addresses:
            addresses.append(address)
    return tuple(addresses)


def validate_redirect(
    current: ValidatedUrl, location: str, policy: UrlPolicy, *, hops: int
) -> ValidatedUrl:
    """Validate the target of a redirect from ``current``.

    ``hops`` is the number of redirects already followed. Relative targets
    are resolved against ``current``. The target is validated like a new URL
    and must then go through :func:`check_destination` again.
    """
    if hops >= MAX_REDIRECTS:
        raise _reject(UrlRejection.TOO_MANY_REDIRECTS)
    _check_characters(location)
    target = validate_url(urljoin(current.url, location), policy)
    if (
        current.scheme == "https"
        and target.scheme == "http"
        and not policy.allow_insecure_redirects
    ):
        raise _reject(UrlRejection.INSECURE_REDIRECT)
    return target
