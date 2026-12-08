"""Strict decimal parsing for headers, cursors and provider data."""

from __future__ import annotations

import pytest

from framehall.sources.numbers import parse_decimal
from framehall.sources.transfer import content_range_start, content_range_total


@pytest.mark.parametrize(("value", "expected"), [("0", 0), ("42", 42), ("007", 7)])
def test_ascii_digits_are_parsed(value: str, expected: int) -> None:
    assert parse_decimal(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "-1",
        "+1",
        " 1",
        "1 ",
        "1_000",
        "1e3",
        "0x10",
        chr(0x00B2),  # superscript two: isdigit() is true, int() refuses it
        chr(0x0663),  # Arabic-Indic three: int() would accept it
        chr(0xFF11),  # fullwidth one
        "1" * 19,
    ],
)
def test_everything_else_is_refused(value: str) -> None:
    assert parse_decimal(value) is None


def test_the_digit_limit_is_configurable() -> None:
    assert parse_decimal("123", max_digits=2) is None
    assert parse_decimal("12", max_digits=2) == 12


def test_long_header_numbers_do_not_raise() -> None:
    # int() refuses strings with more than 4300 digits by default.
    assert content_range_total("bytes */" + "9" * 5000) is None
    assert content_range_start("bytes " + "9" * 5000 + "-1/2") is None


def test_superscript_digits_in_headers_do_not_raise() -> None:
    assert content_range_start("bytes " + chr(0x00B2) + "-5/10") is None
    assert content_range_total("bytes 0-5/" + chr(0x00B2)) is None
