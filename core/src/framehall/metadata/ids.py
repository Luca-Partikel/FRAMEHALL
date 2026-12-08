"""External identifiers of titles at metadata providers.

Items carry ids under fixed keys (``docs/metadata/METADATA.md``): ``tmdb``,
``tvdb``, ``imdb``, ``musicbrainz`` and ``tvmaze``. Every id is validated and normalised
here before it is stored, put into a provider URL or shown as a link, so a
value read from a file name or an ``.nfo`` file can never change the path or
query of a provider request.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Final, Literal

type ExternalIdKey = Literal["tmdb", "tvdb", "imdb", "musicbrainz", "tvmaze"]

EXTERNAL_ID_KEYS: Final[tuple[ExternalIdKey, ...]] = (
    "tmdb",
    "tvdb",
    "imdb",
    "musicbrainz",
    "tvmaze",
)

_IMDB: Final = re.compile(r"(?:tt|nm)[0-9]{7,10}")
_NUMERIC: Final = re.compile(r"[1-9][0-9]{0,11}")


def normalize_external_id(key: str, value: str | int | None) -> str | None:
    """The canonical form of an id, or ``None`` when it is not valid for ``key``.

    - ``imdb``: ``tt`` (titles) or ``nm`` (people) and 7 to 10 digits, lower case.
    - ``tmdb``, ``tvdb`` and ``tvmaze``: a positive integer without leading zeros.
    - ``musicbrainz``: a UUID in lower-case hyphenated form.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().lower()
    if not text or len(text) > 64:
        return None
    match key:
        case "imdb":
            return text if _IMDB.fullmatch(text) else None
        case "tmdb" | "tvdb" | "tvmaze":
            return text if _NUMERIC.fullmatch(text) else None
        case "musicbrainz":
            try:
                parsed = uuid.UUID(text)
            except ValueError:
                return None
            canonical = str(parsed)
            return canonical if canonical == text else None
        case _:
            return None


def clean_external_ids(values: Mapping[str, str | int | None]) -> dict[str, str]:
    """Only the known keys whose values are valid, in canonical form."""
    cleaned: dict[str, str] = {}
    for key in EXTERNAL_ID_KEYS:
        value = normalize_external_id(key, values.get(key))
        if value is not None:
            cleaned[key] = value
    return cleaned
