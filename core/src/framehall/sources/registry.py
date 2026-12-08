"""Provider registry: register, enable, disable, configure and test providers.

Provider classes are registered in code (and later by plugins). Their state
(enabled, configuration) lives in a :class:`ProviderStateStore`; this module
ships an in-memory store, and the PostgreSQL store follows once the database
foundation (WP-B1) has landed. Only enabled providers serve requests, and a
provider is enabled only with a valid configuration.
"""

from __future__ import annotations

import asyncio
import time
import typing
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

import httpx
import structlog
from pydantic import BaseModel, SecretBytes, SecretStr, ValidationError
from pydantic_core import to_jsonable_python

from framehall.sources.capabilities import (
    Capability,
    DownloadDecision,
    RightsBasis,
    decide_download,
)
from framehall.sources.egress import Connector, GatewayAddress
from framehall.sources.errors import (
    ConfigFieldError,
    NoProviderForUrlError,
    PrivateCopyNotOfferedError,
    ProviderConfigError,
    ProviderDisabledError,
    ProviderRegistrationError,
    UnknownProviderError,
    UrlRejectedError,
    UrlRejection,
)
from framehall.sources.models import RemoteItem
from framehall.sources.netinfo import detect_network_rules
from framehall.sources.provider import (
    Provider,
    ProviderConfig,
    ProviderContext,
    ProviderInfo,
    SelfTestCheck,
    ToolPaths,
    validate_provider_class,
)
from framehall.sources.urls import (
    IPAddress,
    NetworkRules,
    Resolver,
    ValidatedUrl,
    check_destination,
    system_resolver,
    validate_url,
)

log = structlog.get_logger(__name__)

SELF_TEST_TIMEOUT_SECONDS: Final = 15.0
SECRET_MASK: Final = "**********"  # noqa: S105 - the mask, not a credential
"""How status output shows secrets; refused as a submitted secret value."""
CONFIRMATION_FIELDS: Final = ("private_copy_confirmed_by", "private_copy_confirmed_at")
"""Settings of providers with private copies (``DownloadRules.private_copy``)
that record the administrator's confirmation of private use. Administrators
set them through :meth:`ProviderRegistry.confirm_private_copy` only."""

# Rejections that only mean "this provider does not handle the URL". Any
# other rejection is a problem with the URL itself and is reported as such.
_NOT_MINE: Final = frozenset(
    {
        UrlRejection.SCHEME_NOT_ALLOWED,
        UrlRejection.HOST_NOT_ALLOWED,
        UrlRejection.PORT_NOT_ALLOWED,
    }
)


def _only_port_differs(provider: Provider, raw_url: str) -> bool:
    """True when ``provider`` would handle ``raw_url`` on one of its allowed ports.

    A port rejection then tells the user what is wrong with the URL, instead of
    the vaguer "no provider supports this URL".
    """
    try:
        url = validate_url(raw_url, replace(provider.url_policy, ports=None))
    except UrlRejectedError as rejection:
        # Refused again for the port: the network rules allow only some ports
        # for local destinations, and scheme and host have already passed.
        return rejection.reason is UrlRejection.PORT_NOT_ALLOWED
    return provider.handles(url)


@dataclass(frozen=True, slots=True)
class ProviderState:
    """Persisted state of one provider. ``config`` holds plain values,
    including secrets, so stores must protect it at rest. ``has_secrets``
    says whether it holds any: a store that cannot protect them refuses."""

    provider_id: str
    enabled: bool
    config: Mapping[str, Any] | None
    updated_at: datetime
    has_secrets: bool = False


class ProviderStateStore(Protocol):
    async def load_all(self) -> Mapping[str, ProviderState]: ...

    async def save(self, state: ProviderState) -> None: ...


class InMemoryProviderStateStore:
    """State store for tests and for running without persistence."""

    def __init__(self) -> None:
        self.states: dict[str, ProviderState] = {}

    async def load_all(self) -> Mapping[str, ProviderState]:
        return dict(self.states)

    async def save(self, state: ProviderState) -> None:
        self.states[state.provider_id] = state


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    """What administrators see about a provider. Secrets are masked."""

    id: str
    name: str
    description: str
    capabilities: tuple[Capability, ...]
    enabled: bool
    configured: bool
    config: Mapping[str, Any] | None
    terms_url: str | None
    limitations: tuple[str, ...]
    attribution: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderTestResult:
    provider_id: str
    passed: bool
    checks: tuple[SelfTestCheck, ...]
    duration_ms: int


@dataclass(frozen=True, slots=True)
class AcceptedUrl:
    """A URL a provider accepted, with the addresses to connect to.

    Through the egress gateway ``addresses`` is empty: the gateway resolves
    and checks the name when it connects.
    """

    provider: Provider
    url: ValidatedUrl
    addresses: tuple[IPAddress, ...]


@dataclass(slots=True)
class _Entry:
    cls: type[Provider]
    info: ProviderInfo
    enabled: bool
    config: ProviderConfig | None
    instance: Provider | None = None


def _secret_fields(model: type[ProviderConfig]) -> list[str]:
    return [
        name
        for name, model_field in model.model_fields.items()
        if any(
            kind in (SecretStr, SecretBytes)
            for kind in (model_field.annotation, *typing.get_args(model_field.annotation))
        )
    ]


def _plain_values(value: Any) -> Any:
    """Configuration as storable data, with secrets unwrapped."""
    if isinstance(value, BaseModel):
        return {name: _plain_values(getattr(value, name)) for name in type(value).model_fields}
    if isinstance(value, SecretStr | SecretBytes):
        return _plain_values(value.get_secret_value())
    if isinstance(value, Mapping):
        return {str(key): _plain_values(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_plain_values(item) for item in value]
    return to_jsonable_python(value)


class ProviderRegistry:
    def __init__(
        self,
        store: ProviderStateStore | None = None,
        *,
        resolver: Resolver = system_resolver,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        self_test_timeout: float = SELF_TEST_TIMEOUT_SECONDS,
        network_rules: NetworkRules | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
        state_directory: Path | None = None,
        protected_paths: Iterable[Path] = (),
        egress_connector: Connector | None = None,
        tools: ToolPaths | None = None,
        egress_gateway: GatewayAddress | None = None,
    ) -> None:
        """``network_rules`` defaults to the detected own addresses and attached
        networks with an empty administrator allowlist. ``state_directory``
        holds provider caches (for example ``<data_dir>/sources``);
        ``protected_paths`` are the configuration, data and database
        directories, which no local source root may expose. ``tools`` are the
        programs providers may start, from server configuration.
        ``egress_gateway`` routes every provider connection through the egress
        gateway (the ``downloader`` container)."""
        if network_rules is None:
            network_rules = detect_network_rules()
        self._store: ProviderStateStore = store or InMemoryProviderStateStore()
        self._resolver = resolver
        self._clock = clock
        self._context = ProviderContext(
            resolver=resolver,
            network_rules=network_rules,
            http_transport=http_transport,
            clock=clock,
            state_directory=state_directory,
            protected_paths=frozenset(protected_paths),
            egress_connector=egress_connector,
            tools=tools or ToolPaths(),
            egress_gateway=egress_gateway,
        )
        self._self_test_timeout = self_test_timeout
        self._entries: dict[str, _Entry] = {}
        self._lock = asyncio.Lock()

    # Registration and state

    def register(self, cls: type[Provider]) -> None:
        """Register a provider class. Raises if it is inconsistent or a duplicate."""
        info = validate_provider_class(cls)
        if info.id in self._entries:
            msg = f"provider {info.id!r} is already registered"
            raise ProviderRegistrationError(msg)
        self._entries[info.id] = _Entry(
            cls=cls, info=info, enabled=info.enabled_by_default, config=None
        )

    async def load(self) -> None:
        """Apply persisted state. Invalid stored configuration disables the provider."""
        async with self._lock:
            states = await self._store.load_all()
            for provider_id, state in states.items():
                entry = self._entries.get(provider_id)
                if entry is None:
                    log.warning("source_provider_state_without_provider", provider=provider_id)
                    continue
                config: ProviderConfig | None = None
                if state.config is not None:
                    try:
                        config = entry.info.config_model.model_validate(state.config)
                    except ValidationError as error:
                        log.error(
                            "source_provider_stored_config_invalid",
                            provider=provider_id,
                            fields=[list(item["loc"]) for item in error.errors()],
                        )
                        entry.enabled = False
                        entry.config = None
                        entry.instance = None
                        continue
                entry.config = config
                entry.enabled = state.enabled
                entry.instance = None

    def _entry(self, provider_id: str) -> _Entry:
        entry = self._entries.get(provider_id)
        if entry is None:
            raise UnknownProviderError(provider_id)
        return entry

    def _effective_config(self, entry: _Entry) -> ProviderConfig:
        if entry.config is not None:
            return entry.config
        try:
            return entry.info.config_model()
        except ValidationError as error:
            raise ProviderConfigError.from_validation_error(entry.info.id, error) from None

    async def _persist(
        self, entry: _Entry, *, enabled: bool, config: ProviderConfig | None
    ) -> None:
        """Save the state the provider is about to get. Callers change the
        entry only after this succeeds, so a refused save changes nothing."""
        await self._store.save(
            ProviderState(
                provider_id=entry.info.id,
                enabled=enabled,
                config=None if config is None else _plain_values(config),
                updated_at=self._clock(),
                has_secrets=config is not None
                and any(
                    getattr(config, name) is not None
                    for name in _secret_fields(entry.info.config_model)
                ),
            )
        )

    async def enable(self, provider_id: str) -> ProviderStatus:
        async with self._lock:
            entry = self._entry(provider_id)
            instance = entry.cls(self._effective_config(entry), self._context)
            await self._persist(entry, enabled=True, config=entry.config)
            entry.enabled = True
            entry.instance = instance
        log.info("source_provider_enabled", provider=provider_id)
        return self.status(provider_id)

    async def disable(self, provider_id: str) -> ProviderStatus:
        async with self._lock:
            entry = self._entry(provider_id)
            await self._persist(entry, enabled=False, config=entry.config)
            entry.enabled = False
            entry.instance = None
        log.info("source_provider_disabled", provider=provider_id)
        return self.status(provider_id)

    async def configure(
        self, provider_id: str, values: Mapping[str, Any], *, keep_confirmation: bool = False
    ) -> ProviderStatus:
        """Replace the provider's configuration after validating it.

        Secret fields that are left out keep their stored value, so a client
        can change other settings without sending credentials again. The
        mask shown in status output is refused as a secret value.

        With ``keep_confirmation`` (the API), ``values`` must not name the
        private-copy confirmation (:data:`CONFIRMATION_FIELDS`): the stored
        confirmation is kept while ``server_country`` stays the same, and
        dropped when it changes, because it was given for that country.
        """
        async with self._lock:
            entry = self._entry(provider_id)
            submitted = dict(values)
            if keep_confirmation:
                self._keep_confirmation(entry, submitted)
            masked = [
                ConfigFieldError(
                    location=(name,),
                    message="Send the secret itself, not the masked value.",
                    type="masked_secret",
                )
                for name in _secret_fields(entry.info.config_model)
                if submitted.get(name) == SECRET_MASK
            ]
            if masked:
                raise ProviderConfigError(provider_id, masked)
            if entry.config is not None:
                for name in _secret_fields(entry.info.config_model):
                    if name not in submitted:
                        submitted[name] = getattr(entry.config, name)
            try:
                config = entry.info.config_model.model_validate(submitted)
            except ValidationError as error:
                raise ProviderConfigError.from_validation_error(provider_id, error) from None
            instance = entry.cls(config, self._context) if entry.enabled else None
            await self._persist(entry, enabled=entry.enabled, config=config)
            entry.config = config
            entry.instance = instance
        log.info("source_provider_configured", provider=provider_id)
        return self.status(provider_id)

    def _keep_confirmation(self, entry: _Entry, submitted: dict[str, Any]) -> None:
        named = [name for name in CONFIRMATION_FIELDS if name in submitted]
        if named:
            raise ProviderConfigError(
                entry.info.id,
                [
                    ConfigFieldError(
                        location=(name,),
                        message="Confirm private copies on their own, not with the settings.",
                        type="confirmation_field",
                    )
                    for name in named
                ],
            )
        stored = entry.config
        if stored is None or not entry.info.download_rules.private_copy:
            return
        country = submitted.get("server_country")
        if isinstance(country, str):
            country = country.upper()
        if country == getattr(stored, "server_country", None):
            for name in CONFIRMATION_FIELDS:
                submitted[name] = getattr(stored, name, None)

    async def confirm_private_copy(
        self, provider_id: str, *, by: str | None, at: datetime | None
    ) -> ProviderStatus:
        """Record (or, with ``None``, withdraw) the administrator's confirmation
        that copies are for private use, for a provider with private copies.

        The other settings stay as they are; confirming needs
        ``server_country`` (the provider's configuration model checks).
        """
        async with self._lock:
            entry = self._entry(provider_id)
            if not entry.info.download_rules.private_copy:
                raise PrivateCopyNotOfferedError(provider_id)
            current = _plain_values(self._effective_config(entry))
            current.update(dict(zip(CONFIRMATION_FIELDS, (by, at), strict=True)))
            try:
                config = entry.info.config_model.model_validate(current)
            except ValidationError as error:
                raise ProviderConfigError.from_validation_error(provider_id, error) from None
            instance = entry.cls(config, self._context) if entry.enabled else None
            await self._persist(entry, enabled=entry.enabled, config=config)
            entry.config = config
            entry.instance = instance
        log.info(
            "source_provider_private_copy_changed", provider=provider_id, confirmed=by is not None
        )
        return self.status(provider_id)

    # Queries

    def status(self, provider_id: str) -> ProviderStatus:
        entry = self._entry(provider_id)
        try:
            config: ProviderConfig | None = self._effective_config(entry)
        except ProviderConfigError:
            config = None
        info = entry.info
        return ProviderStatus(
            id=info.id,
            name=info.name,
            description=info.description,
            capabilities=tuple(sorted(info.capabilities)),
            enabled=entry.enabled,
            configured=config is not None,
            config=None if config is None else config.model_dump(mode="json"),
            terms_url=info.terms_url,
            limitations=info.limitations,
            attribution=info.attribution,
        )

    def info(self, provider_id: str) -> ProviderInfo:
        """The provider's description: capabilities, settings model, download rules."""
        return self._entry(provider_id).info

    def statuses(self) -> list[ProviderStatus]:
        return [self.status(provider_id) for provider_id in self._entries]

    def get(self, provider_id: str) -> Provider:
        """The configured instance of an enabled provider."""
        entry = self._entry(provider_id)
        if not entry.enabled:
            raise ProviderDisabledError(provider_id)
        if entry.instance is None:
            entry.instance = entry.cls(self._effective_config(entry), self._context)
        return entry.instance

    def _enabled(self) -> list[Provider]:
        providers: list[Provider] = []
        for provider_id, entry in self._entries.items():
            if not entry.enabled:
                continue
            try:
                providers.append(self.get(provider_id))
            except ProviderConfigError:
                log.warning("source_provider_enabled_without_valid_config", provider=provider_id)
        return providers

    def find_for_url(self, raw_url: str) -> tuple[Provider, ValidatedUrl]:
        """The first enabled provider (in registration order) that accepts ``raw_url``.

        Raises :class:`UrlRejectedError` when the URL itself is unsafe or invalid,
        :class:`ProviderDisabledError` when only a disabled provider would
        handle it (so the user learns which one to turn on), and
        :class:`NoProviderForUrlError` when nobody handles it.
        """
        problem: UrlRejectedError | None = None
        for provider in self._enabled():
            try:
                url = validate_url(raw_url, provider.url_policy)
            except UrlRejectedError as rejection:
                if problem is None and (
                    rejection.reason not in _NOT_MINE or _only_port_differs(provider, raw_url)
                ):
                    problem = rejection
                continue
            if provider.handles(url):
                return provider, url
        if problem is not None:
            raise problem
        owner = self._disabled_owner(raw_url)
        if owner is not None:
            raise ProviderDisabledError(owner)
        raise NoProviderForUrlError

    def _disabled_owner(self, raw_url: str) -> str | None:
        """The first disabled provider that would handle ``raw_url``.

        Only the same syntax checks as for enabled providers, with a
        throwaway instance: nothing is resolved or fetched, and the provider
        stays disabled. A provider whose settings are not valid yet is left
        out.
        """
        for provider_id, entry in self._entries.items():
            if entry.enabled:
                continue
            try:
                provider = entry.cls(self._effective_config(entry), self._context)
                url = validate_url(raw_url, provider.url_policy)
            except (ProviderConfigError, UrlRejectedError):
                continue
            if provider.handles(url):
                return provider_id
        return None

    async def accept_url(self, raw_url: str) -> AcceptedUrl:
        """:meth:`find_for_url` plus the DNS check of the destination.

        Through the egress gateway the name is not resolved here (the
        ``downloader`` container cannot): the gateway checks it.
        """
        provider, url = self.find_for_url(raw_url)
        if self._context.egress_gateway is not None:
            return AcceptedUrl(provider=provider, url=url, addresses=())
        addresses = await check_destination(url, provider.url_policy, resolver=self._resolver)
        return AcceptedUrl(provider=provider, url=url, addresses=addresses)

    def decide_download(
        self,
        provider_id: str,
        item: RemoteItem,
        *,
        rights_basis: RightsBasis | None,
        now: datetime | None = None,
    ) -> DownloadDecision:
        """Whether ``item`` may be downloaded; see :func:`decide_download`.

        The administrator's confirmation of private use is read from the
        provider's current settings; a disabled provider has none.
        """
        entry = self._entry(provider_id)
        if item.provider_id != provider_id:
            msg = "item belongs to another provider"
            raise ValueError(msg)
        confirmed = False
        if entry.info.download_rules.private_copy and entry.enabled:
            try:
                confirmed = self.get(provider_id).private_copy_confirmed
            except ProviderConfigError:
                confirmed = False
        return decide_download(
            capabilities=entry.info.capabilities,
            rules=entry.info.download_rules,
            item=item,
            rights_basis=rights_basis,
            now=now or self._clock(),
            private_copy_confirmed=confirmed,
        )

    # Testing

    async def test(self, provider_id: str) -> ProviderTestResult:
        """Run the provider's self-test with its current or default configuration.

        Works for disabled providers too, so administrators can test before
        enabling. Failures are reported in the result, not raised.
        """
        entry = self._entry(provider_id)
        started = time.monotonic()
        checks: list[SelfTestCheck] = []
        try:
            config = self._effective_config(entry)
        except ProviderConfigError as error:
            fields = ", ".join(".".join(map(str, item.location)) for item in error.errors)
            checks.append(SelfTestCheck("configuration", passed=False, detail=f"invalid: {fields}"))
        else:
            checks.extend(await self._run_self_test(entry.cls(config, self._context)))
        duration_ms = int((time.monotonic() - started) * 1000)
        passed = bool(checks) and all(check.passed for check in checks)
        log.info("source_provider_tested", provider=provider_id, passed=passed)
        return ProviderTestResult(
            provider_id=provider_id, passed=passed, checks=tuple(checks), duration_ms=duration_ms
        )

    async def _run_self_test(self, provider: Provider) -> Sequence[SelfTestCheck]:
        provider_id = provider.info.id
        try:
            async with asyncio.timeout(self._self_test_timeout):
                return list(await provider.self_test())
        except TimeoutError:
            log.warning("source_provider_self_test_timeout", provider=provider_id)
            return [SelfTestCheck("self_test", passed=False, detail="timed out")]
        except Exception as error:
            # Exception text can contain URLs with keys in the query string:
            # log the type only.
            log.warning(
                "source_provider_self_test_failed",
                provider=provider_id,
                error=type(error).__name__,
            )
            return [
                SelfTestCheck("self_test", passed=False, detail=f"error: {type(error).__name__}")
            ]
