from __future__ import annotations

import pytest

from framehall.media import normalize_language


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("eng", "eng"),
        ("ger", "deu"),
        ("deu", "deu"),
        ("GER", "deu"),
        (" fre ", "fra"),
        ("chi", "zho"),
        ("de", "deu"),
        ("en", "eng"),
        ("pt-BR", "por"),
        ("de_AT", "deu"),
        ("zh-Hant-TW", "zho"),
        ("iw", "heb"),
        ("gsw", "gsw"),
        ("mul", "mul"),
        ("und", None),
        ("zxx", None),
        ("mis", None),
        ("xx", None),
        ("", None),
        ("english", None),
        ("e1g", None),
        ("日本", None),
        (None, None),
    ],
)
def test_normalize_language(value: str | None, expected: str | None) -> None:
    assert normalize_language(value) == expected
