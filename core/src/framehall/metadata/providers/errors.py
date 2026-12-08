"""Errors of metadata providers.

Every error has a stable ``code`` for jobs and the API. Messages never
contain URLs, API keys or response bodies.
"""

from __future__ import annotations

from typing import ClassVar


class MetadataProviderError(Exception):
    """Base class of provider errors."""

    code: ClassVar[str] = "metadata_provider_error"

    def __init__(self, provider: str, message: str) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.message = message


class ProviderNotConfiguredError(MetadataProviderError):
    """The provider needs settings (an API key) that are missing or malformed."""

    code: ClassVar[str] = "metadata_provider_not_configured"


class ProviderAuthError(MetadataProviderError):
    """The provider refused the API key."""

    code: ClassVar[str] = "metadata_provider_auth_failed"


class ProviderNotFoundError(MetadataProviderError):
    """The requested entry does not exist at the provider."""

    code: ClassVar[str] = "metadata_not_found"


class ProviderRateLimitedError(MetadataProviderError):
    """The provider kept answering 429 after the allowed retries."""

    code: ClassVar[str] = "metadata_provider_rate_limited"

    def __init__(self, provider: str, message: str, *, retry_after: float | None) -> None:
        super().__init__(provider, message)
        self.retry_after = retry_after


class ProviderUnavailableError(MetadataProviderError):
    """Connection failures, time-outs and server errors after retries."""

    code: ClassVar[str] = "metadata_provider_unavailable"


class ProviderResponseError(MetadataProviderError):
    """The response was too large, not JSON, too deeply nested or of the wrong shape."""

    code: ClassVar[str] = "metadata_provider_bad_response"
