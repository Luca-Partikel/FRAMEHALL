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
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import ClassVar, Final

from pydantic import BaseModel, ConfigDict, SecretBytes, SecretStr

from framehall.logging import is_sensitive_key
from framehall.sources.capabilities import Capability, DownloadRules
from framehall.sources.errors import CapabilityNotSupportedError, ProviderRegistrationError
from framehall.sources.models import (
    CollectionPage,
    MediaFormat,
    RemoteItem,
    SubtitleTrack,
    check_remote_url,
)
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


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """Server-wide services and rules the registry hands to every provider."""

    resolver: Resolver = system_resolver
    network_rules: NetworkRules = field(default_factory=NetworkRules)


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

    async def list_formats(self, item: RemoteItem) -> Sequence[MediaFormat]:
        raise self._unsupported(Capability.LIST_FORMATS)

    async def list_subtitles(self, item: RemoteItem) -> Sequence[SubtitleTrack]:
        raise self._unsupported(Capability.SUBTITLES)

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


# Capabilities that need a method of their own.
_CAPABILITY_METHODS: Final = {
    Capability.RESOLVE_ITEM: "resolve_item",
    Capability.LIST_PLAYLIST: "list_playlist",
    Capability.LIST_CHANNEL: "list_channel",
    Capability.LIST_FORMATS: "list_formats",
    Capability.SUBTITLES: "list_subtitles",
}

# A capability on the left needs at least one of the capabilities on the right.
_CAPABILITY_REQUIREMENTS: Final = {
    Capability.MONITOR: frozenset({Capability.LIST_PLAYLIST, Capability.LIST_CHANNEL}),
    Capability.LIST_FORMATS: frozenset({Capability.RESOLVE_ITEM}),
    Capability.SUBTITLES: frozenset({Capability.RESOLVE_ITEM}),
    Capability.DOWNLOAD: frozenset({Capability.RESOLVE_ITEM}),
    Capability.EXTERNAL_LINK: frozenset({Capability.RESOLVE_ITEM}),
}


_SECRET_TYPES: Final = (SecretStr, SecretBytes)


def _field_types(annotation: object) -> tuple[object, ...]:
    origin = typing.get_origin(annotation)
    if origin is typing.Union or origin is types.UnionType:
        return tuple(arg for arg in typing.get_args(annotation) if arg is not type(None))
    return (annotation,)


def unprotected_secret_fields(model: type[BaseModel], prefix: str = "") -> list[str]:
    """Fields with sensitive names (``api_key``, ``password``, ``cookies``...)
    that are not typed ``SecretStr`` or ``SecretBytes``."""
    found: list[str] = []
    for name, model_field in model.model_fields.items():
        kinds = _field_types(model_field.annotation)
        if (is_sensitive_key(name) or name.lower() in {"cookies", "cookie_file"}) and not all(
            kind in _SECRET_TYPES for kind in kinds
        ):
            found.append(prefix + name)
        for kind in kinds:
            if isinstance(kind, type) and issubclass(kind, BaseModel):
                found.extend(unprotected_secret_fields(kind, f"{prefix}{name}."))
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
    for capability, method in _CAPABILITY_METHODS.items():
        implemented = getattr(cls, method) is not getattr(Provider, method)
        declared = capability in info.capabilities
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
    if problems:
        msg = f"provider {info.id!r} is invalid: " + "; ".join(problems)
        raise ProviderRegistrationError(msg)
    return info
