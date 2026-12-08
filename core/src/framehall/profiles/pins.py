"""Profile PINs (AUTH_REQUIREMENTS PIN-1, PIN-2).

A PIN has 4 to 8 digits and only selects a profile inside a signed-in
session; it is not an authentication factor. Because the PIN space is tiny,
the stored value is Argon2id over HMAC-SHA256(pepper, PIN): the pepper is a
server secret in the configuration directory (``pin-pepper``, mode 0600), not
in the database, so a database dump or backup alone does not allow guessing
the PINs offline. Losing the pepper invalidates every PIN (profiles stay
usable after an administrator or the owner sets a new PIN); keep it with the
configuration backup.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

from framehall.api.errors import AppError
from framehall.auth.passwords import hash_password, verify_password
from framehall.config import Settings

PIN_PATTERN = r"^[0-9]{4,8}$"
PEPPER_FILE = "pin-pepper"
_PEPPER_BYTES = 32
_PIN = re.compile(PIN_PATTERN)


class InvalidPinFormatError(AppError):
    def __init__(self) -> None:
        super().__init__(422, "invalid_pin_format", "A PIN has 4 to 8 digits.")


def check_pin_format(pin: str) -> str:
    if not _PIN.fullmatch(pin):
        raise InvalidPinFormatError
    return pin


def pepper_path(settings: Settings) -> Path:
    return settings.config_dir / PEPPER_FILE


def load_pepper(settings: Settings) -> bytes:
    """The PIN pepper, created (mode 0600) on first use."""
    path = pepper_path(settings)
    try:
        return bytes.fromhex(path.read_text(encoding="ascii").strip())
    except FileNotFoundError:
        pass
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    value = secrets.token_bytes(_PEPPER_BYTES)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Another process created it first: use that one.
        return bytes.fromhex(path.read_text(encoding="ascii").strip())
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(value.hex() + "\n")
    return value


def _peppered(pepper: bytes, pin: str) -> str:
    return hmac.new(pepper, pin.encode("ascii"), hashlib.sha256).hexdigest()


async def hash_pin(pepper: bytes, pin: str) -> str:
    return await hash_password(_peppered(pepper, check_pin_format(pin)))


async def verify_pin(pepper: bytes, stored_hash: str, pin: str) -> bool:
    if not _PIN.fullmatch(pin):
        return False
    return (await verify_password(stored_hash, _peppered(pepper, pin))).valid
