"""The provider interface every source integration implements.

A provider is a class with a :class:`ProviderInfo` declaration and the
methods for the capabilities it declares. The registry checks at
registration that declaration and implementation agree: a provider cannot
declare a capability it does not implement, nor implement one it does not
declare. Callers still check capabilities before calling (ADR-0010).
"""

from __future__ import annotations

import re
import types
import typing
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar, Final

import httpx
from pydantic import BaseModel, ConfigDict, SecretBytes, SecretStr

from framehall.logging import is_sensitive_key
from framehall.sources.capabilities import Capability, DownloadRules, RightsBasis
from framehall.sources.egress import Connector, GatewayAddress
from framehall.sources.errors import CapabilityNotSupportedError, ProviderRegistrationError
from framehall.sources.models import (
    CollectionKind,
    CollectionPage,
    MediaFormat,
    RemoteItem,
    SearchPage,
    SearchQuery,
    SubtitleTrack,
    check_remote_url,
)
from framehall.sources.transfer import DownloadOutcome, ProgressCallback
from framehall.sources.urls import (
    NetworkRules,
    Resolver,
    UrlPolicy,
    ValidatedUrl,
    system_resolver,
)

PROVIDER_ID_PATTERN: Final = re.compile(r"^[a-z][a-z0-9-]{1,39}$")


class ProviderConfig(BaseModel):
    """Base class for provider settings. Use ``SecretStr`` for credentials.

    Unknown keys are rejected, so a typo in a setting is an error, not a
    silently ignored value.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True, slots=True)
class ProviderInfo:
    """Static declaration of a provider, shown to administrators."""

    id: str
    name: str
    description: str
    capabilities: frozenset[Capability]
    url_policy: UrlPolicy
    download_rules: DownloadRules = field(default_factory=DownloadRules)
    config_model: type[ProviderConfig] = ProviderConfig
    enabled_by_default: bool = False
    terms_url: str | None = None
    limitations: tuple[str, ...] = ()
    attribution: str | None = None
    """Source note that clients show wherever the provider's data appears."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class ToolPaths:
    """Programs that providers may start, from server configuration.

    Never provider configuration: whoever can change a provider setting
    through the API must not choose which program the server runs (security
    review Y-2). ``None`` means the name is looked up on the server's
    ``PATH`` when needed.
    """

    ffmpeg: Path | None = None
    deno: Path | None = None

    def __post_init__(self) -> None:
        for name in ("ffmpeg", "deno"):
            value = getattr(self, name)
            if value is None:
                continue
            text = str(value)
            if not value.is_absolute() or not text.isprintable() or len(text) > 4096:
                msg = f"{name} must be an absolute path"
                raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """Server-wide services and rules the registry hands to every provider.

    Providers never open network connections outside these: tests replace
    the resolver and the HTTP transport.
    """

    resolver: Resolver = system_resolver
    network_rules: NetworkRules = field(default_factory=NetworkRules)
    http_transport: httpx.AsyncBaseTransport | None = None
    clock: Callable[[], datetime] = _utc_now
    state_directory: Path | None = None
    """Where providers keep caches (each in a subdirectory named by its id)."""
    protected_paths: frozenset[Path] = frozenset()
    """Directories no local source may expose (configuration, data, database)."""
    egress_connector: Connector | None = None
    """How the egress proxy opens upstream connections; tests inject one."""
    egress_gateway: GatewayAddress | None = None
    """The egress gateway every connection goes through (the ``downloader``
    container); ``None`` connects directly after the checks."""
    tools: ToolPaths = field(default_factory=ToolPaths)
    """Programs providers may start (FFmpeg, deno), from server configuration."""


@dataclass(frozen=True, slots=True)
class DownloadRequest:
    """What the download manager asks a provider to fetch (``Provider.fetch``).

    ``external_id`` is the item's id at the provider (for direct URLs the
    URL). ``rights_basis`` is what the administrator recorded for this
    download; ``options`` are provider choices such as ``quality``.
    """

    external_id: str
    rights_basis: RightsBasis | None = None
    options: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SelfTestCheck:
    name: str
    passed: bool
    detail: str = ""


class Provider(ABC):
    """Base class of all providers.

    Subclasses set ``info`` and override the methods of the capabilities
    they declare. The default implementations raise
    :class:`CapabilityNotSupportedError`.
    """

    info: ClassVar[ProviderInfo]

    def __init__(self, config: ProviderConfig, context: ProviderContext | None = None) -> None:
        self.config = config
        self.context = context or ProviderContext()

    @property
    def url_policy(self) -> UrlPolicy:
        """The URL policy in effect, with the server-wide network rules applied."""
        return replace(self.info.url_policy, network=self.context.network_rules)

    @abstractmethod
    def handles(self, url: ValidatedUrl) -> bool:
        """Whether this provider recognises ``url``.

        Called only for URLs that already passed the provider's URL policy.
        """

    def _unsupported(self, capability: Capability) -> CapabilityNotSupportedError:
        return CapabilityNotSupportedError(self.info.id, capability.value)

    async def resolve_item(self, url: ValidatedUrl) -> RemoteItem:
        raise self._unsupported(Capability.RESOLVE_ITEM)

    async def list_playlist(
        self, url: ValidatedUrl, *, cursor: str | None = None
    ) -> CollectionPage:
        raise self._unsupported(Capability.LIST_PLAYLIST)

    async def list_channel(self, url: ValidatedUrl, *, cursor: str | None = None) -> CollectionPage:
        raise self._unsupported(Capability.LIST_CHANNEL)

    async def list_directory(self, location: str, *, cursor: str | None = None) -> CollectionPage:
        raise self._unsupported(Capability.LIST_DIRECTORY)

    async def search(self, query: SearchQuery, *, cursor: str | None = None) -> SearchPage:
        raise self._unsupported(Capability.SEARCH)

    async def get_item(self, external_id: str) -> RemoteItem:
        """The item with ``external_id`` from an earlier search (``search`` capability)."""
        raise self._unsupported(Capability.SEARCH)

    async def list_formats(self, item: RemoteItem) -> Sequence[MediaFormat]:
        raise self._unsupported(Capability.LIST_FORMATS)

    async def list_subtitles(self, item: RemoteItem) -> Sequence[SubtitleTrack]:
        raise self._unsupported(Capability.SUBTITLES)

    async def fetch(
        self,
        request: DownloadRequest,
        directory: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> DownloadOutcome:
        """Download one item into ``directory`` (``download`` capability).

        ``directory`` is the download's own work directory: the provider
        keeps partial files there with a ``.part`` suffix (or in a folder of
        its own) and gives the finished file its final name only once it is
        complete, so the download manager can tell the two apart and resume.
        The provider checks the download permission itself as well. On
        cancellation it stops any thread or process it started.

        ``fetch`` may raise, other than by being cancelled, only after every
        thread and child process it started has stopped: the download
        manager closes the work directory as soon as ``fetch`` returns or
        raises, and only a cancelled attempt (or one stopped at its time
        limit) keeps it open for a while (DOWNLOADS.md section 9).
        """
        raise self._unsupported(Capability.DOWNLOAD)

    def valid_external_id(self, external_id: str) -> bool:
        """Whether ``external_id`` has the form of this provider's item ids.

        Syntax only, no network. Core checks every id that a monitoring
        result names before it stores it or asks for its details
        (subscriptions, security note SUB-3). Providers that monitor
        override it; the default accepts nothing.
        """
        return False

    def collection_kind(self, url: ValidatedUrl) -> CollectionKind | None:
        """What kind of collection ``url`` points to; ``None`` for anything else.

        Syntax only, no network. Core checks that a playlist subscription
        is given a playlist and a channel subscription a channel (WP-S6).
        Providers that list playlists or channels override it.
        """
        return None

    def is_item_url(self, url: ValidatedUrl, external_id: str) -> bool:
        """Whether ``url`` is the link of the item ``external_id`` itself.

        Syntax only, no network. A playlist or channel listing names each
        item with a link, which Core hands to the downloader to resolve the
        item: Core first checks that the link points at that item and not,
        say, at another playlist (subscriptions, security note SUB-3).
        Providers that list playlists or channels override it; the default
        accepts nothing.
        """
        return False

    @property
    def private_copy_confirmed(self) -> bool:
        """Whether the administrator confirmed private use (``DownloadRules.private_copy``)."""
        return False

    def external_link(self, item: RemoteItem) -> str:
        """Link to the operator's own player for ``item``."""
        if Capability.EXTERNAL_LINK not in self.info.capabilities:
            raise self._unsupported(Capability.EXTERNAL_LINK)
        check_remote_url(item.url)
        return item.url

    async def self_test(self) -> Sequence[SelfTestCheck]:
        """Check the configuration and, where useful, the provider's backend.

        Must not download media. The default only reports that the
        configuration was accepted.
        """
        return [SelfTestCheck(name="configuration", passed=True)]


# Capabilities that need methods of their own.
_CAPABILITY_METHODS: Final = {
    Capability.RESOLVE_ITEM: ("resolve_item",),
    Capability.LIST_PLAYLIST: ("list_playlist",),
    Capability.LIST_CHANNEL: ("list_channel",),
    Capability.LIST_DIRECTORY: ("list_directory",),
    Capability.SEARCH: ("search", "get_item"),
    Capability.LIST_FORMATS: ("list_formats",),
    Capability.SUBTITLES: ("list_subtitles",),
    Capability.DOWNLOAD: ("fetch",),
}

_ITEM_SOURCES: Final = frozenset({Capability.RESOLVE_ITEM, Capability.SEARCH})

# A capability on the left needs at least one of the capabilities on the right.
_CAPABILITY_REQUIREMENTS: Final = {
    Capability.MONITOR: frozenset(
        {
            Capability.LIST_PLAYLIST,
            Capability.LIST_CHANNEL,
            Capability.LIST_DIRECTORY,
            Capability.SEARCH,
        }
    ),
    Capability.LIST_FORMATS: _ITEM_SOURCES,
    Capability.SUBTITLES: _ITEM_SOURCES,
    Capability.DOWNLOAD: _ITEM_SOURCES | {Capability.LIST_DIRECTORY},
    Capability.EXTERNAL_LINK: _ITEM_SOURCES,
}


_SECRET_TYPES: Final = (SecretStr, SecretBytes)


def _field_types(annotation: object) -> tuple[object, ...]:
    origin = typing.get_origin(annotation)
    if origin is typing.Union or origin is types.UnionType:
        return tuple(arg for arg in typing.get_args(annotation) if arg is not type(None))
    return (annotation,)


# Names that end in "key" but hold no secret.
_NOT_SECRET_KEY_NAMES: Final = frozenset({"sort_key", "group_key", "cache_key", "dedupe_key"})
_EXTRA_SECRET_NAMES: Final = ("passphrase", "netrc")


def is_secret_field_name(name: str) -> bool:
    """Whether a config field name suggests a secret.

    Covers the log redaction names (``password``, ``token``, ``api_key``...) and
    further ones such as ``access_key``, ``signing_key``, ``passphrase`` and
    ``netrc``: any name ending in ``key`` or ``keys`` except a few known
    harmless ones. The harmless names are checked first, so they stay
    harmless however broadly the log redaction matches ``key`` names.
    """
    lowered = name.lower()
    if lowered in _NOT_SECRET_KEY_NAMES:
        return False
    if is_sensitive_key(lowered) or any(part in lowered for part in _EXTRA_SECRET_NAMES):
        return True
    return lowered.endswith(("key", "keys"))


def unprotected_secret_fields(model: type[BaseModel], prefix: str = "") -> list[str]:
    """Fields with sensitive names (``api_key``, ``password``, ``cookies``...)
    that are not typed ``SecretStr`` or ``SecretBytes``."""
    found: list[str] = []
    for name, model_field in model.model_fields.items():
        kinds = _field_types(model_field.annotation)
        if is_secret_field_name(name) and not all(kind in _SECRET_TYPES for kind in kinds):
            found.append(prefix + name)
        for kind in kinds:
            if isinstance(kind, type) and issubclass(kind, BaseModel):
                found.extend(unprotected_secret_fields(kind, f"{prefix}{name}."))
    return found


def _contains_secret(annotation: object, seen: set[type[BaseModel]]) -> bool:
    if annotation in _SECRET_TYPES:
        return True
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation in seen:
            return False
        seen.add(annotation)
        return any(
            _contains_secret(model_field.annotation, seen)
            for model_field in annotation.model_fields.values()
        )
    return any(_contains_secret(arg, seen) for arg in typing.get_args(annotation))


def nested_secret_fields(model: type[BaseModel]) -> list[str]:
    """Top-level fields that hold secrets other than as a plain secret value.

    The registry masks secrets and keeps them when an update omits them only
    for top-level ``SecretStr``/``SecretBytes`` fields (optionally ``None``),
    so secrets inside nested models, lists or mappings are refused.
    """
    found: list[str] = []
    for name, model_field in model.model_fields.items():
        for kind in _field_types(model_field.annotation):
            if kind not in _SECRET_TYPES and _contains_secret(kind, set()):
                found.append(name)
                break
    return found


def validate_provider_class(cls: type[Provider]) -> ProviderInfo:
    """Check that a provider class is consistent; return its declaration."""
    info = getattr(cls, "info", None)
    if not isinstance(info, ProviderInfo):
        msg = f"{cls.__name__} has no ProviderInfo declaration"
        raise ProviderRegistrationError(msg)
    problems: list[str] = []
    if not PROVIDER_ID_PATTERN.fullmatch(info.id):
        problems.append(f"id {info.id!r} must match {PROVIDER_ID_PATTERN.pattern}")
    if not info.name.strip():
        problems.append("name must not be empty")
    if not info.capabilities:
        problems.append("at least one capability is required")
    for capability, methods in _CAPABILITY_METHODS.items():
        declared = capability in info.capabilities
        for method in methods:
            implemented = getattr(cls, method) is not getattr(Provider, method)
            if declared and not implemented:
                problems.append(f"declares {capability.value} but does not implement {method}()")
            if implemented and not declared:
                problems.append(f"implements {method}() but does not declare {capability.value}")
    for capability, required in _CAPABILITY_REQUIREMENTS.items():
        if capability in info.capabilities and not required & info.capabilities:
            names = " or ".join(sorted(item.value for item in required))
            problems.append(f"{capability.value} requires {names}")
    has_download = Capability.DOWNLOAD in info.capabilities
    if has_download and not info.download_rules.permits_any:
        problems.append("declares download but its download rules permit nothing")
    if not has_download and info.download_rules.permits_any:
        problems.append("has download rules but does not declare download")
    if not (isinstance(info.config_model, type) and issubclass(info.config_model, ProviderConfig)):
        problems.append("config_model must be a ProviderConfig subclass")
    else:
        for name in unprotected_secret_fields(info.config_model):
            problems.append(f"config field {name} looks sensitive and must be SecretStr")
        for name in nested_secret_fields(info.config_model):
            problems.append(f"config field {name} nests secrets; make them top-level fields")
    if problems:
        msg = f"provider {info.id!r} is invalid: " + "; ".join(problems)
        raise ProviderRegistrationError(msg)
    return info
