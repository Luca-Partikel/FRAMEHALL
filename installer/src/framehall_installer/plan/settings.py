"""What the administrator chooses, with defaults taken from the system report.

The settings are plain data. The checks (``checks.py``) say whether they can
be installed on the detected system; the plan (``plan.py``) lists the steps
that would apply them.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from enum import StrEnum

from framehall_installer.detect.installation import DEFAULT_DATA_ROOT
from framehall_installer.detect.report import SystemReport

# Until releases publish an image (ADR-0011, ADR-0014), the installer uses an
# image built from source: docker build --tag framehall-core:local core/
DEVELOPMENT_CORE_IMAGE = "framehall-core:local"


class InstallMode(StrEnum):
    """Standard asks only what cannot be guessed; advanced shows every setting."""

    STANDARD = "standard"
    ADVANCED = "advanced"


class AccessMode(StrEnum):
    """How clients reach FRAMEHALL (deploy/compose.caddy.yaml or compose.direct.yaml)."""

    HTTPS = "https"
    DIRECT = "direct"


class TlsIssuer(StrEnum):
    """Where the managed Caddy gets its certificates."""

    INTERNAL = "internal"
    ACME = "acme"


@dataclass(frozen=True, slots=True, kw_only=True)
class InstallSettings:
    mode: InstallMode = InstallMode.STANDARD
    data_root: str = DEFAULT_DATA_ROOT
    # None: <data_root>/media.
    media_root: str | None = None
    access: AccessMode = AccessMode.HTTPS
    site_addresses: tuple[str, ...] = ("localhost",)
    tls_issuer: TlsIssuer = TlsIssuer.INTERNAL
    # None: the first IP address among the site addresses, else the first address.
    tls_default_name: str | None = None
    http_port: int = 80
    https_port: int = 443
    core_bind: str = "0.0.0.0"  # noqa: S104 - published on purpose in direct mode
    core_port: int = 8080
    trusted_proxies: tuple[str, ...] = ()
    # Direct mode only: browser logins over plain HTTP (FRAMEHALL_COOKIE_SECURE=auto).
    allow_plain_http: bool = False
    server_name: str = "FRAMEHALL"
    core_image: str = DEVELOPMENT_CORE_IMAGE

    @property
    def effective_media_root(self) -> str:
        return self.media_root or f"{self.data_root.rstrip('/')}/media"

    @property
    def effective_tls_default_name(self) -> str:
        if self.tls_default_name:
            return self.tls_default_name
        for address in self.site_addresses:
            if is_ip_address(address):
                return address
        return self.site_addresses[0] if self.site_addresses else "localhost"

    @property
    def required_ports(self) -> tuple[int, ...]:
        """Host ports this configuration publishes."""
        if self.access is AccessMode.HTTPS:
            return (self.http_port, self.https_port)
        return (self.core_port,)


def is_ip_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def default_settings(report: SystemReport, mode: InstallMode) -> InstallSettings:
    """Settings that work on this system without further questions.

    HTTPS with Caddy's internal certificate authority is the default
    (ADR-0015). Clients can use the host name and every LAN address; the
    first LAN address answers clients that connect by IP address.
    """
    names: list[str] = []
    network = report.network
    if network is not None:
        hostname = (network.hostname or "").strip()
        if hostname and hostname != "localhost":
            names.append(hostname)
        names.extend(network.lan_addresses)
    if not names:
        names.append("localhost")
    data_root = (
        report.data_root_space.path if report.data_root_space is not None else DEFAULT_DATA_ROOT
    )
    return InstallSettings(
        mode=mode,
        data_root=data_root,
        site_addresses=tuple(dict.fromkeys(names)),
    )
