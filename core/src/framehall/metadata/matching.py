"""Choosing the provider entry that a library item is.

The matcher compares what the file says (title, year, id hints from the name
or an ``.nfo`` file) with provider search results and decides:

- ``matched``: one candidate is clearly right (an id from the file, or a very
  close title and year with a clear lead over the next candidate);
- ``needs_confirmation``: plausible candidates, but an administrator should
  pick (remakes in the same year, titles that differ, no year);
- ``unmatched``: nothing plausible.

It is pure: providers are queried elsewhere, so the rules here are tested
without any network access.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from framehall.metadata.models import Candidate, MediaType

MATCH_THRESHOLD: Final = 0.9
MATCH_LEAD: Final = 0.08
CONFIRM_THRESHOLD: Final = 0.6
MAX_CANDIDATES: Final = 10

_ARTICLES: Final = frozenset(
    {"the", "a", "an", "der", "die", "das", "le", "la", "les", "l", "el", "il", "lo", "de", "het"}
)
_ROMAN: Final = {
    "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9",
    "x": "10",
}  # fmt: skip
_NON_WORD: Final = re.compile(r"[^\w]+")
_COUNTRY_CODES: Final = frozenset({"us", "uk", "gb", "de", "au", "ca", "nz", "fr", "jp"})
_CENTURIES: Final = frozenset({"18", "19", "20"})


class MatchState(StrEnum):
    MATCHED = "matched"
    NEEDS_CONFIRMATION = "needs_confirmation"
    UNMATCHED = "unmatched"


@dataclass(frozen=True, slots=True)
class MatchQuery:
    """What a library item says about itself."""

    media_type: MediaType
    title: str
    year: int | None = None
    alternative_titles: tuple[str, ...] = ()
    external_ids: Mapping[str, str] = field(default_factory=dict, hash=False)
    fallback_titles: tuple[str, ...] | None = None
    """Tried one by one, as the title, only when the title and the alternative
    titles find no clear match. ``None`` derives them from the title the way a
    file name is read (``Skyfall`` for ``James Bond 007 - Skyfall``); ``()``
    tries none."""


@dataclass(frozen=True, slots=True)
class ScoredCandidate:
    candidate: Candidate
    score: float
    by_external_id: bool = False


@dataclass(frozen=True, slots=True)
class MatchResult:
    state: MatchState
    best: ScoredCandidate | None
    ranked: tuple[ScoredCandidate, ...]


def _without_suffixes(text: str) -> str:
    """``text`` without a trailing country code like ``(US)``, then a year like ``(1999)``.

    Read from the end with string checks: a regular expression that allows white
    space before the suffix starts again at every character of a long run of white
    space and takes quadratic time.
    """
    trimmed = text.rstrip()
    if (
        len(trimmed) >= 4
        and trimmed[-4] == "("
        and trimmed[-1] == ")"
        and trimmed[-3:-1].casefold() in _COUNTRY_CODES
    ):
        text = trimmed = trimmed[:-4].rstrip()
    if (
        len(trimmed) >= 6
        and trimmed[-6] == "("
        and trimmed[-1] == ")"
        and trimmed[-5:-3] in _CENTURIES
        and trimmed[-3:-1].isdecimal()
    ):
        text = trimmed[:-6].rstrip()
    return text


def normalize_title(text: str) -> str:
    """Comparable form of a title: no accents, case, punctuation or leading article.

    ``"The Lord of the Rings: The Two Towers"`` and ``"Lord of the Rings -
    The Two Towers"`` both become ``"lord of the rings the two towers"``;
    Roman numerals from II to X become digits.
    """
    text = _without_suffixes(text)
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    lowered = stripped.casefold().replace("&", " and ").replace("'", "").replace("\u2019", "")
    words = [word for word in _NON_WORD.split(lowered) if word]
    words = [_ROMAN.get(word, word) for word in words]
    if len(words) > 1 and words[0] in _ARTICLES:
        words = words[1:]
    return " ".join(words)


def title_similarity(left: str, right: str) -> float:
    """Similarity of two titles from 0 to 1 after :func:`normalize_title`."""
    a, b = normalize_title(left), normalize_title(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a.replace(" ", "") == b.replace(" ", ""):
        return 0.98
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _year_adjustment(query_year: int | None, candidate_year: int | None) -> float:
    if query_year is None or candidate_year is None:
        return -0.05
    difference = abs(query_year - candidate_year)
    if difference == 0:
        return 0.0
    if difference == 1:
        return -0.05  # festival premiere vs. release, or a December release
    return -0.3


def _shares_id(query: MatchQuery, candidate: Candidate) -> bool:
    if candidate.provider in query.external_ids and (
        query.external_ids[candidate.provider] == candidate.provider_id
    ):
        return True
    return any(
        key in candidate.external_ids and candidate.external_ids[key] == value
        for key, value in query.external_ids.items()
    )


def score_candidate(query: MatchQuery, candidate: Candidate) -> ScoredCandidate:
    if _shares_id(query, candidate):
        return ScoredCandidate(candidate, 1.0, by_external_id=True)
    if candidate.media_type is not query.media_type:
        return ScoredCandidate(candidate, 0.0)
    titles = (query.title, *query.alternative_titles)
    offered = [candidate.title, *([candidate.original_title] if candidate.original_title else [])]
    similarity = max(title_similarity(mine, theirs) for mine in titles for theirs in offered)
    score = similarity + _year_adjustment(query.year, candidate.year)
    return ScoredCandidate(candidate, round(min(1.0, max(0.0, score)), 4))


def choose(query: MatchQuery, candidates: Sequence[Candidate]) -> MatchResult:
    """Rank ``candidates`` for ``query`` and decide the match state."""
    scored = [score_candidate(query, candidate) for candidate in candidates]
    ranked = tuple(
        sorted(
            scored,
            key=lambda item: (
                not item.by_external_id,
                -item.score,
                -(item.candidate.popularity or 0.0),
            ),
        )[:MAX_CANDIDATES]
    )
    if not ranked or ranked[0].score < CONFIRM_THRESHOLD:
        return MatchResult(MatchState.UNMATCHED, None, ranked)
    best = ranked[0]
    if best.by_external_id:
        return MatchResult(MatchState.MATCHED, best, ranked)
    runner_up = ranked[1].score if len(ranked) > 1 else 0.0
    if best.score >= MATCH_THRESHOLD and best.score - runner_up >= MATCH_LEAD:
        return MatchResult(MatchState.MATCHED, best, ranked)
    return MatchResult(MatchState.NEEDS_CONFIRMATION, best, ranked)
