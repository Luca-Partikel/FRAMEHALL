"""Providers that ship with FRAMEHALL.

Register them in this order: URL routing picks the first enabled provider
that accepts a URL, and the direct URL provider accepts any public URL, so
it comes last.
"""

from framehall.sources.provider import Provider
from framehall.sources.providers.direct_url import DirectUrlConfig, DirectUrlProvider, Probe
from framehall.sources.providers.local_directory import (
    LocalDirectoryConfig,
    LocalDirectoryProvider,
)
from framehall.sources.providers.mediathekview import MediathekViewConfig, MediathekViewProvider
from framehall.sources.providers.youtube import YouTubeConfig, YouTubeProvider
from framehall.sources.transfer import DownloadOutcome

BUILTIN_PROVIDERS: tuple[type[Provider], ...] = (
    LocalDirectoryProvider,
    MediathekViewProvider,
    YouTubeProvider,
    DirectUrlProvider,
)

__all__ = [
    "BUILTIN_PROVIDERS",
    "DirectUrlConfig",
    "DirectUrlProvider",
    "DownloadOutcome",
    "LocalDirectoryConfig",
    "LocalDirectoryProvider",
    "MediathekViewConfig",
    "MediathekViewProvider",
    "Probe",
    "YouTubeConfig",
    "YouTubeProvider",
]
