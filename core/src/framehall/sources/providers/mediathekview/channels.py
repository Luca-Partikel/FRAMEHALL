"""Channel facts for MediathekView: private copy eligibility, regions, languages.

Private copies are offered only for the broadcasters the project owner
approved (decision of 2026-12-08: ARD with its regional broadcasters, ZDF,
ARTE and 3sat, after the administrator confirmed private use). Other
channels in the film list (KiKA, PHOENIX, DW, ORF, SRF, ...) are link only
until that decision is extended (docs/sources/MEDIATHEKVIEW.md).
"""

from __future__ import annotations

from typing import Final

PRIVATE_COPY_CHANNELS: Final = frozenset(
    name.casefold()
    for name in (
        # ARD: Das Erste and the regional broadcasters
        "ARD", "Das Erste", "ARD-alpha", "BR", "HR", "MDR", "NDR", "ONE", "RBB", "rbtv",
        "Radio Bremen TV", "SR", "SWR", "tagesschau24", "WDR",
        # ZDF
        "ZDF", "ZDFinfo", "ZDFneo", "ZDF-tivi",
        # ARTE (all language editions)
        "ARTE.DE", "ARTE.EN", "ARTE.ES", "ARTE.FR", "ARTE.IT", "ARTE.PL",
        # 3sat
        "3Sat",
    )
)  # fmt: skip

EU_MEMBERS: Final = frozenset(
    {
        "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
        "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
    }
)  # fmt: skip

_ARTE_LANGUAGES: Final = {
    "arte.fr": "fr",
    "arte.en": "en",
    "arte.es": "es",
    "arte.it": "it",
    "arte.pl": "pl",
}


def is_private_copy_channel(channel: str) -> bool:
    return channel.casefold() in PRIVATE_COPY_CHANNELS


def geo_allows(geo: frozenset[str], country: str | None) -> bool | None:
    """Whether a server in ``country`` may play an item restricted to ``geo``.

    ``None`` when the item is restricted and the server's country is unknown.
    """
    if not geo:
        return True
    if country is None:
        return None
    return country in geo or ("EU" in geo and country in EU_MEMBERS)


def language_of(channel: str) -> str:
    return _ARTE_LANGUAGES.get(channel.casefold(), "de")
