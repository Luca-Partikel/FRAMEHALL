"""Provider registration, state, configuration, self-tests and URL routing."""

from __future__ import annotations

import ipaddress
from datetime import UTC, datetime

import pytest

from framehall.sources import (
    Capability,
    CapabilityNotSupportedError,
    DownloadReason,
    DownloadRules,
    InMemoryProviderStateStore,
    ItemKind,
    NetworkRules,
    NoProviderForUrlError,
    Provider,
    ProviderConfigError,
    ProviderDisabledError,
    ProviderInfo,
    ProviderRegistrationError,
    ProviderRegistry,
    ProviderState,
    RemoteItem,
    RightsBasis,
    UnknownProviderError,
    UrlPolicy,
    UrlRejectedError,
    UrlRejection,
    ValidatedUrl,
    validate_url,
)
from framehall.sources.registry import SELF_TEST_TIMEOUT_SECONDS
from tests.sources.conftest import FakeResolver
from tests.sources.fakes import (
    AnyPublicUrlProvider,
    BrokenSelfTestProvider,
    LanProvider,
    LinkOnlyProvider,
    SlowSelfTestProvider,
    VideoSiteProvider,
)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
KEY = {"api_key": "k-123"}


@pytest.fixture
def store() -> InMemoryProviderStateStore:
    return InMemoryProviderStateStore()


@pytest.fixture
def registry(store: InMemoryProviderStateStore, resolver: FakeResolver) -> ProviderRegistry:
    registry = ProviderRegistry(
        store, resolver=resolver, clock=lambda: NOW, network_rules=NetworkRules()
    )
    for cls in (VideoSiteProvider, LinkOnlyProvider, AnyPublicUrlProvider):
        registry.register(cls)
    return registry


# Registration


def test_duplicate_registration_is_refused(registry: ProviderRegistry) -> None:
    with pytest.raises(ProviderRegistrationError, match="already registered"):
        registry.register(VideoSiteProvider)


def _provider(
    *,
    provider_id: str = "test",
    capabilities: frozenset[Capability] = frozenset({Capability.RESOLVE_ITEM}),
    rules: DownloadRules | None = None,
    implements_resolve: bool = True,
    implements_playlist: bool = False,
) -> type[Provider]:
    info = ProviderInfo(
        id=provider_id,
        name="Test",
        description="",
        capabilities=capabilities,
        url_policy=UrlPolicy(),
        download_rules=rules or DownloadRules(),
    )
    namespace: dict[str, object] = {"info": info, "handles": lambda self, url: True}
    if implements_resolve:

        async def resolve_item(self: Provider, url: ValidatedUrl) -> RemoteItem:
            raise NotImplementedError

        namespace["resolve_item"] = resolve_item
    if implements_playlist:

        async def list_playlist(
            self: Provider, url: ValidatedUrl, *, cursor: str | None = None
        ) -> None:
            raise NotImplementedError

        namespace["list_playlist"] = list_playlist
    return type("TestProvider", (Provider,), namespace)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"provider_id": "Bad Id"}, "must match"),
        ({"provider_id": "x"}, "must match"),
        ({"capabilities": frozenset()}, "at least one capability"),
        ({"implements_resolve": False}, "does not implement resolve_item"),
        ({"implements_playlist": True}, "does not declare list_playlist"),
        (
            {"capabilities": frozenset({Capability.RESOLVE_ITEM, Capability.MONITOR})},
            "monitor requires list_channel or list_directory or list_playlist",
        ),
        (
            {"capabilities": frozenset({Capability.RESOLVE_ITEM, Capability.DOWNLOAD})},
            "download rules permit nothing",
        ),
        ({"rules": DownloadRules(own_storage=True)}, "does not declare download"),
    ],
)
def test_inconsistent_providers_are_refused(kwargs: dict[str, object], message: str) -> None:
    registry = ProviderRegistry(network_rules=NetworkRules())
    with pytest.raises(ProviderRegistrationError, match=message):
        registry.register(_provider(**kwargs))  # type: ignore[arg-type]


def test_provider_without_declaration_is_refused() -> None:
    class NoInfo(Provider):
        def handles(self, url: ValidatedUrl) -> bool:
            return True

    with pytest.raises(ProviderRegistrationError, match="no ProviderInfo"):
        ProviderRegistry(network_rules=NetworkRules()).register(NoInfo)


# State, configuration and persistence


def test_status_lists_capabilities_and_masks_nothing_before_configuration(
    registry: ProviderRegistry,
) -> None:
    status = registry.status("video-site")
    assert not status.enabled
    assert not status.configured  # api_key is required
    assert status.config is None
    assert Capability.DOWNLOAD in status.capabilities
    assert status.terms_url == "https://videos.example.com/terms"
    assert status.limitations == ("No members-only videos.",)
    assert [item.id for item in registry.statuses()] == ["video-site", "link-only", "any-url"]


async def test_enable_requires_valid_configuration(registry: ProviderRegistry) -> None:
    with pytest.raises(ProviderConfigError) as caught:
        await registry.enable("video-site")
    assert [error.location for error in caught.value.errors] == [("api_key",)]
    assert not registry.status("video-site").enabled
    with pytest.raises(ProviderDisabledError):
        registry.get("video-site")


async def test_configure_validates_without_echoing_values(registry: ProviderRegistry) -> None:
    with pytest.raises(ProviderConfigError) as caught:
        await registry.configure("video-site", {"api_key": "k", "page_size": 0, "typo": "secret"})
    errors = {error.location: error.type for error in caught.value.errors}
    assert errors == {("page_size",): "greater_than_equal", ("typo",): "extra_forbidden"}
    assert "secret" not in repr(caught.value.errors)


async def test_configure_enable_disable_and_persist(
    registry: ProviderRegistry, store: InMemoryProviderStateStore
) -> None:
    status = await registry.configure("video-site", {**KEY, "page_size": 20})
    assert status.configured
    assert status.config == {"api_key": "**********", "page_size": 20}
    assert store.states["video-site"].config == {"api_key": "k-123", "page_size": 20}
    assert not store.states["video-site"].enabled

    status = await registry.enable("video-site")
    assert status.enabled
    provider = registry.get("video-site")
    assert isinstance(provider, VideoSiteProvider)
    assert store.states["video-site"] == ProviderState(
        provider_id="video-site",
        enabled=True,
        config={"api_key": "k-123", "page_size": 20},
        updated_at=NOW,
        has_secrets=True,
    )

    await registry.configure("video-site", {"api_key": "k-456"})
    assert registry.get("video-site") is not provider  # new configuration, new instance

    await registry.disable("video-site")
    assert not store.states["video-site"].enabled
    with pytest.raises(ProviderDisabledError):
        registry.get("video-site")


async def test_enabled_by_default_needs_no_configuration(registry: ProviderRegistry) -> None:
    assert registry.status("link-only").enabled
    assert isinstance(registry.get("link-only"), LinkOnlyProvider)


async def test_state_survives_a_restart(
    store: InMemoryProviderStateStore, resolver: FakeResolver
) -> None:
    first = ProviderRegistry(store, resolver=resolver, network_rules=NetworkRules())
    first.register(VideoSiteProvider)
    first.register(LinkOnlyProvider)
    await first.configure("video-site", KEY)
    await first.enable("video-site")
    await first.disable("link-only")

    second = ProviderRegistry(store, resolver=resolver, network_rules=NetworkRules())
    second.register(VideoSiteProvider)
    second.register(LinkOnlyProvider)
    await second.load()
    assert second.status("video-site").enabled
    assert second.status("video-site").config == {"api_key": "**********", "page_size": 50}
    assert not second.status("link-only").enabled


async def test_invalid_stored_configuration_disables_the_provider(
    store: InMemoryProviderStateStore,
) -> None:
    store.states["video-site"] = ProviderState("video-site", True, {"page_size": 5}, NOW)
    store.states["removed-plugin"] = ProviderState("removed-plugin", True, None, NOW)
    registry = ProviderRegistry(store, network_rules=NetworkRules())
    registry.register(VideoSiteProvider)
    await registry.load()
    assert not registry.status("video-site").enabled


def test_unknown_provider(registry: ProviderRegistry) -> None:
    with pytest.raises(UnknownProviderError):
        registry.status("nope")
    with pytest.raises(UnknownProviderError):
        registry.get("nope")


# Self-tests


async def test_self_test_reports_configuration_problems(registry: ProviderRegistry) -> None:
    result = await registry.test("video-site")
    assert not result.passed
    assert result.checks[0].name == "configuration"
    assert result.checks[0].detail == "invalid: api_key"


async def test_self_test_passes_and_fails(registry: ProviderRegistry) -> None:
    await registry.configure("video-site", KEY)
    assert (await registry.test("video-site")).passed  # works while disabled
    await registry.configure("video-site", {"api_key": "revoked"})
    result = await registry.test("video-site")
    assert not result.passed
    assert result.checks[0].detail == "key rejected"


async def test_self_test_errors_and_timeouts_are_results() -> None:
    registry = ProviderRegistry(self_test_timeout=0.05, network_rules=NetworkRules())
    registry.register(BrokenSelfTestProvider)
    registry.register(SlowSelfTestProvider)
    broken = await registry.test("broken")
    assert not broken.passed
    assert broken.checks[0].detail == "error: RuntimeError"
    assert "secret" not in broken.checks[0].detail
    slow = await registry.test("slow")
    assert not slow.passed
    assert slow.checks[0].detail == "timed out"
    assert SELF_TEST_TIMEOUT_SECONDS > 0.05


# URL routing


async def test_find_for_url_routes_to_the_matching_provider(registry: ProviderRegistry) -> None:
    await registry.configure("video-site", KEY)
    await registry.enable("video-site")
    provider, url = registry.find_for_url("https://videos.example.com/watch?v=v1")
    assert provider.info.id == "video-site"
    assert url.url == "https://videos.example.com/watch?v=v1"
    provider, _ = registry.find_for_url("https://media.example.org/programme/1")
    assert provider.info.id == "link-only"


async def test_disabled_providers_do_not_receive_urls(registry: ProviderRegistry) -> None:
    raw = "https://videos.example.com/watch?v=v1"
    # video-site has no valid settings yet, so the catch-all is named.
    with pytest.raises(ProviderDisabledError) as caught:
        registry.find_for_url(raw)
    assert caught.value.provider_id == "any-url"
    await registry.configure("video-site", KEY)
    for _ in range(2):
        with pytest.raises(ProviderDisabledError) as caught:
            registry.find_for_url(raw)
        assert caught.value.provider_id == "video-site"
    assert not registry.status("video-site").enabled
    with pytest.raises(ProviderDisabledError):
        registry.get("video-site")
    # A link that no provider takes, enabled or not.
    with pytest.raises(NoProviderForUrlError):
        registry.find_for_url("ftp://videos.example.com/watch?v=v1")
    await registry.enable("any-url")
    provider, _ = registry.find_for_url(raw)
    assert provider.info.id == "any-url"  # an enabled provider goes first


async def test_a_disabled_provider_is_named_only_for_links_its_rules_allow(
    store: InMemoryProviderStateStore, resolver: FakeResolver
) -> None:
    registry = ProviderRegistry(
        store, resolver=resolver, clock=lambda: NOW, network_rules=NetworkRules()
    )
    for cls in (VideoSiteProvider, LinkOnlyProvider):
        registry.register(cls)
    await registry.configure("video-site", KEY)
    with pytest.raises(ProviderDisabledError) as caught:
        registry.find_for_url("https://videos.example.com/watch?v=v1")
    assert caught.value.provider_id == "video-site"
    for raw in (
        "http://videos.example.com/watch?v=v1",  # scheme
        "https://videos.example.com:8443/watch?v=v1",  # port
        "https://videos.example.com/about",  # declined by the provider
    ):
        with pytest.raises(NoProviderForUrlError):
            registry.find_for_url(raw)


async def test_provider_can_decline_a_url_on_its_host(registry: ProviderRegistry) -> None:
    await registry.configure("video-site", KEY)
    await registry.enable("video-site")
    # Declined by video-site: only the disabled catch-all would take it.
    with pytest.raises(ProviderDisabledError) as caught:
        registry.find_for_url("https://videos.example.com/about")
    assert caught.value.provider_id == "any-url"


async def test_wrong_port_is_reported_only_to_the_provider_it_concerns(
    registry: ProviderRegistry,
) -> None:
    await registry.configure("video-site", KEY)
    await registry.enable("video-site")
    with pytest.raises(UrlRejectedError) as rejected:
        registry.find_for_url("https://videos.example.com:8443/watch?v=v1")
    assert rejected.value.reason is UrlRejection.PORT_NOT_ALLOWED
    for raw in ("https://other.example.net:8443/watch", "https://videos.example.com:8443/about"):
        with pytest.raises(ProviderDisabledError) as caught:
            registry.find_for_url(raw)
        assert caught.value.provider_id == "any-url"


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("http://127.0.0.1:6379/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://169.254.169.254/latest/meta-data/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://redis:6379/", UrlRejection.INTERNAL_HOST),
        ("http://2130706433/", UrlRejection.AMBIGUOUS_HOST),
        ("https://user:pw@media.example.org/", UrlRejection.CREDENTIALS),
        ("https://media.example.org/\r\n", UrlRejection.INVALID),
    ],
)
async def test_unsafe_urls_are_reported_as_unsafe(
    registry: ProviderRegistry, raw: str, reason: UrlRejection
) -> None:
    await registry.enable("any-url")
    with pytest.raises(UrlRejectedError) as caught:
        registry.find_for_url(raw)
    assert caught.value.reason is reason


async def test_file_urls_have_no_provider(registry: ProviderRegistry) -> None:
    await registry.enable("any-url")
    with pytest.raises(NoProviderForUrlError):
        registry.find_for_url("file:///etc/passwd")


async def test_accept_url_checks_dns(registry: ProviderRegistry, resolver: FakeResolver) -> None:
    await registry.enable("any-url")
    accepted = await registry.accept_url("https://videos.example.com/file.mp4")
    assert accepted.provider.info.id == "any-url"
    assert str(accepted.addresses[0]) == "93.184.215.14"
    for host in ("rebind.example.com", "metadata.example.com", "lan.example.com"):
        with pytest.raises(UrlRejectedError) as caught:
            await registry.accept_url(f"https://{host}/file.mp4")
        assert caught.value.reason is UrlRejection.ADDRESS_NOT_ALLOWED


async def test_local_provider_reaches_the_lan_but_not_the_host(resolver: FakeResolver) -> None:
    rules = NetworkRules(local_networks=frozenset({ipaddress.ip_network("192.168.1.0/24")}))
    registry = ProviderRegistry(resolver=resolver, network_rules=rules)
    registry.register(LanProvider)
    await registry.enable("lan")
    accepted = await registry.accept_url("http://lan.example.com/movie.mkv")
    assert [str(address) for address in accepted.addresses] == ["192.168.1.20"]
    with pytest.raises(UrlRejectedError):
        await registry.accept_url("http://127.0.0.1:5432/")


# Capabilities and download decisions through the registry


async def test_undeclared_capability_raises(registry: ProviderRegistry) -> None:
    provider = registry.get("link-only")
    url = validate_url("https://media.example.org/p", provider.info.url_policy)
    item = await provider.resolve_item(url)
    assert provider.external_link(item) == "https://media.example.org/p"
    with pytest.raises(CapabilityNotSupportedError) as caught:
        await provider.list_playlist(url)
    assert caught.value.capability == "list_playlist"
    with pytest.raises(CapabilityNotSupportedError):
        await provider.list_formats(item)
    with pytest.raises(CapabilityNotSupportedError):
        await provider.list_subtitles(item)


async def test_external_link_needs_the_capability(registry: ProviderRegistry) -> None:
    await registry.enable("any-url")
    provider = registry.get("any-url")
    item = await provider.resolve_item(validate_url("https://a.example.com/x", UrlPolicy()))
    with pytest.raises(CapabilityNotSupportedError):
        provider.external_link(item)


def _item(provider_id: str) -> RemoteItem:
    return RemoteItem(
        provider_id=provider_id,
        external_id="1",
        kind=ItemKind.VIDEO,
        title="t",
        url="https://videos.example.com/watch?v=1",
    )


@pytest.mark.parametrize(
    ("provider_id", "basis", "permitted", "reason"),
    [
        ("link-only", RightsBasis.RIGHTS_HOLDER, False, DownloadReason.NO_DOWNLOAD_CAPABILITY),
        ("video-site", None, False, DownloadReason.RIGHTS_BASIS_REQUIRED),
        ("video-site", RightsBasis.WRITTEN_PERMISSION, True, DownloadReason.RIGHTS_BASIS),
        ("any-url", RightsBasis.WRITTEN_PERMISSION, False, DownloadReason.RIGHTS_BASIS_REQUIRED),
    ],
)
def test_download_decisions_follow_provider_rules(
    registry: ProviderRegistry,
    provider_id: str,
    basis: RightsBasis | None,
    permitted: bool,
    reason: DownloadReason,
) -> None:
    decision = registry.decide_download(provider_id, _item(provider_id), rights_basis=basis)
    assert (decision.permitted, decision.reason) == (permitted, reason)


def test_download_decision_refuses_foreign_items(registry: ProviderRegistry) -> None:
    with pytest.raises(ValueError, match="another provider"):
        registry.decide_download("video-site", _item("any-url"), rights_basis=None)


async def test_playlist_listing(registry: ProviderRegistry) -> None:
    await registry.configure("video-site", KEY)
    await registry.enable("video-site")
    provider, url = registry.find_for_url("https://videos.example.com/playlist?list=pl1")
    page = await provider.list_playlist(url)
    assert [entry.external_id for entry in page.entries] == ["v1"]
    assert page.next_cursor is None


# Security review findings 4 to 6


def test_sensitive_config_fields_must_be_secret() -> None:
    from pydantic import BaseModel, SecretStr

    from framehall.sources import ProviderConfig

    class Leaky(ProviderConfig):
        api_key: str

    class Nested(BaseModel):
        password: str

    class LeakyNested(ProviderConfig):
        login: Nested

    class Fine(ProviderConfig):
        api_key: SecretStr | None = None
        cookies: SecretStr | None = None
        page_size: int = 10

    class LeakyCookies(ProviderConfig):
        cookies: str = ""

    def provider_with(model: type[ProviderConfig], provider_id: str) -> type[Provider]:
        cls = _provider(provider_id=provider_id)
        cls.info = ProviderInfo(
            id=provider_id,
            name="Test",
            description="",
            capabilities=frozenset({Capability.RESOLVE_ITEM}),
            url_policy=UrlPolicy(),
            config_model=model,
        )
        return cls

    registry = ProviderRegistry(network_rules=NetworkRules())
    leaky: list[tuple[type[ProviderConfig], str]] = [
        (Leaky, "api_key"),
        (LeakyNested, "login.password"),
        (LeakyCookies, "cookies"),
    ]
    for model, field in leaky:
        with pytest.raises(ProviderRegistrationError, match=f"config field {field} looks"):
            registry.register(provider_with(model, f"leaky-{model.__name__.lower()}"))
    registry.register(provider_with(Fine, "fine"))


@pytest.mark.parametrize(
    "name",
    ["access_key", "private_key", "signing_key", "ssh_keys", "passphrase", "netrc_path", "PIN"],
)
def test_more_secret_names_are_recognised(name: str) -> None:
    """Security re-review R2."""
    from framehall.sources.provider import is_secret_field_name

    assert is_secret_field_name(name)


@pytest.mark.parametrize("name", ["sort_key", "page_size", "monitor_interval", "keyword", "roots"])
def test_ordinary_names_are_not_secret(name: str) -> None:
    from framehall.sources.provider import is_secret_field_name

    assert not is_secret_field_name(name)


@pytest.mark.parametrize("name", ["sort_key", "group_key", "cache_key", "dedupe_key", "Sort_Key"])
def test_harmless_key_names_stay_harmless_with_broader_log_redaction(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The log redaction may treat every ``*_key`` name as sensitive; the
    exceptions for provider settings still apply."""
    from framehall.sources import provider as provider_module

    def broad(key: str) -> bool:
        return key.lower().endswith(("_key", "-key", ".key")) or "password" in key.lower()

    monkeypatch.setattr(provider_module, "is_sensitive_key", broad)
    assert not provider_module.is_secret_field_name(name)
    assert provider_module.is_secret_field_name("access_key")
    assert provider_module.is_secret_field_name("password")


def test_secrets_must_be_top_level_fields() -> None:
    """Security re-review R6: masking and keep-on-omit work on top-level fields only."""
    from pydantic import BaseModel, Field, SecretStr

    from framehall.sources import ProviderConfig

    class Login(BaseModel):
        user: str = ""
        password: SecretStr | None = None

    class NestedSecret(ProviderConfig):
        login: Login = Login()

    class SecretList(ProviderConfig):
        tokens: list[SecretStr] = Field(default_factory=list)

    class SecretMap(ProviderConfig):
        headers: dict[str, SecretStr] = Field(default_factory=dict)

    registry = ProviderRegistry(network_rules=NetworkRules())
    cases: list[tuple[type[ProviderConfig], str]] = [
        (NestedSecret, "login"),
        (SecretList, "tokens"),
        (SecretMap, "headers"),
    ]
    for model, field in cases:
        cls = _provider(provider_id=f"nested-{field}")
        cls.info = ProviderInfo(
            id=f"nested-{field}",
            name="Test",
            description="",
            capabilities=frozenset({Capability.RESOLVE_ITEM}),
            url_policy=UrlPolicy(),
            config_model=model,
        )
        with pytest.raises(ProviderRegistrationError, match=f"config field {field} nests"):
            registry.register(cls)


async def test_masked_secret_is_refused(registry: ProviderRegistry) -> None:
    await registry.configure("video-site", KEY)
    with pytest.raises(ProviderConfigError) as caught:
        await registry.configure("video-site", {"api_key": "**********", "page_size": 5})
    assert [(error.location, error.type) for error in caught.value.errors] == [
        (("api_key",), "masked_secret")
    ]


async def test_omitted_secret_keeps_its_stored_value(
    registry: ProviderRegistry, store: InMemoryProviderStateStore
) -> None:
    await registry.configure("video-site", KEY)
    await registry.configure("video-site", {"page_size": 7})
    assert store.states["video-site"].config == {"api_key": "k-123", "page_size": 7}


async def test_self_test_failure_logs_no_exception_text() -> None:
    from structlog.testing import capture_logs

    registry = ProviderRegistry(network_rules=NetworkRules())
    registry.register(BrokenSelfTestProvider)
    with capture_logs() as logs:
        await registry.test("broken")
    failure = next(entry for entry in logs if entry["event"] == "source_provider_self_test_failed")
    assert failure["error"] == "RuntimeError"
    assert "exc_info" not in failure
    assert "secret=abc" not in repr(logs)


async def test_external_link_refuses_non_http_urls(registry: ProviderRegistry) -> None:
    provider = registry.get("link-only")
    item = RemoteItem(
        provider_id="link-only",
        external_id="x",
        kind=ItemKind.VIDEO,
        title="t",
        url="local:media/x.mkv",
    )
    with pytest.raises(ValueError, match="http or https"):
        provider.external_link(item)


def test_search_capability_needs_search_and_get_item() -> None:
    from dataclasses import replace

    from framehall.sources import SearchPage, SearchQuery

    class SearchOnly(Provider):
        info = ProviderInfo(
            id="search-only",
            name="Search",
            description="",
            capabilities=frozenset({Capability.SEARCH, Capability.MONITOR}),
            url_policy=UrlPolicy(),
        )

        def handles(self, url: ValidatedUrl) -> bool:
            return False

        async def search(self, query: SearchQuery, *, cursor: str | None = None) -> SearchPage:
            return SearchPage(provider_id="search-only", items=())

    registry = ProviderRegistry(network_rules=NetworkRules())
    with pytest.raises(ProviderRegistrationError, match="does not implement get_item"):
        registry.register(SearchOnly)

    class Complete(SearchOnly):
        info = replace(SearchOnly.info, id="complete")

        async def get_item(self, external_id: str) -> RemoteItem:
            raise NotImplementedError

    registry.register(Complete)  # monitor is satisfied by search

    class Undeclared(Complete):
        info = replace(
            SearchOnly.info, id="undeclared", capabilities=frozenset({Capability.RESOLVE_ITEM})
        )

        async def resolve_item(self, url: ValidatedUrl) -> RemoteItem:
            raise NotImplementedError

    with pytest.raises(ProviderRegistrationError, match="does not declare search"):
        registry.register(Undeclared)
