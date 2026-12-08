"""Profile PINs (AUTH_REQUIREMENTS PIN-1, PIN-2).

A PIN has exactly 4 digits (apps check it as soon as the fourth digit is
in), is not one digit repeated or a straight run (PIN-4), and only selects a
profile inside a signed-in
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
import stat
import tempfile
from pathlib import Path

import structlog

from framehall.api.errors import AppError
from framehall.auth.passwords import hash_password, verify_password
from framehall.config import Settings

log = structlog.get_logger(__name__)

PIN_PATTERN = r"^[0-9]{4}$"
# PINs set before they became exactly 4 digits had 4 to 8; they keep working
# until they are changed, so selecting a profile still accepts that length.
PIN_ENTRY_PATTERN = r"^[0-9]{4,8}$"
_RUNS = ("0123456789", "9876543210")
PEPPER_FILE = "pin-pepper"
PEPPER_BYTES = 32
_PIN = re.compile(PIN_PATTERN)
_PIN_ENTRY = re.compile(PIN_ENTRY_PATTERN)


class InvalidPinFormatError(AppError):
    def __init__(self) -> None:
        super().__init__(422, "invalid_pin_format", "A PIN has 4 digits.")


class WeakPinError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422, "weak_pin", "Choose a PIN that is not one digit repeated or a run like 1234."
        )


def check_pin_format(pin: str) -> str:
    """A new PIN: 4 digits, not one digit repeated and not a straight run (PIN-4)."""
    if not _PIN.fullmatch(pin):
        raise InvalidPinFormatError
    if len(set(pin)) == 1 or any(pin in run for run in _RUNS):
        raise WeakPinError
    return pin


class InvalidPepperError(RuntimeError):
    """The pepper file is damaged; PINs cannot be checked until it is fixed or restored."""


def pepper_path(settings: Settings) -> Path:
    return settings.config_dir / PEPPER_FILE


def _read_pepper(path: Path) -> bytes:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        # Restored from a backup or copied with default permissions: owner only again.
        os.chmod(path, 0o600)
        log.warning("pin_pepper_permissions_fixed", path=str(path), mode=oct(mode))
    try:
        value = bytes.fromhex(path.read_text(encoding="ascii").strip())
    except (ValueError, UnicodeDecodeError) as exc:
        msg = f"{path} is not a hex-encoded PIN pepper; restore it from the configuration backup"
        raise InvalidPepperError(msg) from exc
    if len(value) != PEPPER_BYTES:
        msg = f"{path} holds {len(value)} bytes instead of {PEPPER_BYTES}; restore it from backup"
        raise InvalidPepperError(msg)
    return value


def load_pepper(settings: Settings) -> bytes:
    """The PIN pepper, created (mode 0600) on first use.

    A new pepper is written to a temporary file first and then linked into
    place, which fails if another process got there first: nobody ever reads
    a partly written pepper.
    """
    path = pepper_path(settings)
    try:
        return _read_pepper(path)
    except FileNotFoundError:
        pass
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    value = secrets.token_bytes(PEPPER_BYTES)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{PEPPER_FILE}-")
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:  # mkstemp: mode 0600
            handle.write(value.hex() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            return _read_pepper(path)  # another process created it first
    finally:
        os.unlink(temporary)
    return value


def _peppered(pepper: bytes, pin: str) -> str:
    return hmac.new(pepper, pin.encode("ascii"), hashlib.sha256).hexdigest()


async def hash_pin(pepper: bytes, pin: str) -> str:
    return await hash_password(_peppered(pepper, check_pin_format(pin)))


async def verify_pin(pepper: bytes, stored_hash: str, pin: str) -> bool:
    if not _PIN_ENTRY.fullmatch(pin):
        return False
    return (await verify_password(stored_hash, _peppered(pepper, pin))).valid
