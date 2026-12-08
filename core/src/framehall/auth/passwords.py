"""Password and PIN hashing with Argon2id (ADR-0006) and the password policy.

Hashing is CPU and memory bound (tens of milliseconds, 64 MiB), so the async
helpers run it in a small dedicated thread pool: at most ``min(CPUs, 4)``
hashes run at once, which bounds memory use under a burst of logins.
Parameters are the argon2-cffi defaults, the RFC 9106 "low memory" profile
(t=3, m=64 MiB, p=4); when they change, ``verify_password`` reports that the
stored hash needs rehashing and the login flow replaces it.

Secrets are NFKC-normalised before hashing, so the same password typed on
different keyboards or platforms (composed or decomposed characters) matches.

At most ``MAX_WAITING_HASHES`` hashes may be queued or running per process;
beyond that requests fail fast with ``503 server_busy`` instead of piling up
work (and memory) during a flood of logins.
"""

from __future__ import annotations

import asyncio
import hmac
import os
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from framehall.api.errors import AppError
from framehall.auth.weak_patterns import (
    SEQUENTIAL_SHARE,
    SHORT_UNIT,
    repeated_unit,
    sequential_share,
    strip_decoration,
)
from framehall.users.models import UserRole

# Password policy. Long passphrases are encouraged; the upper bound only stops
# absurd inputs from costing hashing time. Administrators need longer
# passwords (NIST SP 800-63B-4 asks for 15 characters for single-factor use).
PASSWORD_MIN_LENGTH = 12
ADMIN_PASSWORD_MIN_LENGTH = 15
PASSWORD_MAX_LENGTH = 256
_ADMIN_ROLES = frozenset({UserRole.SUPERADMIN, UserRole.ADMIN})
_FORBIDDEN_PARTS = ("framehall",)
# Server names shorter than this ("TV", "Box") are too common to forbid.
_SERVER_NAME_MIN_PART = 4
# Bundled list of common passwords (SecLists, MIT; see data/common-passwords.LICENSE).
_COMMON_PASSWORDS_FILE = "common-passwords.txt"
# The sequence rule also looks at the password without decoration when that
# core is at least this long.
_MIN_CORE_FOR_SEQUENCE = 8

MAX_WAITING_HASHES = 64

_hasher = PasswordHasher()
_executor = ThreadPoolExecutor(
    max_workers=min(os.cpu_count() or 1, 4), thread_name_prefix="framehall-argon2"
)
_waiting = 0


class WeakPasswordError(AppError):
    def __init__(self, detail: str) -> None:
        super().__init__(422, "weak_password", detail)


class HashingBusyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "server_busy",
            "Too many sign-ins are being checked right now. Try again shortly.",
            headers={"Retry-After": "1"},
        )


@dataclass(frozen=True, slots=True)
class Verification:
    valid: bool
    needs_rehash: bool = False


def minimum_length(role: UserRole) -> int:
    return ADMIN_PASSWORD_MIN_LENGTH if role in _ADMIN_ROLES else PASSWORD_MIN_LENGTH


@lru_cache(maxsize=1)
def common_passwords() -> frozenset[str]:
    """The bundled common passwords, NFKC-normalised and case-folded."""
    text = resources.files("framehall.auth.data").joinpath(_COMMON_PASSWORDS_FILE)
    lines = text.read_text(encoding="utf-8").splitlines()
    return frozenset(_fold(line) for line in lines if line.strip())


def _fold(value: str) -> str:
    return _normalize(value).casefold()


def same_password(first: str, second: str) -> bool:
    """Whether two passwords are the same after NFKC normalisation (constant time)."""
    return hmac.compare_digest(_normalize(first).encode(), _normalize(second).encode())


def check_password_policy(
    password: str, *, username: str, role: UserRole, server_name: str | None = None
) -> None:
    """Raise ``WeakPasswordError`` (422 ``weak_password``) for a password that breaks the policy.

    The policy (AUTH_REQUIREMENTS PW-3, PW-5): a minimum length by role; not
    containing the username, the server name or the product name; not a
    common password, also not with digits, spaces or symbols around it; not a
    short unit (or a common password) repeated; not mostly a run along the
    alphabet, the digits or a keyboard row. Comparisons use the
    NFKC-normalised, case-folded password.
    """
    required = minimum_length(role)
    if len(password) < required:
        msg = f"The password must have at least {required} characters for this role."
        raise WeakPasswordError(msg)
    folded = _fold(password)
    forbidden = [username.casefold(), *_FORBIDDEN_PARTS]
    if server_name and len(server_name.strip()) >= _SERVER_NAME_MIN_PART:
        forbidden.append(_fold(server_name.strip()))
    if any(part in folded for part in forbidden):
        msg = "The password must not contain the username, the server name or the product name."
        raise WeakPasswordError(msg)
    common = common_passwords()
    core = strip_decoration(folded)
    if folded in common or core in common:
        msg = (
            "This password is a commonly used password, possibly with digits or symbols "
            "added. Choose another one."
        )
        raise WeakPasswordError(msg)
    for candidate in {folded, core}:
        unit = repeated_unit(candidate)
        if unit is not None and (len(unit) <= SHORT_UNIT or strip_decoration(unit) in common):
            msg = "This password repeats a short or common pattern. Choose another one."
            raise WeakPasswordError(msg)
    shares = [sequential_share(folded)]
    if len(core) >= _MIN_CORE_FOR_SEQUENCE:
        shares.append(sequential_share(core))
    if max(shares) >= SEQUENTIAL_SHARE:
        msg = (
            "This password is mostly a sequence of letters, digits or neighbouring keys. "
            "Choose another one."
        )
        raise WeakPasswordError(msg)


def _normalize(secret: str) -> str:
    return unicodedata.normalize("NFKC", secret)


def hash_secret(secret: str) -> str:
    """Argon2id hash in PHC string format."""
    return _hasher.hash(_normalize(secret))


def verify_secret(stored_hash: str, secret: str) -> Verification:
    """Check ``secret`` against ``stored_hash``. Malformed hashes never verify."""
    try:
        _hasher.verify(stored_hash, _normalize(secret))
    except VerifyMismatchError:
        return Verification(valid=False)
    except (VerificationError, InvalidHashError):
        return Verification(valid=False)
    return Verification(valid=True, needs_rehash=_hasher.check_needs_rehash(stored_hash))


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return hash_secret("framehall-timing-equaliser")


async def _in_pool[T](function: Callable[..., T], *args: str) -> T:
    """Run ``function`` in the hashing pool, or fail fast when too much work waits."""
    # One counter per process, only touched on the event loop thread.
    global _waiting
    if _waiting >= MAX_WAITING_HASHES:
        raise HashingBusyError
    _waiting += 1
    try:
        return await asyncio.get_running_loop().run_in_executor(_executor, function, *args)
    finally:
        _waiting -= 1


async def hash_password(password: str) -> str:
    return await _in_pool(hash_secret, password)


async def verify_password(stored_hash: str | None, password: str) -> Verification:
    """Verify a password; with ``stored_hash=None`` (unknown user) do the same work and fail.

    Running a full verification for unknown usernames keeps the response time
    from revealing which usernames exist.
    """
    if stored_hash is None:
        await _in_pool(_verify_unknown_user, password)
        return Verification(valid=False)
    return await _in_pool(verify_secret, stored_hash, password)


def _verify_unknown_user(password: str) -> None:
    verify_secret(_dummy_hash(), password)
