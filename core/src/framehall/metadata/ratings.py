"""Age ratings from certifications.

Profiles restrict content by an age (``max_age_rating``, FSK style: 0, 6,
12, 16, 18). Files and providers name certifications per country (``FSK 12``,
``PG-13``, ``TV-MA``, ``12A``). :func:`age_from_certification` turns them into
that age. Where a certification has no exact age, the higher plausible age is
used, so a child profile errs on the side of hiding a title.
"""

from __future__ import annotations

import re
from typing import Final

MAX_AGE: Final = 21

_US: Final = {
    "G": 0,
    "PG": 10,
    "PG-13": 13,
    "R": 17,
    "NC-17": 18,
    "TV-Y": 0,
    "TV-Y7": 7,
    "TV-Y7-FV": 7,
    "TV-G": 0,
    "TV-PG": 10,
    "TV-14": 14,
    "TV-MA": 17,
}
_GB: Final = {"U": 0, "PG": 8, "12A": 12, "12": 12, "15": 15, "18": 18, "R18": 18}
_FR: Final = {"U": 0, "TP": 0, "10": 10, "12": 12, "16": 16, "18": 18}
_NL: Final = {"AL": 0, "6": 6, "9": 9, "12": 12, "14": 14, "16": 16, "18": 18}
_TABLES: Final = {"US": _US, "GB": _GB, "UK": _GB, "FR": _FR, "NL": _NL}

_COUNTRY_NAMES: Final = {
    "GERMANY": "DE",
    "DEUTSCHLAND": "DE",
    "AUSTRIA": "AT",
    "SWITZERLAND": "CH",
    "USA": "US",
    "UNITED STATES": "US",
    "UNITED KINGDOM": "GB",
    "FRANCE": "FR",
    "NETHERLANDS": "NL",
}
# Words in front of the rating that say nothing about it.
_PREFIX: Final = re.compile(r"^(?:RATED|FSK|FREIGEGEBEN AB|AB|JMK|KIJKWIJZER)\s*:?\s*")
_SUFFIX: Final = re.compile(r"\s*(?:JAHREN?|J\.?|YEARS?|\+)$")
_NOT_RATED: Final = frozenset({"NR", "NOT RATED", "UNRATED", "UR", "N/A", "TBC", "E"})


def _split_country(text: str) -> tuple[str | None, str]:
    if ":" in text:
        head, _, tail = text.partition(":")
        head = head.strip()
        country = _COUNTRY_NAMES.get(head, head if re.fullmatch(r"[A-Z]{2}", head) else None)
        if country is not None:
            return country, tail.strip()
    return None, text


def age_from_certification(certification: str | None, country: str | None = None) -> int | None:
    """The minimum age for a certification, or ``None`` when it is unknown.

    ``certification`` may carry its country (``DE:12``, ``Germany:FSK 12``,
    ``US:PG-13``); otherwise ``country`` (ISO 3166-1 alpha-2) says which
    table applies. Without a country, US and UK letter ratings are tried, and
    a plain number between 0 and 21 is read as an age (FSK, JMK, FSK-like
    systems). Unrated titles give ``None``.
    """
    if certification is None:
        return None
    text = " ".join(certification.upper().split())
    if not text or len(text) > 40:
        return None
    named_country, text = _split_country(text)
    country = (named_country or (country or "")).upper() or None
    text = _SUFFIX.sub("", _PREFIX.sub("", text)).strip()
    if not text or text in _NOT_RATED:
        return None

    table = _TABLES.get(country) if country else None
    if table is not None:
        return table.get(text)
    if text.isascii() and text.isdigit():
        age = int(text)
        return age if age <= MAX_AGE else None
    if country is None:
        for candidate in (_US, _GB):
            if text in candidate:
                return candidate[text]
    return None
