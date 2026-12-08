"""Metadata providers: TMDB, TVmaze and the opt-in IMDb ratings import.

Public interface for other modules. Separate from :mod:`framehall.metadata`
because it opens network connections (through the Source Manager's
:class:`SafeHttpClient`); the parsers in :mod:`framehall.metadata` do not.
Terms of every provider: ``docs/metadata/PROVIDERS.md``.
"""

from framehall.metadata.providers.base import MetadataProvider, check_language
from framehall.metadata.providers.errors import (
    MetadataProviderError,
    ProviderAuthError,
    ProviderNotConfiguredError,
    ProviderNotFoundError,
    ProviderRateLimitedError,
    ProviderResponseError,
    ProviderUnavailableError,
)
from framehall.metadata.providers.http import (
    FetchedImage,
    ProviderHttp,
    RateLimiter,
    image_type,
    provider_policy,
)
from framehall.metadata.providers.identify import Identification, identify, match_query
from framehall.metadata.providers.imdb import (
    ATTRIBUTION as IMDB_ATTRIBUTION,
)
from framehall.metadata.providers.imdb import (
    ImdbConsent,
    import_imdb_ratings,
    select_ratings,
)
from framehall.metadata.providers.lookup import best_lookup_candidate, lookup_title
from framehall.metadata.providers.tmdb import TmdbProvider, check_api_key, tmdb_http
from framehall.metadata.providers.tvmaze import TvmazeProvider, tvmaze_http

__all__ = [
    "IMDB_ATTRIBUTION",
    "FetchedImage",
    "Identification",
    "ImdbConsent",
    "MetadataProvider",
    "MetadataProviderError",
    "ProviderAuthError",
    "ProviderHttp",
    "ProviderNotConfiguredError",
    "ProviderNotFoundError",
    "ProviderRateLimitedError",
    "ProviderResponseError",
    "ProviderUnavailableError",
    "RateLimiter",
    "TmdbProvider",
    "TvmazeProvider",
    "best_lookup_candidate",
    "check_api_key",
    "check_language",
    "identify",
    "image_type",
    "import_imdb_ratings",
    "lookup_title",
    "match_query",
    "provider_policy",
    "select_ratings",
    "tmdb_http",
    "tvmaze_http",
]
