"""Opaque bearer tokens (ADR-0006).

Tokens carry 256 random bits and a short prefix that names their kind, which
helps secret scanners and support. Only their SHA-256 digest is stored.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

# Prefixes are public identifiers of the token kind, not secrets.
ACCESS_TOKEN_PREFIX = "fha_"  # noqa: S105
REFRESH_TOKEN_PREFIX = "fhr_"  # noqa: S105
CSRF_TOKEN_PREFIX = "fhc_"  # noqa: S105
SETUP_TOKEN_PREFIX = "fhs_"  # noqa: S105

_TOKEN_BYTES = 32


def new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(_TOKEN_BYTES)


def hash_token(token: str) -> bytes:
    """SHA-256 digest of a token, as stored in the database."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def tokens_equal(left: str, right: str) -> bool:
    """Constant-time comparison of two token strings."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
