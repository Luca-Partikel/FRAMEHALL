"""FRAMEHALL Source Manager: providers, URL safety and download permissions.

Public interface for other modules. Architecture: ADR-0010 and
``docs/sources/``. Subscriptions, monitoring, the download manager and the
API follow in later work packages (``docs/TASKS.md`` section 4.3).
"""

from framehall.sources.capabilities import (
    Capability,
    DownloadDecision,
    DownloadReason,
    DownloadRules,
    RightsBasis,
    decide_download,
)
from framehall.sources.errors import (
    CapabilityNotSupportedError,
    ConfigFieldError,
    NoProviderForUrlError,
    ProviderConfigError,
    ProviderDisabledError,
    ProviderRegistrationError,
    SourceError,
    UnknownProviderError,
    UrlRejectedError,
    UrlRejection,
)
from framehall.sources.models import (
    Availability,
    CollectionKind,
    CollectionPage,
    ItemKind,
    ItemReference,
    LicenseInfo,
    MediaFormat,
    RemoteItem,
    SubtitleTrack,
    Thumbnail,
)
from framehall.sources.provider import (
    Provider,
    ProviderConfig,
    ProviderContext,
    ProviderInfo,
    SelfTestCheck,
)
from framehall.sources.registry import (
    AcceptedUrl,
    InMemoryProviderStateStore,
    ProviderRegistry,
    ProviderState,
    ProviderStateStore,
    ProviderStatus,
    ProviderTestResult,
)
from framehall.sources.urls import (
    NetworkRules,
    NetworkScope,
    UrlPolicy,
    ValidatedUrl,
    check_destination,
    is_address_allowed,
    validate_redirect,
    validate_url,
)

__all__ = [
    "AcceptedUrl",
    "Availability",
    "Capability",
    "CapabilityNotSupportedError",
    "CollectionKind",
    "CollectionPage",
    "ConfigFieldError",
    "DownloadDecision",
    "DownloadReason",
    "DownloadRules",
    "InMemoryProviderStateStore",
    "ItemKind",
    "ItemReference",
    "LicenseInfo",
    "MediaFormat",
    "NetworkRules",
    "NetworkScope",
    "NoProviderForUrlError",
    "Provider",
    "ProviderConfig",
    "ProviderConfigError",
    "ProviderContext",
    "ProviderDisabledError",
    "ProviderInfo",
    "ProviderRegistrationError",
    "ProviderRegistry",
    "ProviderState",
    "ProviderStateStore",
    "ProviderStatus",
    "ProviderTestResult",
    "RemoteItem",
    "RightsBasis",
    "SelfTestCheck",
    "SourceError",
    "SubtitleTrack",
    "Thumbnail",
    "UnknownProviderError",
    "UrlPolicy",
    "UrlRejectedError",
    "UrlRejection",
    "ValidatedUrl",
    "check_destination",
    "decide_download",
    "is_address_allowed",
    "validate_redirect",
    "validate_url",
]
