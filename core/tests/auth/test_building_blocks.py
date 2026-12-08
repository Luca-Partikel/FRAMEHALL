"""Password hashing, tokens, cursors and the rate limiter in isolation."""

from __future__ import annotations

import ipaddress
import uuid

import pytest
from argon2 import PasswordHasher
from redis.asyncio import Redis

from framehall.api.errors import AppError
from framehall.api.pagination import decode_cursor, encode_cursor
from framehall.auth import passwords
from framehall.auth.passwords import (
    WeakPasswordError,
    check_password_policy,
    hash_secret,
    verify_password,
    verify_secret,
)
from framehall.auth.rate_limit import (
    Limit,
    RateLimitedError,
    RateLimiter,
    RateLimiterUnavailableError,
)
from framehall.auth.service import RequestOrigin
from framehall.auth.tokens import ACCESS_TOKEN_PREFIX, hash_token, new_token, tokens_equal
from framehall.auth.weak_patterns import (
    SEQUENTIAL_SHARE,
    repeated_unit,
    sequential_share,
    strip_decoration,
)
from framehall.users.models import UserRole


def test_password_hash_round_trip() -> None:
    stored = hash_secret("a long passphrase")
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert verify_secret(stored, "a long passphrase").valid
    assert not verify_secret(stored, "a long passphrasE").valid
    assert hash_secret("a long passphrase") != stored  # salted


def test_malformed_hash_never_verifies() -> None:
    assert not verify_secret("not-a-hash", "anything").valid
    assert not verify_secret("", "").valid


def test_weaker_parameters_need_rehash() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1).hash("pw")
    result = verify_secret(weak, "pw")
    assert result.valid
    assert result.needs_rehash
    assert not verify_secret(hash_secret("pw"), "pw").needs_rehash


async def test_unknown_user_verification_fails() -> None:
    assert not (await verify_password(None, "whatever")).valid


def test_tokens_are_random_prefixed_and_hashed() -> None:
    tokens = {new_token(ACCESS_TOKEN_PREFIX) for _ in range(100)}
    assert len(tokens) == 100
    token = tokens.pop()
    assert token.startswith("fha_")
    assert len(token) == len("fha_") + 43  # 32 bytes, base64url without padding
    assert len(hash_token(token)) == 32
    assert hash_token(token) == hash_token(token)
    assert tokens_equal(token, token)
    assert not tokens_equal(token, token + "x")


def test_cursor_round_trip() -> None:
    value = uuid.uuid4()
    assert decode_cursor(encode_cursor(value)) == value
    assert decode_cursor(None) is None


@pytest.mark.parametrize("cursor", ["", "!!!", "AAAA"])
def test_malformed_cursor_is_a_client_error(cursor: str) -> None:
    with pytest.raises(AppError) as excinfo:
        decode_cursor(cursor)
    assert excinfo.value.status == 400


async def test_rate_limiter_counts_per_subject(redis_url: str) -> None:
    redis = Redis.from_url(redis_url)
    limiter = RateLimiter(redis)
    limit = Limit("unit-test", attempts=3, window_seconds=60)
    try:
        for _ in range(3):
            await limiter.hit(limit, "alice")
        await limiter.hit(limit, "bob")  # separate counter
        with pytest.raises(RateLimitedError) as excinfo:
            await limiter.hit(limit, "alice")
        assert 0 < excinfo.value.retry_after <= 60
        with pytest.raises(RateLimitedError):
            await limiter.check(limit, "alice")
        await limiter.check(limit, "bob")
        await limiter.reset(limit, "alice")
        await limiter.check(limit, "alice")
        # Subjects are hashed: no usernames or addresses in key names.
        keys = [str(key) for key in await redis.keys("framehall:ratelimit:*")]
        assert keys
        assert not any("alice" in key or "bob" in key for key in keys)
    finally:
        await redis.aclose()


async def test_rate_limiter_reports_an_unreachable_redis() -> None:
    redis = Redis.from_url("redis://127.0.0.1:1/0")
    limiter = RateLimiter(redis)
    try:
        with pytest.raises(RateLimiterUnavailableError):
            await limiter.hit(Limit("unit-test", 1, 60), "alice")
        with pytest.raises(RateLimiterUnavailableError):
            await limiter.check(Limit("unit-test", 1, 60), "alice")
    finally:
        await redis.aclose()


def test_passwords_are_compared_after_unicode_normalisation() -> None:
    composed = "Café au lait, bitte!"
    decomposed = "Café au lait, bitte!"
    assert verify_secret(hash_secret(composed), decomposed).valid


@pytest.mark.parametrize(
    ("password", "role", "allowed"),
    [
        ("twelve chars", UserRole.USER, True),
        ("eleven char", UserRole.USER, False),
        ("twelve chars", UserRole.ADMIN, False),
        ("fifteen chars!!", UserRole.SUPERADMIN, True),
        ("my name is anna, ok", UserRole.USER, False),
        ("i like FrameHall a lot", UserRole.CHILD, False),
    ],
)
def test_password_policy(password: str, role: UserRole, allowed: bool) -> None:
    if allowed:
        check_password_policy(password, username="anna", role=role)
    else:
        with pytest.raises(WeakPasswordError):
            check_password_policy(password, username="anna", role=role)


def test_common_password_list_is_bundled() -> None:
    entries = passwords.common_passwords()
    assert len(entries) >= 10_000
    assert "password" in entries
    assert all(entry == entry.casefold() for entry in entries)


@pytest.mark.parametrize("password", ["unbelievable", "UnBelievable", "CONTORTIONIST"])
def test_common_passwords_are_rejected(password: str) -> None:
    with pytest.raises(WeakPasswordError, match="commonly used"):
        check_password_policy(password, username="anna", role=UserRole.USER)


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        # A common password with digits and symbols around it.
        ("Password1234!", "commonly used"),
        ("iloveyou2024!!", "commonly used"),
        ("qwertyuiop123", "commonly used"),
        ("  Sunshine 2026 ", "commonly used"),
        # A short unit, or a common password, repeated.
        ("aaaaaaaaaaaaaaa", "repeats"),
        ("abcabcabcabcabc", "repeats"),
        ("passwordpassword", "repeats"),
        ("monkey!monkey!monkey!", "repeats"),
        # Runs along the digits, the alphabet or a keyboard row.
        ("123456789012345", "sequence"),
        ("qwertzuiopü1234", "sequence"),
        ("abcdefghijklmno", "sequence"),
        ("poiuytrewq0987", "sequence"),
        ("2026lkjhgfdsa!", "sequence"),
        ("mnbvcxyqwertz", "sequence"),
    ],
)
def test_derived_weak_passwords_are_rejected(password: str, reason: str) -> None:
    with pytest.raises(WeakPasswordError, match=reason):
        check_password_policy(password, username="anna", role=UserRole.USER)


@pytest.mark.parametrize(
    "password",
    [
        "correct horse battery staple",
        "wer weiss das schon",
        "Kaffee mit Hafermilch, bitte!",
        "tz7#Lq9!vR2m+Hx4",
        "Zebra-Fahrrad-Laterne-42",
        "my dog likes the rain 2024",
        "Wintermantel & Regenschirm",
    ],
)
def test_ordinary_passphrases_pass_the_derived_checks(password: str) -> None:
    check_password_policy(password, username="anna", role=UserRole.SUPERADMIN)


@pytest.mark.parametrize(
    ("password", "core"),
    [
        ("Password1234!", "password"),
        ("!!Hello, World!!", "hello, world"),
        ("2024", ""),
        ("plain", "plain"),
    ],
)
def test_strip_decoration(password: str, core: str) -> None:
    assert strip_decoration(password.casefold()) == core


@pytest.mark.parametrize(
    ("password", "unit"),
    [
        ("abcabcabc", "abc"),
        ("aaaa", "a"),
        ("abcabcab", "abc"),
        ("abcab", None),
        ("abcd", None),
        ("", None),
    ],
)
def test_repeated_unit(password: str, unit: str | None) -> None:
    assert repeated_unit(password) == unit


def test_sequential_share() -> None:
    assert sequential_share("abcdef") == 1.0
    assert sequential_share("qwerty") == 1.0
    assert sequential_share("a") == 0.0
    assert sequential_share("wer weiss das schon") < SEQUENTIAL_SHARE


@pytest.mark.parametrize(
    ("server_name", "password", "allowed"),
    [
        ("Living Room", "our living room server", False),
        ("Living Room", "OUR LIVINGROOM server", True),
        ("FRAMEHALL", "my framehall password", False),
        ("TV", "the tv in the kitchen", True),  # too short to forbid
        (None, "a perfectly fine passphrase", True),
    ],
)
def test_server_name_is_not_part_of_the_password(
    server_name: str | None, password: str, allowed: bool
) -> None:
    def check() -> None:
        check_password_policy(
            password, username="anna", role=UserRole.USER, server_name=server_name
        )

    if allowed:
        check()
    else:
        with pytest.raises(WeakPasswordError, match="server name"):
            check()


@pytest.mark.parametrize(
    ("address", "subject"),
    [
        ("192.0.2.10", "192.0.2.10"),
        ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
        ("2001:db8:1:2::", "2001:db8:1:2::/64"),
        ("::ffff:192.0.2.10", "192.0.2.10"),
        ("::1", "::/64"),
        (None, "unknown"),
    ],
)
def test_rate_limit_subject(address: str | None, subject: str) -> None:
    origin = RequestOrigin(ip_address=ipaddress.ip_address(address) if address else None)
    assert origin.rate_limit_subject == subject


async def test_hashing_fails_fast_when_too_much_work_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(passwords, "_waiting", passwords.MAX_WAITING_HASHES)
    with pytest.raises(passwords.HashingBusyError) as excinfo:
        await passwords.verify_password(None, "anything at all")
    assert excinfo.value.status == 503
    assert excinfo.value.code == "server_busy"
    assert excinfo.value.headers == {"Retry-After": "1"}
    monkeypatch.setattr(passwords, "_waiting", passwords.MAX_WAITING_HASHES - 1)
    assert (await passwords.verify_password(None, "anything at all")).valid is False
    assert passwords._waiting == passwords.MAX_WAITING_HASHES - 1
