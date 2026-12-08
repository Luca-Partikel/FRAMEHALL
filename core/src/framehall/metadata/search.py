"""Reading what a search query asks for: a year, a decade, a title with a year.

Pure helpers for the search endpoint (Backend): ``year_range("90er")`` is
``(1990, 1999)``, ``split_title_year("Inception (2010)")`` is
``("Inception", 2010)``. Genre names are read with
:func:`framehall.metadata.genres.genre_keys`.
"""

from __future__ import annotations

import re
from typing import Final

MIN_YEAR: Final = 1870
MAX_YEAR: Final = 2100
_MAX_QUERY: Final = 200

_YEAR: Final = re.compile(r"([0-9]{4})")
_RANGE: Final = re.compile(r"([0-9]{4})\s*(?:-|\u2013|bis|to)\s*([0-9]{4})")
# 1990s, 1990's, 1990er, 1990er Jahre, 90s, '90s, 90er, années 90
_DECADE: Final = re.compile(
    r"(?:années\s+|annees\s+)?'?([0-9]{2}|[0-9]{4})(?:'?s|er(?:\s+jahre)?)?",
)


def _plausible(year: int) -> bool:
    return MIN_YEAR <= year <= MAX_YEAR


def year_range(query: str) -> tuple[int, int] | None:
    """First and last year a query names, or ``None`` when it is not a year query.

    Accepts ``1999``, ``1990-1995``, ``1990s``, ``1990er``, ``90s``, ``90er``,
    ``90er Jahre`` and ``années 90``. Two-digit decades from ``30`` to ``90``
    are 1930 to 1990, ``00``, ``10`` and ``20`` are 2000 to 2020.
    """
    text = " ".join(query[:_MAX_QUERY].casefold().split())
    if not text:
        return None
    if (single := _YEAR.fullmatch(text)) is not None:
        year = int(single.group(1))
        return (year, year) if _plausible(year) else None
    if (span := _RANGE.fullmatch(text)) is not None:
        first, last = int(span.group(1)), int(span.group(2))
        if _plausible(first) and _plausible(last) and first <= last:
            return first, last
        return None
    decade = _DECADE.fullmatch(text)
    if decade is None or decade.group(0) == decade.group(1):
        return None
    digits = decade.group(1)
    if len(digits) == 4:
        start = int(digits)
        if start % 10:
            return None
    else:
        tens = int(digits)
        if tens % 10:
            return None
        start = 2000 + tens if tens <= 20 else 1900 + tens
    return (start, start + 9) if _plausible(start) else None


def split_title_year(query: str) -> tuple[str, int | None]:
    """A title and a trailing year (``Inception 2010``, ``Dune (1984)``).

    A query that is only a year stays a title: ``2012`` is a film too.
    """
    text = " ".join(query[:_MAX_QUERY].split())
    # Read from the end, without a regular expression: a lazy title followed by
    # optional separators backtracks in quadratic time on long queries.
    end = len(text) - 1 if text.endswith((")", "]")) else len(text)
    start = end - 4
    digits = text[start:end] if start >= 1 else ""
    if len(digits) == 4 and all("0" <= char <= "9" for char in digits):
        cut = start - 1 if text[start - 1] in "([" else start
        while cut > 0 and (text[cut - 1].isspace() or text[cut - 1] == "."):
            cut -= 1
        title = text[: max(cut, 1)].strip(" -.([")
        year = int(digits)
        if title and _plausible(year):
            return title, year
    return text, None
