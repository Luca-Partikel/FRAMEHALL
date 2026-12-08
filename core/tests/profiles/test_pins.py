"""PIN format, peppered hashing and the pepper file (PIN-1, PIN-2)."""

from __future__ import annotations

import stat

import pytest

from framehall.config import Settings
from framehall.profiles.pins import (
    InvalidPinFormatError,
    check_pin_format,
    hash_pin,
    load_pepper,
    pepper_path,
    verify_pin,
)


@pytest.mark.parametrize("pin", ["0000", "1234", "12345678"])
def test_valid_pins(pin: str) -> None:
    assert check_pin_format(pin) == pin


@pytest.mark.parametrize("pin", ["", "123", "123456789", "12a4", "1234\n", "١٢٣٤"])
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
