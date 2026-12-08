# Provider interface, registry and URL safety

Status: **implemented and tested (WP-S2), 2026-12-08.** Code:
`core/src/framehall/sources/`; tests: `core/tests/sources/`. Decision record:
[ADR-0010](../adr/0010-source-manager.md). Provider research and the
download permission of each provider: [PROVIDERS.md](PROVIDERS.md).

This package is the base for every source integration. It contains no real
provider yet: yt-dlp (WP-S3), direct URLs and local directories (WP-S4) and
the broadcasters (WP-S8) build on it. Persistence of provider state in
PostgreSQL and the API come later (see "Limitations").

## 1. Modules

| Module | Contents |
| --- | --- |
| `urls.py` | `UrlPolicy`, `NetworkRules`, `validate_url`, `check_destination`, `validate_redirect`, `is_address_allowed` |
| `netinfo.py` | Detection of the server's own addresses and attached networks from `/proc/net` |
| `capabilities.py` | `Capability`, `DownloadRules`, `RightsBasis`, `decide_download` with `DownloadReason` |
| `models.py` | `RemoteItem`, `LicenseInfo`, `CollectionPage`, `ItemReference`, `MediaFormat`, `SubtitleTrack` |
| `provider.py` | `Provider` base class, `ProviderInfo`, `ProviderConfig`, registration checks |
| `registry.py` | `ProviderRegistry`, `ProviderStateStore` protocol, in-memory store |
| `errors.py` | Errors with stable codes; messages never contain URLs or configuration values |

Other modules import only from `framehall.sources`.

## 2. Capabilities

| Capability | Method | Requires |
| --- | --- | --- |
| `resolve_item` | `resolve_item(url)` → `RemoteItem` | – |
| `list_playlist` | `list_playlist(url, cursor=)` → `CollectionPage` | – |
| `list_channel` | `list_channel(url, cursor=)` → `CollectionPage` | – |
| `monitor` | (listings with stable ids, used by monitoring jobs) | `list_playlist` or `list_channel` |
| `list_formats` | `list_formats(item)` | `resolve_item` |
| `subtitles` | `list_subtitles(item)` | `resolve_item` |
| `download` | (transfer interface arrives with WP-S4/S5) | `resolve_item` and non-empty download rules |
| `external_link` | `external_link(item)` | `resolve_item` |

`ProviderRegistry.register` refuses a provider that declares a capability
without implementing its method, implements a method without declaring the
capability, violates a "requires" column, declares `download` without
download rules (or the reverse), or has an invalid id
(`^[a-z][a-z0-9-]{1,39}$`). Calling an undeclared capability raises
`CapabilityNotSupportedError`.

## 3. Download decisions

`decide_download` (also `ProviderRegistry.decide_download`) decides per item.
The first failing check gives the reason:

1. Provider lacks `download` or its rules permit nothing → `provider_offers_no_download`
2. Item is DRM-protected → `drm_protected`
3. Item is geo-blocked at the server's location → `geo_blocked`
4. Item is unavailable (removed, private) → `unavailable`
5. Availability window not started → `not_yet_available`; ended → `expired`
6. Provider downloads from the administrator's own storage → permitted, `own_storage`
7. Item licence (exact SPDX id) is in the provider's `open_licenses` → permitted, `open_license` (the licence is returned so it can be stored with the file)
8. The source's recorded rights basis is in the provider's `rights_bases` → permitted, `rights_basis`
9. Otherwise `rights_basis_required` (if the provider accepts a rights basis) or `not_permitted_by_operator`

Protection measures and availability come before every permission, so no
licence or rights basis can unlock DRM-protected, geo-blocked or expired
content.

## 4. URL safety (SSRF protection)

Every URL a user submits, and every redirect target, is checked twice.

**Text checks (`validate_url`)**, without network access:

- At most 2048 characters; no whitespace, control characters, backslashes or
  invisible characters (header injection, parser confusion).
- Scheme must be in the provider's allowlist and be `http` or `https`. The
  default policy accepts only `https` on port 443; providers widen it
  explicitly (for example the direct URL provider adds `http` and port 80).
- No user name or password, and no `@` anywhere in the authority.
- Ports 1–65535 only, within the provider's port allowlist.
- Host names are converted to IDNA, lower-cased, and must be valid DNS
  labels. Numeric forms that resolvers read as IPv4 shorthand
  (`2130706433`, `0x7f000001`, `0177.0.0.1`, `127.1`) are refused as
  ambiguous.
- Single-label hosts (`redis`, `postgres`: the Compose service names),
  `localhost`, `*.localhost`, `*.docker.internal` (Docker host gateway) and
  `*.containers.internal` are always refused. `.local`, `.lan`, `.internal`,
  `.intranet`, `.home.arpa` and `.corp` names are refused unless the provider
  uses the local scope and the administrator listed the host.
- Optional host allowlist: a URL matches a listed domain or its subdomains,
  never a look-alike (`videos.example.com.evil.example`).
- IP literals are checked like resolved addresses (below). The normalised URL
  drops the fragment.

**Destination check (`check_destination`)** resolves the host (5 s timeout)
and refuses the URL if any address is not allowed. The caller connects only
to the returned addresses, so a DNS answer that changes later (DNS
rebinding) cannot redirect the connection.

| Address class | Public providers | Local providers |
| --- | --- | --- |
| Globally routable unicast | allowed | allowed |
| Private (10/8, 172.16/12, 192.168/16, 100.64/10, fc00::/7) and networks the server is attached to | refused | allowed only inside a network the administrator listed, on ports 80 and 443 plus listed ports |
| The server's own addresses; administrator deny list | refused | refused |
| Loopback, unspecified (0/8, ::), link-local incl. 169.254.169.254, multicast, reserved, broadcast, documentation, benchmarking | refused | refused |
| IPv4-mapped (`::ffff:a.b.c.d`) and NAT64 (`64:ff9b::/96`) | as the embedded IPv4 | as the embedded IPv4 |
| 6to4, Teredo, IPv4-compatible, scoped IPv6 (`%eth0`) | refused | refused |

**Network rules.** `NetworkRules` hold the server-wide settings: the local
networks, host names and extra ports that local-scope providers may reach
(empty by default, so the local scope reaches nothing private until the
administrator lists it), a deny list that wins over everything, and the
detected facts. `detect_network_rules()` reads `/proc/net/route`,
`/proc/net/fib_trie` and `/proc/net/if_inet6`: the server's own addresses
are always refused, and the networks it is attached to (inside Docker: the
FRAMEHALL service network with PostgreSQL and Valkey, and the host gateway)
are refused unless the administrator lists them. The registry applies the
rules to every provider's policy.

**Redirects (`validate_redirect`)**: at most 5; relative targets are
resolved against the current URL; the target is validated like a new URL
(same provider policy, so host allowlists hold across redirects) and must
pass `check_destination` again. HTTPS → HTTP downgrades are refused unless
the policy allows them.

## 5. Registry

```python
registry = ProviderRegistry(store)          # store: ProviderStateStore
registry.register(SomeProvider)             # validated declaration
await registry.load()                       # apply persisted state
await registry.configure("id", {...})       # validated, replaces the configuration
await registry.enable("id")                 # needs a valid configuration
await registry.disable("id")
result = await registry.test("id")          # self-test, also while disabled
provider, url = registry.find_for_url(raw)  # first enabled provider that accepts it
accepted = await registry.accept_url(raw)   # plus the DNS destination check
```

- Configuration is a Pydantic model per provider (`extra="forbid"`, frozen).
  Validation errors list field locations and error types, never the
  submitted values. Credentials must use `SecretStr`: registration refuses
  a configuration field with a sensitive name (`api_key`, `password`,
  `token`, `cookies`, ...) of another type, also in nested models. Status
  output masks secrets as `**********`; that mask is refused as a submitted
  value, and a secret left out of `configure()` keeps its stored value.
- Stored configuration that no longer validates (after an update) disables
  the provider and logs the failing fields; stored state for providers that
  are no longer registered is ignored with a warning.
- Self-tests run with a 15 s timeout; exceptions and timeouts become failed
  checks that name only the exception type, and the log records only the
  type (exception text can contain URLs with keys).
- URLs that providers return (`RemoteItem.url`, thumbnails, licence links,
  listing entries, `external_link()`) must be plain `http`/`https` links
  without credentials; `javascript:`, `data:` and other schemes are refused
  when the model is built. Local directory items use `local:<root>/<path>`
  locators, which are never links.
- URL routing reports an unsafe URL (`UrlRejectedError` with its reason)
  in preference to "no provider", so users see why a URL was refused.

## 6. Adding a provider

1. Subclass `Provider`, set `info = ProviderInfo(...)` with the
   capabilities, a `UrlPolicy` (host allowlist for platform providers), the
   `DownloadRules` from [PROVIDERS.md](PROVIDERS.md), `terms_url` and the
   known limitations.
2. Implement `handles()` and one method per declared capability. Return
   timezone-aware times; set `drm_protected`, `availability` and the
   availability window from the provider's data; set `LicenseInfo.spdx_id`
   only for an exactly identified licence.
3. Use recorded fixtures for tests; never contact the provider in CI.

## 7. Limitations

- Provider state is kept in the in-memory store. The PostgreSQL store (table
  `providers`) needs the first migration from WP-B1. Before it lands, secret
  fields must be encrypted at rest with a key outside the database (security
  review finding 3); that needs a cryptography dependency and an ADR.
- yt-dlp opens its own connections, so `check_destination` does not cover
  them. The yt-dlp provider (WP-S3) ships only together with an egress proxy
  that applies these network rules to every connection (security review
  finding 2).
- There is no transfer (download) method yet; WP-S4 adds the HTTP client
  that connects only to the addresses `check_destination` returned and
  re-checks every redirect.
- The administrator settings in `NetworkRules` (local networks, hosts,
  ports, deny list) are constructor arguments for now; they become server
  settings with WP-B7 and the Source Manager API (WP-S9). Until then nothing
  is listed, so local-scope providers reach no private address.
- Rights bases are an input to `decide_download`; recording them per source
  (who, when) comes with subscriptions (WP-S6) and the API (WP-S9).
