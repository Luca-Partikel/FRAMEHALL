from __future__ import annotations

import pytest

from framehall.metadata import read_nfo, split_title_year, year_range
from framehall.metadata.providers import values as v
from framehall.metadata.text import strip_unsafe

# Built with chr() so the source holds no invisible or look-alike characters.
OVERRIDE = chr(0x202E)
ISOLATE = chr(0x2067)
POP_ISOLATE = chr(0x2069)
EMBEDDINGS = "".join(chr(code) for code in range(0x202A, 0x202E))
SURROGATE = chr(0xD800)
NEL = chr(0x85)
RLM, LRM = chr(0x200F), chr(0x200E)
ARABIC_INDIC = "".join(chr(0x0660 + int(digit)) for digit in "1999")
FULLWIDTH = "".join(chr(0xFF10 + int(digit)) for digit in "1999")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Evil\x00Name", "EvilName"),
        ("a\x1b[31mred", "a[31mred"),
        (f"Name{OVERRIDE}gpj.exe", "Namegpj.exe"),
        (f"{ISOLATE}x{POP_ISOLATE}{EMBEDDINGS}", "x"),
        ("DEL\x7f and C1\x9b", "DEL and C1"),
        (f"lone{SURROGATE}surrogate", "lonesurrogate"),
        (f"tab\tline\nbreak\r\x0b\x0c{NEL}", f"tab\tline\nbreak\r\x0b\x0c{NEL}"),
        ("Zoë Saldaña, Amélie", "Zoë Saldaña, Amélie"),
        (f"right{RLM}to{LRM}left marks stay", f"right{RLM}to{LRM}left marks stay"),
    ],
)
def test_strip_unsafe(raw: str, expected: str) -> None:
    assert strip_unsafe(raw) == expected


def test_provider_values_drop_unsafe_characters() -> None:
    source = {
        "name": f"Evil\x00 Name{OVERRIDE}",
        "overview": "Line\x00 one\n\x1b\nLine two",
        "summary": f"<p>Hi{ISOLATE}</p><p>there\x07</p>",
        "only": "\x00\x01",
    }
    assert v.text(source, "name") == "Evil Name"
    assert v.long_text(source, "overview") == "Line one\n\nLine two"
    assert v.html_text(source, "summary") == "Hi\nthere"
    assert v.text(source, "only") is None
    assert v.names([{"name": "a\x00b"}, {"name": "ab"}]) == ("ab",)


def test_nfo_values_drop_unsafe_characters() -> None:
    data = f"<movie><title>Bad{OVERRIDE}Title</title><genre>Drama{ISOLATE}</genre></movie>"
    parsed = read_nfo(data.encode())
    assert parsed is not None
    assert parsed.title == "BadTitle"
    assert parsed.genres == ("Drama",)


@pytest.mark.parametrize("query", [ARABIC_INDIC, FULLWIDTH, f"{ARABIC_INDIC[2:]}er"])
def test_years_need_ascii_digits(query: str) -> None:
    assert year_range(query) is None


def test_title_year_needs_ascii_digits() -> None:
    assert split_title_year(f"Dune {ARABIC_INDIC}") == (f"Dune {ARABIC_INDIC}", None)
