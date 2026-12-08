"""Checking FRAMEHALL's readiness the way clients reach it.

The check connects to this machine (127.0.0.1) but speaks to FRAMEHALL under
the configured name: with HTTPS it sends that name for TLS (SNI) and in the
Host header and verifies the certificate against the internal certificate
authority or the system's trusted authorities. So it tests the certificate
and the proxy, not only Core, and does not depend on DNS or the router.
Proxies from the environment are never used.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
from dataclasses import dataclass

from framehall_installer.plan.settings import AccessMode, InstallSettings, TlsIssuer

READY_PATH = "/health/ready"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadyTarget:
    """Where and how to ask for readiness."""

    scheme: str  # "https" or "http"
    connect_host: str
    port: int
    # Name for SNI, certificate verification and the Host header.
    server_name: str
    # Root certificate to trust (internal CA); None: the system's authorities.
    ca_file: str | None = None

    @property
    def url(self) -> str:
        host = f"[{self.server_name}]" if ":" in self.server_name else self.server_name
        default = 443 if self.scheme == "https" else 80
        port = "" if self.port == default else f":{self.port}"
        return f"{self.scheme}://{host}{port}{READY_PATH}"


def ready_target(settings: InstallSettings, ca_file: str | None) -> ReadyTarget:
    if settings.access is AccessMode.HTTPS:
        name = settings.site_addresses[0] if settings.site_addresses else "localhost"
        return ReadyTarget(
            scheme="https",
            connect_host="127.0.0.1",
            port=settings.https_port,
            server_name=name,
            ca_file=ca_file if settings.tls_issuer is TlsIssuer.INTERNAL else None,
        )
    wildcard = settings.core_bind in ("0.0.0.0", "::")  # noqa: S104 - comparing, not binding
    host = "127.0.0.1" if wildcard else settings.core_bind
    return ReadyTarget(scheme="http", connect_host=host, port=settings.core_port, server_name=host)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS to ``connect_host`` while TLS and Host use ``server_name``."""

    def __init__(
        self,
        connect_host: str,
        port: int,
        server_name: str,
        context: ssl.SSLContext,
        timeout: float,
    ) -> None:
        super().__init__(server_name, port, timeout=timeout, context=context)
        self._connect_host = connect_host
        self._server_name = server_name
        self._tls_context = context

    def connect(self) -> None:
        sock = socket.create_connection((self._connect_host, self.port), self.timeout)
        # For an IP address Python sends no SNI and checks the certificate's
        # IP address entries instead of its DNS names.
        self.sock = self._tls_context.wrap_socket(sock, server_hostname=self._server_name)


class NotReadyError(Exception):
    """FRAMEHALL did not answer as ready."""


def check_ready(target: ReadyTarget, timeout: float = 5.0) -> dict[str, object]:
    """Ask once; return the readiness document or raise :class:`NotReadyError`."""
    connection: http.client.HTTPConnection
    if target.scheme == "https":
        context = ssl.create_default_context(cafile=target.ca_file)
        connection = _PinnedHTTPSConnection(
            target.connect_host, target.port, target.server_name, context, timeout
        )
    else:
        connection = http.client.HTTPConnection(target.connect_host, target.port, timeout=timeout)
    try:
        connection.request("GET", READY_PATH, headers={"Accept": "application/json"})
        response = connection.getresponse()
        body = response.read(65536)
    except (OSError, http.client.HTTPException) as exc:
        raise NotReadyError(str(exc) or type(exc).__name__) from exc
    finally:
        connection.close()
    try:
        document = json.loads(body)
    except json.JSONDecodeError as exc:
        raise NotReadyError(f"HTTP {response.status}, not a readiness document") from exc
    if not isinstance(document, dict):
        raise NotReadyError(f"HTTP {response.status}, not a readiness document")
    status = document.get("status")
    if response.status != 200 or status != "ready":
        raise NotReadyError(f"HTTP {response.status}, status {status!r}")
    return document
