"""Identifying a library item at the configured providers.

The metadata job (Backend wiring) calls :func:`identify` for every movie and
show that is not matched yet. Order of evidence:

1. an id of the provider itself from the file name or ``.nfo`` (trusted),
2. another provider's id (``imdb``, ``tvdb``) looked up at the provider,
3. a title search ranked by :func:`framehall.metadata.matching.choose`,
4. when that finds no clear match, up to three more searches: the title
   without language labels and the part after a series prefix (``Skyfall``
   for ``James Bond 007 - Skyfall (Englisch)``, see
   :func:`framehall.metadata.naming.title_fallbacks`). Without a year, a
   match found only through a part of the title needs an administrator's
   confirmation: an episode of a series often shares its title with an
   unrelated film, and a match brings that film's age rating.

Providers are asked in the given order (TMDB first, TVmaze as the fallback
for shows). Provider errors other than "not configured" propagate, so the
job retries later instead of recording a wrong "unmatched".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final

import structlog

from framehall.metadata.ids import EXTERNAL_ID_KEYS, clean_external_ids
from framehall.metadata.matching import MatchQuery, MatchResult, MatchState, ScoredCandidate, choose
from framehall.metadata.models import Candidate, MediaType
from framehall.metadata.naming import ParsedMedia, title_fallbacks, title_without_labels
from framehall.metadata.nfo import NfoData
from framehall.metadata.providers.base import MetadataProvider
from framehall.metadata.providers.errors import ProviderNotConfiguredError

log = structlog.get_logger(__name__)

_MAX_FALLBACKS: Final = 3


@dataclass(frozen=True, slots=True)
class Identification:
    """The outcome for one item. ``provider_id`` is set only when ``matched``."""

    state: MatchState
    provider: str | None
    provider_id: str | None
    candidates: tuple[ScoredCandidate, ...]

    @classmethod
    def unmatched(cls) -> Identification:
        return cls(MatchState.UNMATCHED, None, None, ())


def match_query(parsed: ParsedMedia, nfo: NfoData | None = None) -> MatchQuery | None:
    """The query for a movie or a show, or ``None`` for items no provider covers.

    Episodes are identified through their show (``show_title``, ``show_year``);
    the ``.nfo`` file's title, year and ids win over the file name.
    """
    nfo_ids = nfo.external_ids if nfo is not None else {}
    if parsed.kind == "movie":
        media_type, title, year = MediaType.MOVIE, parsed.title, parsed.year
        if nfo is not None and nfo.kind == "movie":
            title, year = nfo.title or title, nfo.year or year
    elif parsed.kind == "episode":
        media_type, title, year = MediaType.SHOW, parsed.show_title, parsed.show_year
        if nfo is not None and nfo.kind == "show":
            title, year = nfo.title or title, nfo.year or year
        else:
            nfo_ids = {}  # an episode nfo names the episode's ids, not the show's
    else:
        return None
    if not title:
        return None
    alternatives = tuple(
        alternative
        for alternative in ((nfo.original_title,) if nfo is not None else ())
        if alternative and alternative != title
    )
    return MatchQuery(
        media_type=media_type,
        title=title,
        year=year,
        alternative_titles=alternatives,
        external_ids=clean_external_ids({**parsed.external_ids, **nfo_ids}),
        # Parts of a file name only help when the title came from the file name.
        fallback_titles=None if title == parsed.title else (),
    )


async def identify(
    query: MatchQuery, providers: Sequence[MetadataProvider], *, language: str
) -> Identification:
    """Find ``query`` at ``providers``; the first clear match wins."""
    fallback: Identification | None = None
    for provider in providers:
        if not provider.supports(query.media_type):
            continue
        try:
            found = await _identify_at(query, provider, language=language)
        except ProviderNotConfiguredError:
            log.info("metadata_provider_skipped", provider=provider.name, reason="not_configured")
            continue
        if found.state is MatchState.MATCHED:
            return found
        if found.state is MatchState.NEEDS_CONFIRMATION and fallback is None:
            fallback = found
    return fallback or Identification.unmatched()


async def _identify_at(
    query: MatchQuery, provider: MetadataProvider, *, language: str
) -> Identification:
    own_id = query.external_ids.get(provider.name)
    if own_id is not None:
        return Identification(MatchState.MATCHED, provider.name, own_id, ())
    for key in EXTERNAL_ID_KEYS:
        value = query.external_ids.get(key)
        if value is None or key == provider.name:
            continue
        found = await provider.find(query.media_type, key, value)
        if len(found) == 1:
            scored = ScoredCandidate(found[0], 1.0, by_external_id=True)
            return Identification(
                MatchState.MATCHED, provider.name, found[0].provider_id, (scored,)
            )
    result = await _search_and_choose(query, provider, language=language)
    if result.state is not MatchState.MATCHED:
        same_title = title_without_labels(query.title)
        for fallback in _fallbacks(query):
            retry = replace(query, title=fallback, alternative_titles=(), fallback_titles=())
            retried = await _search_and_choose(retry, provider, language=language)
            if (
                retried.state is MatchState.MATCHED
                and fallback != same_title
                and query.year is None
            ):
                # Security MN-1: a part of the title can name another film, and a
                # match applies its age rating. Without a year, an administrator decides.
                retried = replace(retried, state=MatchState.NEEDS_CONFIRMATION)
            if _better(retried, result):
                result = retried
            if result.state is MatchState.MATCHED:
                break
    if result.state is MatchState.MATCHED and result.best is not None:
        return Identification(
            MatchState.MATCHED, provider.name, result.best.candidate.provider_id, result.ranked
        )
    return Identification(result.state, provider.name, None, result.ranked)


def _better(found: MatchResult, current: MatchResult) -> bool:
    """Whether a fallback search's result replaces the current one."""
    if found.state is MatchState.MATCHED:
        return True
    if found.state is not MatchState.NEEDS_CONFIRMATION or found.best is None:
        return False
    if current.state is MatchState.UNMATCHED or current.best is None:
        return True
    return current.state is MatchState.NEEDS_CONFIRMATION and found.best.score > current.best.score


def _fallbacks(query: MatchQuery) -> tuple[str, ...]:
    titles = query.fallback_titles
    if titles is None:
        titles = title_fallbacks(query.title)
    tried = {query.title, *query.alternative_titles}
    return tuple(title for title in titles if title not in tried)[:_MAX_FALLBACKS]


async def _search_and_choose(
    query: MatchQuery, provider: MetadataProvider, *, language: str
) -> MatchResult:
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for title in (query.title, *query.alternative_titles):
        for candidate in await provider.search(
            query.media_type, title, query.year, language=language
        ):
            if candidate.provider_id not in seen:
                seen.add(candidate.provider_id)
                candidates.append(candidate)
    return choose(query, candidates)
