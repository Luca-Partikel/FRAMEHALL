"""Errors raised by the Source Manager.

Every error has a stable machine-readable ``code``. Messages never contain
the submitted URL or configuration values, because those can carry tokens
or credentials; the API layer (WP-S9) maps the codes to problem details.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Final

from pydantic import ValidationError


class SourceError(Exception):
    """Base class of all Source Manager errors."""

    code: ClassVar[str] = "source_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UrlRejection(StrEnum):
    """Why a URL was refused. The values are part of the API contract."""

    INVALID = "invalid_url"
    TOO_LONG = "url_too_long"
    SCHEME_NOT_ALLOWED = "scheme_not_allowed"
    CREDENTIALS = "credentials_in_url"
    HOST_MISSING = "host_missing"
    HOST_NOT_ALLOWED = "host_not_allowed"
    INTERNAL_HOST = "internal_host"
    AMBIGUOUS_HOST = "ambiguous_host"
    PORT_NOT_ALLOWED = "port_not_allowed"
    ADDRESS_NOT_ALLOWED = "address_not_allowed"
    RESOLUTION_FAILED = "resolution_failed"
    INSECURE_REDIRECT = "insecure_redirect"
    TOO_MANY_REDIRECTS = "too_many_redirects"


_REJECTION_MESSAGES = {
    UrlRejection.INVALID: "The URL is not a valid absolute URL.",
    UrlRejection.TOO_LONG: "The URL is too long.",
    UrlRejection.SCHEME_NOT_ALLOWED: "The URL scheme is not allowed for this source.",
    UrlRejection.CREDENTIALS: "URLs must not contain a user name or password.",
    UrlRejection.HOST_MISSING: "The URL has no host.",
    UrlRejection.HOST_NOT_ALLOWED: "The host is not supported by this source.",
    UrlRejection.INTERNAL_HOST: "Internal host names are not allowed.",
    UrlRejection.AMBIGUOUS_HOST: "The host is written in an ambiguous numeric form.",
    UrlRejection.PORT_NOT_ALLOWED: "The port is not allowed for this source.",
    UrlRejection.ADDRESS_NOT_ALLOWED: "The host points to a network address that is not allowed.",
    UrlRejection.RESOLUTION_FAILED: "The host name could not be resolved.",
    UrlRejection.INSECURE_REDIRECT: "A redirect from HTTPS to HTTP was refused.",
    UrlRejection.TOO_MANY_REDIRECTS: "Too many redirects.",
}


class UrlRejectedError(SourceError):
    """A URL failed validation or the server-side request forgery checks."""

    code: ClassVar[str] = "url_rejected"

    def __init__(self, reason: UrlRejection) -> None:
        super().__init__(_REJECTION_MESSAGES[reason])
        self.reason = reason


class ProviderRegistrationError(SourceError):
    """A provider class is inconsistent and cannot be registered."""

    code: ClassVar[str] = "invalid_provider"


class UnknownProviderError(SourceError):
    code: ClassVar[str] = "unknown_provider"

    def __init__(self, provider_id: str) -> None:
        super().__init__(f"No provider with id {provider_id!r} is registered.")
        self.provider_id = provider_id


class ProviderDisabledError(SourceError):
    code: ClassVar[str] = "provider_disabled"

    def __init__(self, provider_id: str) -> None:
        super().__init__(f"Provider {provider_id!r} is disabled.")
        self.provider_id = provider_id


class CapabilityNotSupportedError(SourceError):
    code: ClassVar[str] = "capability_not_supported"

    def __init__(self, provider_id: str, capability: str) -> None:
        super().__init__(f"Provider {provider_id!r} does not support {capability!r}.")
        self.provider_id = provider_id
        self.capability = capability


class PrivateCopyNotOfferedError(SourceError):
    """The provider has no private copies to confirm (``DownloadRules.private_copy``)."""

    code: ClassVar[str] = "private_copy_not_offered"

    def __init__(self, provider_id: str) -> None:
        super().__init__(f"Provider {provider_id!r} offers no private copies.")
        self.provider_id = provider_id


class NoProviderForUrlError(SourceError):
    code: ClassVar[str] = "no_provider_for_url"

    def __init__(self) -> None:
        super().__init__("No enabled provider supports this URL.")


class InvalidCursorError(SourceError):
    code: ClassVar[str] = "invalid_cursor"

    def __init__(self) -> None:
        super().__init__("The listing cursor is not valid.")


class ItemNotFoundError(SourceError):
    code: ClassVar[str] = "item_not_found"

    def __init__(self) -> None:
        super().__init__("The item is not known to this provider (any more).")


class ProviderNotReadyError(SourceError):
    """The provider cannot answer yet, for example before its first data import."""

    code: ClassVar[str] = "provider_not_ready"

    def __init__(self, reason: str) -> None:
        super().__init__(f"The provider is not ready: {reason}.")
        self.reason = reason


ITEM_UNAVAILABLE_REASONS: Final = frozenset(
    {
        "private",
        "members_only",
        "age_restricted",
        "sign_in_required",
        "geo_blocked",
        "removed",
        "not_yet_available",
        "unsupported",
    }
)
"""The ``item_unavailable`` reasons a failed lookup task shows (API contract)."""


class ItemUnavailableError(SourceError):
    """The operator does not offer the item (any more), or not to this server.

    ``reason`` is a stable code such as ``private``, ``removed``,
    ``geo_blocked``, ``age_restricted``, ``members_only`` or
    ``sign_in_required`` (:data:`ITEM_UNAVAILABLE_REASONS`).
    """

    code: ClassVar[str] = "item_unavailable"

    def __init__(self, reason: str) -> None:
        super().__init__(f"The item is not available: {reason}.")
        self.reason = reason


class DownloadNotPermittedError(SourceError):
    code: ClassVar[str] = "download_not_permitted"

    def __init__(self, reason: str) -> None:
        super().__init__(f"Downloading this item is not permitted: {reason}.")
        self.reason = reason


class DownloadStateError(SourceError):
    """A download manager action does not fit the download's current state."""

    code: ClassVar[str] = "invalid_download_state"

    def __init__(self, state: str, action: str) -> None:
        super().__init__(f"A download in state {state!r} cannot {action}.")
        self.state = state
        self.action = action


class DownloadAbortedError(SourceError):
    """The download manager stopped an attempt.

    ``reason`` is ``time_limit`` (the attempt ran longer than allowed) or
    ``too_slow`` (its average rate stayed below the minimum).
    """

    code: ClassVar[str] = "download_aborted"

    def __init__(self, reason: str) -> None:
        super().__init__(f"The download was stopped: {reason}.")
        self.reason = reason


class DownloadNotFoundError(SourceError):
    code: ClassVar[str] = "download_not_found"

    def __init__(self) -> None:
        super().__init__("No such download.")


class DownloadExistsError(SourceError):
    """The item is already being downloaded into the same destination."""

    code: ClassVar[str] = "download_exists"

    def __init__(self) -> None:
        super().__init__("This item is already being downloaded into this destination.")


class DestinationError(SourceError):
    """A download destination is not usable.

    ``reason``: ``not_configured`` (not the downloads folder nor an import
    root), ``unavailable`` (missing or not a folder), ``no_library`` (an
    import root that no library contains), ``unsafe_path`` (a link or
    another file where FRAMEHALL expected its own folder) or
    ``cross_device`` (a folder on another file system).
    """

    code: ClassVar[str] = "invalid_destination"

    def __init__(self, reason: str) -> None:
        super().__init__(f"The download destination cannot be used: {reason}.")
        self.reason = reason


class SecretStorageUnavailableError(SourceError):
    """Provider secrets cannot be stored until they are encrypted at rest."""

    code: ClassVar[str] = "secret_storage_unavailable"

    def __init__(self, provider_id: str) -> None:
        super().__init__(
            f"Settings of provider {provider_id!r} contain secrets, which cannot be stored yet."
        )
        self.provider_id = provider_id


class FilenameTemplateError(SourceError):
    """A file name template is invalid. ``position`` is a character offset."""

    code: ClassVar[str] = "invalid_filename_template"

    def __init__(self, reason: str, position: int) -> None:
        super().__init__(f"The file name template is invalid at character {position}: {reason}.")
        self.reason = reason
        self.position = position


@dataclass(frozen=True, slots=True)
class ConfigFieldError:
    """One invalid configuration field, without the submitted value."""

    location: tuple[str | int, ...]
    message: str
    type: str


class ProviderConfigError(SourceError):
    """Provider configuration failed validation."""

    code: ClassVar[str] = "invalid_provider_config"

    def __init__(self, provider_id: str, errors: Sequence[ConfigFieldError]) -> None:
        super().__init__(f"Invalid configuration for provider {provider_id!r}.")
        self.provider_id = provider_id
        self.errors = tuple(errors)

    @classmethod
    def from_validation_error(cls, provider_id: str, error: ValidationError) -> ProviderConfigError:
        fields = [
            ConfigFieldError(location=tuple(item["loc"]), message=item["msg"], type=item["type"])
            for item in error.errors(include_input=False, include_url=False, include_context=False)
        ]
        return cls(provider_id, fields)


class SubscriptionNotFoundError(SourceError):
    """No such subscription, or one the caller may not see (SUB-7)."""

    code: ClassVar[str] = "subscription_not_found"

    def __init__(self) -> None:
        super().__init__("No such subscription.")


class SubscriptionItemNotFoundError(SourceError):
    code: ClassVar[str] = "subscription_item_not_found"

    def __init__(self) -> None:
        super().__init__("The subscription has no such item.")


class TooManySubscriptionsError(SourceError):
    code: ClassVar[str] = "too_many_subscriptions"

    def __init__(self, limit: int) -> None:
        super().__init__(f"There are already {limit} subscriptions.")
        self.limit = limit


class CheckTooSoonError(SourceError):
    """A check was asked for too soon after the last one asked for."""

    code: ClassVar[str] = "check_too_soon"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("A check of this subscription was asked for a short while ago.")
        self.retry_after_seconds = retry_after_seconds


class SubscriptionUrlError(SourceError):
    """The URL of a subscription belongs to another provider than the one named."""

    code: ClassVar[str] = "url_of_another_provider"

    def __init__(self, provider_id: str) -> None:
        super().__init__(f"The URL is not one of provider {provider_id!r}.")
        self.provider_id = provider_id


class SubscriptionUrlKindError(SourceError):
    """The URL of a subscription is not a playlist or channel, as its kind says."""

    code: ClassVar[str] = "wrong_kind_of_url"

    def __init__(self, kind: str) -> None:
        super().__init__(f"The URL does not point to a {kind}.")
        self.kind = kind
