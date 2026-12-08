"""The root certificate of Caddy's internal certificate authority.

Devices trust FRAMEHALL's HTTPS on a local network once they trust this
root. FRAMEHALL's apps download it from ROOT_CA_URL_PATH (Caddy serves the
public certificate there, never its key) and show its SHA-256 fingerprint,
which the administrator compares with the one the installer prints.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re

# Where Caddy serves the root (deploy/caddy/Caddyfile), with the internal CA only.
ROOT_CA_URL_PATH = "/.well-known/framehall/root-ca.crt"
_PEM = re.compile(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", re.DOTALL)
MAX_BYTES = 64 * 1024


def fingerprint(pem: str) -> str:
    """SHA-256 of the first certificate in ``pem`` (DER), as ``AB:CD:...``.

    The format of ``openssl x509 -noout -fingerprint -sha256``.
    """
    match = _PEM.search(pem)
    if match is None:
        raise ValueError("no PEM certificate")
    try:
        der = base64.b64decode("".join(match.group(1).split()), validate=True)
    except binascii.Error as exc:
        raise ValueError(f"not base64: {exc}") from exc
    if not der.startswith(b"\x30"):  # a certificate is a DER SEQUENCE
        raise ValueError("not a DER certificate")
    return ":".join(f"{byte:02X}" for byte in hashlib.sha256(der).digest())


def file_fingerprint(path: str) -> str | None:
    """The fingerprint of the certificate in ``path``, or None if it cannot be read."""
    try:
        with open(path, encoding="ascii") as handle:
            return fingerprint(handle.read(MAX_BYTES))
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def root_ca_url(access_url: str) -> str:
    """Where an app downloads the root, for an address like ``https://host/``."""
    return access_url.rstrip("/") + ROOT_CA_URL_PATH
