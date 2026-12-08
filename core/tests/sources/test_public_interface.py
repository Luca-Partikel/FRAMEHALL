"""Names other modules (metadata, media import) use from ``framehall.sources``."""

from __future__ import annotations

import framehall.sources as sources
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient, SafeResponse
from framehall.sources.jsonlimits import MAX_NESTING, nesting_exceeds
from framehall.sources.netinfo import detect_network_rules
from framehall.sources.urls import Resolver, system_resolver

SHARED = {
    "SafeHttpClient": SafeHttpClient,
    "SafeResponse": SafeResponse,
    "FetchError": FetchError,
    "FetchFailure": FetchFailure,
    "nesting_exceeds": nesting_exceeds,
    "MAX_NESTING": MAX_NESTING,
    "detect_network_rules": detect_network_rules,
    "Resolver": Resolver,
    "system_resolver": system_resolver,
}


def test_shared_helpers_are_exported() -> None:
    for name, value in SHARED.items():
        assert name in sources.__all__
        assert getattr(sources, name) is value


def test_every_exported_name_exists() -> None:
    assert len(set(sources.__all__)) == len(sources.__all__)
    for name in sources.__all__:
        assert hasattr(sources, name), name
