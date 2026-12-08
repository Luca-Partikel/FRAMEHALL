"""PIN format, peppered hashing and the pepper file (PIN-1, PIN-2)."""

from __future__ import annotations

import os
import stat
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from framehall.auth.passwords import hash_password
from framehall.config import Settings
from framehall.profiles.pins import (
    InvalidPepperError,
    InvalidPinFormatError,
    WeakPinError,
    _peppered,
    check_pin_format,
    hash_pin,
    load_pepper,
    pepper_path,
    verify_pin,
)
from tests.conftest import SettingsFactory


@pytest.mark.parametrize("pin", ["0482", "2468", "1243", "9070", "1122"])
def test_valid_pins(pin: str) -> None:
    assert check_pin_format(pin) == pin


@pytest.mark.parametrize("pin", ["0000", "7777", "0123", "1234", "6789", "9876", "3210"])
def test_weak_pins_are_refused(pin: str) -> None:
    """PIN-4: one digit repeated, or a straight run up or down."""
    with pytest.raises(WeakPinError):
        check_pin_format(pin)


@pytest.mark.parametrize(
    "pin", ["", "123", "12345", "12345678", "123456789", "12a4", "1234\n", "١٢٣٤"]
)
def test_invalid_pins(pin: str) -> None:
    with pytest.raises(InvalidPinFormatError):
        check_pin_format(pin)


def test_the_pepper_is_created_once_with_owner_only_access(settings: Settings) -> None:
    path = pepper_path(settings)
    assert not path.exists()
    pepper = load_pepper(settings)
    assert len(pepper) == 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_pepper(settings) == pepper  # read back, not replaced
    assert bytes.fromhex(path.read_text(encoding="ascii")) == pepper


async def test_pin_hashes_depend_on_the_pepper() -> None:
    pepper, other = b"a" * 32, b"b" * 32
    stored = await hash_pin(pepper, "2468")
    assert stored.startswith("$argon2id$")
    assert await verify_pin(pepper, stored, "2468")
    assert not await verify_pin(pepper, stored, "2469")
    assert not await verify_pin(other, stored, "2468")  # a database dump alone is not enough
    assert not await verify_pin(pepper, stored, "24a8")
    assert await hash_pin(pepper, "2468") != stored  # salted


async def test_pins_set_with_more_digits_still_work() -> None:
    """PINs had 4 to 8 digits before; one set then keeps working until it is changed."""
    pepper = b"a" * 32
    legacy = await hash_pin(pepper, "2468")  # stands in for a stored 6-digit PIN below
    assert not await verify_pin(pepper, legacy, "246813")
    six = await hash_password(_peppered(pepper, "246813"))
    assert await verify_pin(pepper, six, "246813")
    assert not await verify_pin(pepper, six, "2468")
    assert not await verify_pin(pepper, six, "123456789")


@pytest.mark.parametrize("content", ["", "\n", "abcd\n", "zz" * 32, "ab" * 31, "ab" * 33])
def test_a_damaged_pepper_is_refused(settings: Settings, content: str) -> None:
    path = pepper_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="ascii")
    path.chmod(0o600)
    with pytest.raises(InvalidPepperError):
        load_pepper(settings)


def test_a_pepper_readable_by_others_is_made_private(settings: Settings) -> None:
    pepper = load_pepper(settings)
    path = pepper_path(settings)
    path.chmod(0o644)
    assert load_pepper(settings) == pepper
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_concurrent_first_use_agrees_on_one_complete_pepper(make_settings: SettingsFactory) -> None:
    """Processes starting together never read a partly written pepper (B4-2)."""
    for _ in range(20):
        settings = make_settings()
        start = threading.Barrier(8)

        def load(settings: Settings = settings, start: threading.Barrier = start) -> bytes:
            start.wait()
            return load_pepper(settings)

        with ThreadPoolExecutor(max_workers=8) as pool:
            peppers = list(pool.map(lambda _: load(), range(8)))
        assert len(set(peppers)) == 1
        assert len(peppers[0]) == 32
        leftovers = [
            name for name in os.listdir(pepper_path(settings).parent) if "pin-pepper-" in name
        ]
        assert leftovers == []
        pepper_path(settings).unlink()
