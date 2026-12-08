"""URL validation and SSRF protection, including malicious inputs."""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence

import pytest

from framehall.sources.errors import UrlRejectedError, UrlRejection
from framehall.sources.urls import (
    MAX_REDIRECTS,
    MAX_URL_LENGTH,
    NetworkRules,
    NetworkScope,
    UrlPolicy,
    check_destination,
    is_address_allowed,
    validate_redirect,
    validate_url,
)
from tests.sources.conftest import FakeResolver

ANY = frozenset({"https", "http"})
PUBLIC = UrlPolicy(schemes=ANY, ports=None)
RULES = NetworkRules(
    local_networks=frozenset(
        ipaddress.ip_network(network)
        for network in ("10.0.0.0/8", "192.168.0.0/16", "100.64.0.0/10", "fd00::/8")
    ),
    local_hosts=frozenset({"nas.local"}),
)
LOCAL = UrlPolicy(schemes=ANY, ports=None, network_scope=NetworkScope.LOCAL, network=RULES)
VIDEO_SITE = UrlPolicy(hosts=frozenset({"videos.example.com"}))


def rejection(raw: str, policy: UrlPolicy = PUBLIC) -> UrlRejection:
    with pytest.raises(UrlRejectedError) as caught:
        validate_url(raw, policy)
    return caught.value.reason


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        # loopback, unspecified and the server itself
        ("http://127.0.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://127.255.255.254:6379/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://0.0.0.0/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[::1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[::]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://localhost/", UrlRejection.INTERNAL_HOST),
        ("http://LOCALHOST./", UrlRejection.INTERNAL_HOST),
        ("http://api.localhost/", UrlRejection.INTERNAL_HOST),
        # Compose service names and other single-label hosts
        ("http://redis:6379/", UrlRejection.INTERNAL_HOST),
        ("http://postgres/", UrlRejection.INTERNAL_HOST),
        # private naming scopes
        ("http://nas.local/", UrlRejection.INTERNAL_HOST),
        ("http://router.home.arpa/", UrlRejection.INTERNAL_HOST),
        ("http://service.internal/", UrlRejection.INTERNAL_HOST),
        # cloud metadata and link-local
        ("http://169.254.169.254/latest/meta-data/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[fe80::1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[fe80::1%25eth0]/", UrlRejection.INVALID),
        # private networks
        ("http://10.0.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://172.16.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://172.31.255.255/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://192.168.1.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://100.64.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[fd00::1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        # IPv4 hidden in IPv6
        ("http://[::ffff:127.0.0.1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[::ffff:7f00:1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[::ffff:a9fe:a9fe]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[64:ff9b::7f00:1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[2002:7f00:1::]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[::127.0.0.1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        # numeric shorthand that resolvers read as 127.0.0.1
        ("http://2130706433/", UrlRejection.AMBIGUOUS_HOST),
        ("http://0x7f000001/", UrlRejection.AMBIGUOUS_HOST),
        ("http://0x7f.0.0.1/", UrlRejection.AMBIGUOUS_HOST),
        ("http://0177.0.0.1/", UrlRejection.AMBIGUOUS_HOST),
        ("http://127.1/", UrlRejection.AMBIGUOUS_HOST),
        ("http://127.0.1/", UrlRejection.AMBIGUOUS_HOST),
        ("http://017700000001/", UrlRejection.AMBIGUOUS_HOST),
        # multicast, reserved, documentation, broadcast
        ("http://224.0.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://255.255.255.255/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://240.0.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://192.0.2.10/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[ff02::1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://[2001:db8::1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
        # credentials and userinfo tricks
        ("http://user:secret@videos.example.com/", UrlRejection.CREDENTIALS),
        ("http://videos.example.com@127.0.0.1/", UrlRejection.CREDENTIALS),
        ("http://@videos.example.com/", UrlRejection.CREDENTIALS),
        # schemes
        ("file:///etc/passwd", UrlRejection.SCHEME_NOT_ALLOWED),
        ("gopher://videos.example.com:6379/_INFO", UrlRejection.SCHEME_NOT_ALLOWED),
        ("ftp://videos.example.com/file.mp4", UrlRejection.SCHEME_NOT_ALLOWED),
        ("javascript:alert(1)", UrlRejection.SCHEME_NOT_ALLOWED),
        ("data:text/html,hello", UrlRejection.SCHEME_NOT_ALLOWED),
        ("videos.example.com/watch", UrlRejection.SCHEME_NOT_ALLOWED),
        ("//videos.example.com/watch", UrlRejection.SCHEME_NOT_ALLOWED),
        # malformed input
        ("http:///path", UrlRejection.HOST_MISSING),
        ("http://", UrlRejection.HOST_MISSING),
        ("http://[::1/", UrlRejection.INVALID),
        ("http://videos.example.com:99999/", UrlRejection.INVALID),
        ("http://videos.example.com:0/", UrlRejection.INVALID),
        ("http://videos.example.com:-1/", UrlRejection.INVALID),
        (" http://videos.example.com/", UrlRejection.INVALID),
        ("http://videos.example.com/ path", UrlRejection.INVALID),
        ("http://videos.example.com/\r\nX-Injected: 1", UrlRejection.INVALID),
        ("http://videos.example.com\\@127.0.0.1/", UrlRejection.INVALID),
        ("http://videos.example.com/\x00", UrlRejection.INVALID),
        ("http://vid​eos.example.com/", UrlRejection.INVALID),
        ("http://-videos.example.com/", UrlRejection.INVALID),
        ("http://videos..example.com/", UrlRejection.INVALID),
        ("http://" + "a" * 64 + ".example.com/", UrlRejection.INVALID),
        ("http://videos.example.com/" + "a" * MAX_URL_LENGTH, UrlRejection.TOO_LONG),
    ],
)
def test_malicious_and_invalid_urls_are_rejected(raw: str, reason: UrlRejection) -> None:
    assert rejection(raw) is reason


@pytest.mark.parametrize(
    ("raw", "expected_url", "host", "port"),
    [
        (
            "https://videos.example.com/watch?v=1",
            "https://videos.example.com/watch?v=1",
            "videos.example.com",
            443,
        ),
        ("HTTP://Videos.Example.COM", "http://videos.example.com/", "videos.example.com", 80),
        (
            "https://videos.example.com./a#fragment",
            "https://videos.example.com/a",
            "videos.example.com",
            443,
        ),
        (
            "https://videos.example.com:8443/a",
            "https://videos.example.com:8443/a",
            "videos.example.com",
            8443,
        ),
        (
            "https://bücher.example/a",
            "https://xn--bcher-kva.example/a",
            "xn--bcher-kva.example",
            443,
        ),
        (
            "https://\uff56ideos.example.com/",
            "https://videos.example.com/",
            "videos.example.com",
            443,
        ),
        ("http://93.184.215.14/a.mp4", "http://93.184.215.14/a.mp4", "93.184.215.14", 80),
        (
            "http://[2606:2800:21f:cb07::1]:8080/",
            "http://[2606:2800:21f:cb07::1]:8080/",
            "2606:2800:21f:cb07::1",
            8080,
        ),
        (
            "http://[::ffff:93.184.215.14]/",
            "http://[::ffff:93.184.215.14]/",
            "::ffff:93.184.215.14",
            80,
        ),
        ("http://[64:ff9b::5db8:d70e]/", "http://[64:ff9b::5db8:d70e]/", "64:ff9b::5db8:d70e", 80),
    ],
)
def test_valid_urls_are_normalised(raw: str, expected_url: str, host: str, port: int) -> None:
    url = validate_url(raw, PUBLIC)
    assert url.url == expected_url
    assert url.host == host
    assert url.port == port


def test_literal_ip_is_kept_for_connection() -> None:
    url = validate_url("http://93.184.215.14/", PUBLIC)
    assert url.ip == ipaddress.ip_address("93.184.215.14")
    assert validate_url("https://videos.example.com/", PUBLIC).ip is None


@pytest.mark.parametrize(
    "raw",
    [
        "https://videos.example.com/watch",
        "https://m.videos.example.com/watch",
        "https://VIDEOS.example.com/",
    ],
)
def test_host_allowlist_accepts_domain_and_subdomains(raw: str) -> None:
    assert validate_url(raw, VIDEO_SITE).host.endswith("videos.example.com")


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("https://videos.example.com.evil.example/", UrlRejection.HOST_NOT_ALLOWED),
        ("https://evilvideos.example.com/", UrlRejection.HOST_NOT_ALLOWED),
        ("https://example.com/", UrlRejection.HOST_NOT_ALLOWED),
        ("https://93.184.215.14/", UrlRejection.HOST_NOT_ALLOWED),
        ("http://videos.example.com/", UrlRejection.SCHEME_NOT_ALLOWED),
    ],
)
def test_host_allowlist_rejects_lookalikes(raw: str, reason: UrlRejection) -> None:
    assert rejection(raw, VIDEO_SITE) is reason


def test_defaults_accept_https_on_port_443_only() -> None:
    assert validate_url("https://videos.example.com/", UrlPolicy()).port == 443
    assert rejection("http://videos.example.com/", UrlPolicy()) is UrlRejection.SCHEME_NOT_ALLOWED
    assert rejection("https://videos.example.com:8443/", UrlPolicy()) is (
        UrlRejection.PORT_NOT_ALLOWED
    )


def test_port_allowlist() -> None:
    policy = UrlPolicy(schemes=ANY, ports=frozenset({443}))
    assert validate_url("https://videos.example.com/", policy).port == 443
    assert rejection("https://videos.example.com:8443/", policy) is UrlRejection.PORT_NOT_ALLOWED
    assert rejection("http://videos.example.com/", policy) is UrlRejection.PORT_NOT_ALLOWED


def test_local_scope_reaches_only_listed_networks_and_hosts() -> None:
    for raw in [
        "http://192.168.1.20/",
        "https://10.1.2.3/",
        "http://[fd12::1]/",
        "http://nas.local/",
    ]:
        validate_url(raw, LOCAL)
    for raw, reason in [
        ("http://172.17.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),  # not listed
        ("http://10.1.2.3:8096/", UrlRejection.PORT_NOT_ALLOWED),  # only 80 and 443
        ("http://printer.lan/", UrlRejection.INTERNAL_HOST),  # not listed
        ("http://127.0.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://169.254.169.254/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://localhost/", UrlRejection.INTERNAL_HOST),
        ("http://redis:6379/", UrlRejection.INTERNAL_HOST),
        ("http://[::ffff:127.0.0.1]/", UrlRejection.ADDRESS_NOT_ALLOWED),
    ]:
        assert rejection(raw, LOCAL) is reason


@pytest.mark.parametrize("scope", ["public", "local"])
@pytest.mark.parametrize(
    "raw",
    [
        "http://host.docker.internal:2375/containers/json",
        "http://gateway.docker.internal/",
        "http://host.containers.internal/",
    ],
)
def test_container_host_names_are_always_refused(raw: str, scope: str) -> None:
    policy = LOCAL if scope == "local" else PUBLIC
    assert rejection(raw, policy) is UrlRejection.INTERNAL_HOST


def test_empty_rules_make_the_local_scope_as_strict_as_public() -> None:
    policy = UrlPolicy(schemes=ANY, ports=None, network_scope=NetworkScope.LOCAL)
    assert rejection("http://192.168.1.20/", policy) is UrlRejection.ADDRESS_NOT_ALLOWED
    assert rejection("http://nas.local/", policy) is UrlRejection.INTERNAL_HOST
    validate_url("https://videos.example.com/", policy)


def test_extra_local_ports() -> None:
    rules = NetworkRules(
        local_networks=frozenset({ipaddress.ip_network("10.0.0.0/8")}),
        local_ports=frozenset({8096}),
    )
    policy = UrlPolicy(schemes=ANY, ports=None, network_scope=NetworkScope.LOCAL, network=rules)
    validate_url("http://10.1.2.3:8096/", policy)
    assert rejection("http://10.1.2.3/", policy) is UrlRejection.PORT_NOT_ALLOWED
    validate_url("http://93.184.215.14:8080/", policy)  # public destinations are not limited


def test_own_connected_and_denied_networks() -> None:
    rules = NetworkRules(
        local_networks=frozenset(
            {ipaddress.ip_network("192.168.1.0/24"), ipaddress.ip_network("10.0.0.0/8")}
        ),
        own_addresses=frozenset({ipaddress.ip_address("192.168.1.5")}),
        connected_networks=frozenset(
            {ipaddress.ip_network("192.168.1.0/24"), ipaddress.ip_network("172.18.0.0/16")}
        ),
        denied_networks=frozenset(
            {ipaddress.ip_network("10.9.0.0/16"), ipaddress.ip_network("93.184.215.0/24")}
        ),
    )
    local = UrlPolicy(schemes=ANY, ports=None, network_scope=NetworkScope.LOCAL, network=rules)
    public = UrlPolicy(schemes=ANY, ports=None, network=rules)
    validate_url("http://192.168.1.20/", local)  # connected but listed
    for raw, policy in [
        ("http://192.168.1.5/", local),  # the server itself, even though listed
        ("http://172.18.0.3/", local),  # FRAMEHALL's own Docker network
        ("http://10.9.1.1/", local),  # denied wins over listed
        ("http://93.184.215.14/", public),  # denied public range
        ("http://[::ffff:192.168.1.5]/", local),
    ]:
        assert rejection(raw, policy) is UrlRejection.ADDRESS_NOT_ALLOWED


def test_broad_listing_does_not_open_attached_networks() -> None:
    """Security re-review R1: a listing wider than an attached network does not count."""

    def local_policy(*listed: str) -> UrlPolicy:
        rules = NetworkRules(
            local_networks=frozenset(ipaddress.ip_network(item) for item in listed),
            connected_networks=frozenset(
                {ipaddress.ip_network("172.18.0.0/16"), ipaddress.ip_network("192.168.1.0/24")}
            ),
        )
        return UrlPolicy(schemes=ANY, ports=None, network_scope=NetworkScope.LOCAL, network=rules)

    broad = local_policy("172.16.0.0/12", "192.168.0.0/16")
    assert rejection("http://172.18.0.5/", broad) is UrlRejection.ADDRESS_NOT_ALLOWED
    assert rejection("http://192.168.1.20/", broad) is UrlRejection.ADDRESS_NOT_ALLOWED
    validate_url("http://172.20.0.5/", broad)  # inside the listing, not attached
    exact = local_policy("192.168.1.0/24", "172.18.0.7/32")
    validate_url("http://192.168.1.20/", exact)  # the LAN under host networking
    validate_url("http://172.18.0.7/", exact)  # one host listed on purpose
    assert rejection("http://172.18.0.8/", exact) is UrlRejection.ADDRESS_NOT_ALLOWED


@pytest.mark.parametrize(
    ("address", "public", "local"),
    [
        ("8.8.8.8", True, True),
        ("2606:4700:4700::1111", True, True),
        ("10.0.0.1", False, True),
        ("100.100.100.100", False, True),
        ("fd00::1", False, True),
        ("::ffff:10.0.0.1", False, True),
        ("::ffff:8.8.8.8", True, True),
        ("64:ff9b::808:808", True, True),
        ("64:ff9b::a00:1", False, True),
        ("127.0.0.1", False, False),
        ("169.254.169.254", False, False),
        ("fe80::1", False, False),
        ("0.0.0.0", False, False),  # noqa: S104
        ("::", False, False),
        ("2002:c000:204::1", False, False),
        ("198.18.0.1", False, False),
    ],
)
def test_address_rules(address: str, public: bool, local: bool) -> None:
    parsed = ipaddress.ip_address(address)
    assert is_address_allowed(parsed, NetworkScope.PUBLIC, RULES) is public
    assert is_address_allowed(parsed, NetworkScope.LOCAL, RULES) is local
    if not public:
        assert not is_address_allowed(parsed, NetworkScope.LOCAL)  # nothing listed


def test_scoped_ipv6_address_is_never_allowed() -> None:
    assert not is_address_allowed(ipaddress.ip_address("fe80::1%eth0"), NetworkScope.LOCAL)


async def test_destination_returns_checked_addresses(resolver: FakeResolver) -> None:
    url = validate_url("https://videos.example.com/watch", PUBLIC)
    addresses = await check_destination(url, PUBLIC, resolver=resolver)
    assert [str(address) for address in addresses] == [
        "93.184.215.14",
        "2606:2800:21f:cb07:6820:80da:af6b:8b2c",
    ]
    assert resolver.queries == [("videos.example.com", 443)]


async def test_destination_with_literal_ip_skips_dns(resolver: FakeResolver) -> None:
    url = validate_url("http://93.184.215.14/", PUBLIC)
    assert await check_destination(url, PUBLIC, resolver=resolver) == (url.ip,)
    assert resolver.queries == []


@pytest.mark.parametrize(
    ("host", "reason"),
    [
        ("rebind.example.com", UrlRejection.ADDRESS_NOT_ALLOWED),  # one bad record is enough
        ("metadata.example.com", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("lan.example.com", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("mapped.example.com", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("zone.example.com", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("garbage.example.com", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("empty.example.com", UrlRejection.RESOLUTION_FAILED),
        ("unknown.example.com", UrlRejection.RESOLUTION_FAILED),
    ],
)
async def test_destination_rejects_internal_records(
    resolver: FakeResolver, host: str, reason: UrlRejection
) -> None:
    url = validate_url(f"https://{host}/", PUBLIC)
    with pytest.raises(UrlRejectedError) as caught:
        await check_destination(url, PUBLIC, resolver=resolver)
    assert caught.value.reason is reason


async def test_local_scope_destination_allows_lan(resolver: FakeResolver) -> None:
    url = validate_url("https://lan.example.com/", LOCAL)
    addresses = await check_destination(url, LOCAL, resolver=resolver)
    assert [str(address) for address in addresses] == ["192.168.1.20"]


async def test_resolver_timeout_is_a_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from framehall.sources import urls

    monkeypatch.setattr(urls, "RESOLVE_TIMEOUT_SECONDS", 0.01)

    async def slow(host: str, port: int) -> Sequence[str]:
        await asyncio.sleep(1)
        return ["93.184.215.14"]

    url = validate_url("https://videos.example.com/", PUBLIC)
    with pytest.raises(UrlRejectedError) as caught:
        await check_destination(url, PUBLIC, resolver=slow)
    assert caught.value.reason is UrlRejection.RESOLUTION_FAILED


def test_rejection_message_does_not_echo_the_url() -> None:
    with pytest.raises(UrlRejectedError) as caught:
        validate_url("http://user:hunter2@videos.example.com/?token=abc", PUBLIC)
    assert "hunter2" not in str(caught.value)
    assert "token" not in str(caught.value)


class TestRedirects:
    current = validate_url("https://videos.example.com/watch?v=1", PUBLIC)

    def test_relative_redirect_is_resolved(self) -> None:
        target = validate_redirect(self.current, "/video/1.mp4", PUBLIC, hops=0)
        assert target.url == "https://videos.example.com/video/1.mp4"

    def test_absolute_redirect_to_other_public_host(self) -> None:
        target = validate_redirect(self.current, "https://media.example.org/1.mp4", PUBLIC, hops=1)
        assert target.host == "media.example.org"

    @pytest.mark.parametrize(
        ("location", "reason"),
        [
            ("http://127.0.0.1/", UrlRejection.ADDRESS_NOT_ALLOWED),
            ("//169.254.169.254/latest/meta-data/", UrlRejection.ADDRESS_NOT_ALLOWED),
            ("http://localhost:6379/", UrlRejection.INTERNAL_HOST),
            ("file:///etc/passwd", UrlRejection.SCHEME_NOT_ALLOWED),
            ("http://videos.example.com/insecure", UrlRejection.INSECURE_REDIRECT),
            ("https://user:pw@videos.example.com/", UrlRejection.CREDENTIALS),
            ("/a\r\nSet-Cookie: x=1", UrlRejection.INVALID),
        ],
    )
    def test_unsafe_redirects_are_rejected(self, location: str, reason: UrlRejection) -> None:
        with pytest.raises(UrlRejectedError) as caught:
            validate_redirect(self.current, location, PUBLIC, hops=0)
        assert caught.value.reason is reason

    def test_redirect_limit(self) -> None:
        validate_redirect(self.current, "/next", PUBLIC, hops=MAX_REDIRECTS - 1)
        with pytest.raises(UrlRejectedError) as caught:
            validate_redirect(self.current, "/next", PUBLIC, hops=MAX_REDIRECTS)
        assert caught.value.reason is UrlRejection.TOO_MANY_REDIRECTS

    def test_insecure_redirect_can_be_allowed_explicitly(self) -> None:
        policy = UrlPolicy(schemes=ANY, ports=None, allow_insecure_redirects=True)
        target = validate_redirect(self.current, "http://media.example.org/", policy, hops=0)
        assert target.scheme == "http"

    def test_redirect_must_stay_on_allowed_hosts(self) -> None:
        current = validate_url("https://videos.example.com/", VIDEO_SITE)
        with pytest.raises(UrlRejectedError) as caught:
            validate_redirect(current, "https://media.example.org/", VIDEO_SITE, hops=0)
        assert caught.value.reason is UrlRejection.HOST_NOT_ALLOWED
