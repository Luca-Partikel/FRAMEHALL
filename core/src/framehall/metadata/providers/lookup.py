"""Looking up a search query at a provider when the library does not have it.

``lookup_title("Inception", providers, language="de-DE")`` searches movies
and shows at the first configured provider, takes the best title match and
returns its details (genres, keywords, cast and crew), which
:func:`framehall.metadata.similar.profile_from_details` turns into the profile
that library items are compared with.

Only the query text goes to the provider, never anything about the account or
the library. Callers cache results per normalised query and limit how often
an account may trigger a lookup (``docs/metadata/PROVIDERS.md``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from framehall.metadata.matching import normalize_title, title_similarity
from framehall.metadata.models import Candidate, Details, MediaType
from framehall.metadata.providers.base import MetadataProvider
from framehall.metadata.providers.errors import ProviderNotConfiguredError
from framehall.metadata.search import split_title_year

MIN_QUERY_LENGTH: Final = 3
MIN_SIMILARITY: Final = 0.85
_EXACT: Final = 0.98


@dataclass(frozen=True, slots=True)
class _Ranked:
    exact: bool
    year_agrees: bool
    popularity: float
    similarity: float
    candidate: Candidate


def _rank(candidate: Candidate, title: str, full: str, year: int | None) -> _Ranked | None:
    names = [candidate.title, *([candidate.original_title] if candidate.original_title else [])]
    whole = max(title_similarity(full, name) for name in names)
    split = max(title_similarity(title, name) for name in names) if year is not None else 0.0
    year_agrees = (
        year is not None and candidate.year is not None and abs(candidate.year - year) <= 1
    )
    # "Blade Runner 2049" is a title; "Dune 1984" is a title and a year.
    similarity = max(whole, split if year_agrees else 0.0)
    if similarity < MIN_SIMILARITY:
        return None
    return _Ranked(
        exact=similarity >= _EXACT,
        year_agrees=year_agrees,
        popularity=candidate.popularity or 0.0,
        similarity=similarity,
        candidate=candidate,
    )


def best_lookup_candidate(query: str, candidates: Sequence[Candidate]) -> Candidate | None:
    """The candidate a query most likely means, or ``None`` when none is close.

    Exact titles beat near ones; among those, a matching year (``Dune 1984``)
    and then popularity decide, so ``Dune`` is the well-known film rather than
    an obscure namesake.
    """
    full = " ".join(query.split())
    title, year = split_title_year(full)
    ranked = [
        entry
        for candidate in candidates
        if (entry := _rank(candidate, title, full, year)) is not None
    ]
    if not ranked:
        return None
    best = max(
        ranked,
        key=lambda entry: (entry.exact, entry.year_agrees, entry.popularity, entry.similarity),
    )
    return best.candidate


async def lookup_title(
    query: str, providers: Sequence[MetadataProvider], *, language: str
) -> Details | None:
    """Details of the movie or show a query names, from the first configured provider.

    ``None`` when the query is shorter than :data:`MIN_QUERY_LENGTH`
    (normalised), no provider is configured, or nothing matches closely.
    Provider errors other than "not configured" propagate
    (:class:`framehall.metadata.providers.errors.MetadataProviderError`); the
    search endpoint shows no suggestions then.
    """
    if len(normalize_title(query).replace(" ", "")) < MIN_QUERY_LENGTH:
        return None
    full = " ".join(query.split())
    title, year = split_title_year(full)
    searches = [(full, None), *([(title, year)] if year is not None else [])]
    for provider in providers:
        kinds = [kind for kind in (MediaType.MOVIE, MediaType.SHOW) if kind in provider.media_types]
        try:
            results = await asyncio.gather(
                *(
                    provider.search(kind, text, wanted, language=language)
                    for kind in kinds
                    for text, wanted in searches
                )
            )
        except ProviderNotConfiguredError:
            continue
        unique = {
            (candidate.media_type, candidate.provider_id): candidate
            for found in results
            for candidate in found
        }
        best = best_lookup_candidate(full, list(unique.values()))
        if best is None:
            return None
        return await provider.details(best.media_type, best.provider_id, language=language)
    return None
