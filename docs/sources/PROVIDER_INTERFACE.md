# Provider interface, registry, URL safety and the first providers

Status: **implemented and tested (WP-S2, security fixes, WP-S4, MediathekView, egress proxy, WP-S3 YouTube, WP-S5 domain logic and download jobs, egress gateway), 2026-12-08.** Code:
`core/src/framehall/sources/`; tests: `core/tests/sources/`. Decision record:
[ADR-0010](../adr/0010-source-manager.md). Provider research and the
download permission of each provider: [PROVIDERS.md](PROVIDERS.md).

This package is the base for every source integration. It ships four
providers: direct URLs and local directories (WP-S4, section 7),
MediathekView ([MEDIATHEKVIEW.md](MEDIATHEKVIEW.md)) and YouTube through
yt-dlp (WP-S3, [YOUTUBE.md](YOUTUBE.md)).
Provider state is stored in PostgreSQL (`source_providers`); administrators
change it through the Source Manager API ([API.md](API.md)).

## 1. Modules

| Module | Contents |
| --- | --- |
| `urls.py` | `UrlPolicy`, `NetworkRules`, `validate_url`, `check_destination`, `validate_redirect`, `is_address_allowed` |
| `netinfo.py` | Detection of the server's own addresses and attached networks from `/proc/net` |
| `capabilities.py` | `Capability`, `DownloadRules`, `RightsBasis`, `decide_download` with `DownloadReason` |
| `models.py` | `RemoteItem`, `LicenseInfo`, `CollectionPage`, `ItemReference`, `MediaFormat`, `SubtitleTrack`, `SearchQuery`, `SearchPage` |
| `provider.py` | `Provider` base class, `ProviderInfo`, `ProviderConfig`, `ProviderContext`, registration checks |
| `registry.py` | `ProviderRegistry`, `ProviderStateStore` protocol, in-memory store |
| `http.py` | `SafeHttpClient`: HTTP requests pinned to checked addresses, redirects re-checked |
| `transfer.py` | `download_file`: size-limited, resumable file download into a `.part` file, published without overwriting |
| `egress.py` | `EgressProxy`: loopback proxy that checks every connection of tools such as yt-dlp; `GatewayAddress` |
| `gateway.py` | The egress gateway service of the `downloader` (`python -m framehall.sources.gateway`, section 7) |
| `paths.py` | Path safety for local files: `LocalRoot`, `resolve_inside`, `scan_directory`, `safe_filename` |
| `media.py` | Media type detection from file extensions and `Content-Type` |
| `numbers.py` | `parse_decimal`: ASCII-only number parsing for headers, cursors and provider data |
| `downloads/` | Download manager: states, retries, queue, progress, time limits, storage, file name templates, the service that creates and dispatches downloads, work directories ([DOWNLOADS.md](DOWNLOADS.md)) |
| `jobs.py` | Handlers of the `sources.download`, `sources.tick` and `sources.cleanup` jobs |
| `tables.py`, `store.py` | Tables `source_providers` and `source_downloads`; `PostgresProviderStateStore` |
| `settings.py` | `SourcesSettings`: server settings `FRAMEHALL_SOURCES_*` |
| `providers/` | Built-in providers (`BUILTIN_PROVIDERS`): direct URL, local directory, MediathekView (`providers/mediathekview/`) |
| `errors.py` | Errors with stable codes; messages never contain URLs, paths or configuration values |

Other modules import only from `framehall.sources`.

## 2. Capabilities

| Capability | Method | Requires |
| --- | --- | --- |
| `resolve_item` | `resolve_item(url)` → `RemoteItem` | – |
| `list_playlist` | `list_playlist(url, cursor=)` → `CollectionPage` | – |
| `list_channel` | `list_channel(url, cursor=)` → `CollectionPage` | – |
| `list_directory` | `list_directory(location, cursor=)` → `CollectionPage` | – |
| `search` | `search(query, cursor=)` → `SearchPage`, `get_item(external_id)` → `RemoteItem` | – |
| `monitor` | (listings or searches with stable ids, used by subscriptions, [SUBSCRIPTIONS.md](SUBSCRIPTIONS.md)); syntax checks `valid_external_id(id)`, and for playlists and channels `collection_kind(url)` and `is_item_url(url, id)` | `list_playlist`, `list_channel`, `list_directory` or `search` |
| `list_formats` | `list_formats(item)` | `resolve_item` or `search` |
| `subtitles` | `list_subtitles(item)` | `resolve_item` or `search` |
| `download` | `fetch(request, directory, progress=)` → `DownloadOutcome` (below) | `resolve_item`, `search` or `list_directory`, and non-empty download rules |
| `external_link` | `external_link(item)` | `resolve_item` or `search` |

`fetch` is the download manager's entry point. `DownloadRequest` carries
the item id (for direct URLs the URL), the rights basis the administrator
recorded and provider options (MediathekView: `quality`). `directory` is the
download's own work directory: the provider keeps partial files there with
a `.part` suffix (or in a folder of its own), gives the finished file its
name only when it is complete, and returns it. In download jobs `directory`
is `/proc/<pid>/fd/<n>` of the work directory the attempt holds open
(DJ-7c): providers use it as given and never resolve it, because the
resolved path could lead somewhere else by the time they write. It checks the download
permission again and stops any thread or process it started when the
attempt is cancelled. It may raise, other than by being cancelled, only
after every thread and child process it started has stopped: the work
directory is closed as soon as `fetch` returns or raises (LW-1). The
download manager probes the file, chooses its
extension and places it ([DOWNLOADS.md](DOWNLOADS.md) section 9).

`SearchQuery` holds a text (at most 200 characters), optional exact channel
and series filters, a duration range, whether future items are included and
the sort order. A query without text, channel and series (`is_empty`)
lists the newest items. `SearchPage.next_cursor` is opaque; a malformed or
out-of-range cursor raises `InvalidCursorError`.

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
9. The provider's rules allow private copies (`private_copy`) and the item is
   eligible (`RemoteItem.private_copy_eligible`) → permitted, `private_copy`,
   only when the administrator has confirmed private use in the provider's
   settings; otherwise `private_copy_not_confirmed`
10. Otherwise `rights_basis_required` (if the provider accepts a rights basis) or `not_permitted_by_operator`

Protection measures and availability come before every permission, so no
licence, rights basis or confirmation can unlock DRM-protected, geo-blocked
or expired content. `ProviderRegistry.decide_download` passes the provider's
`private_copy_confirmed` only while the provider is enabled. The private copy
step exists for the owner's decision on public broadcaster media libraries
(PROVIDERS.md sections 2 and 10, Q3, and [MEDIATHEKVIEW.md](MEDIATHEKVIEW.md) section 4).

## 4. URL safety (SSRF protection)

Every URL a user submits, and every redirect target, is checked twice.

**Text checks (`validate_url`)**, without network access:

- At most 2048 characters; no whitespace, control characters, backslashes or
  invisible and format characters such as U+202E (header injection, parser
  confusion, disguised link text).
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
are refused unless the administrator lists them. Inside an attached network
only a listing at least as narrow as that network counts: listing the LAN
`192.168.1.0/24` works under host networking, but a broad `172.16.0.0/12`
does not open the FRAMEHALL service network `172.18.0.0/16` inside it (list
single hosts there if that is really wanted). The registry applies the rules
to every provider's policy through `ProviderContext`.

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
  `token`, `cookies`, `passphrase`, `netrc`, any name ending in `key` such
  as `access_key` or `private_key`, ...) of another type, also in nested
  models. Secrets must be top-level fields (`SecretStr`, `SecretBytes`,
  optionally `None`); secrets inside nested models, lists or mappings are
  refused at registration. Status output masks secrets as `**********`;
  that mask is refused as a submitted value, and a secret left out of
  `configure()` keeps its stored value.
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
  in preference to "no provider", so users see why a URL was refused. A
  port outside a provider's allowlist is reported as `port_not_allowed`
  when that provider would otherwise take the URL.
- Providers get a `ProviderContext` from the registry: resolver, network
  rules, HTTP transport (tests inject a fake one), clock, the state
  directory for caches (`state_directory`, one subdirectory per provider
  id), the directories no local source may expose (`protected_paths`) and
  the connector that `EgressProxy` uses upstream (`egress_connector`; tests
  inject a fake internet) and the programs providers may start
  (`tools`: `ToolPaths` with FFmpeg and deno, from server configuration and
  never from provider settings), and in the `downloader` the egress gateway
  every connection goes through (`egress_gateway`, section 7). They make HTTP requests only through
  `SafeHttpClient` with that context, and tools that open their own
  connections only through `EgressProxy`.
- `ProviderInfo.attribution` is a data source credit that the interface
  shows wherever the provider's results appear (MediathekView asks for one);
  the registry reports it in the provider status.
- Errors with stable codes for callers: `item_not_found` (an id the
  provider no longer knows), `provider_not_ready` (for example no film list
  imported yet, with a reason code), `download_not_permitted` (carries the
  `DownloadReason`), `invalid_cursor`, `item_unavailable` (the platform
  refuses the item: private, members only, age restricted, geo blocked,
  removed, not yet available; carries a reason code).

## 6. Adding a provider

1. Subclass `Provider`, set `info = ProviderInfo(...)` with the
   capabilities, a `UrlPolicy` (host allowlist for platform providers), the
   `DownloadRules` from [PROVIDERS.md](PROVIDERS.md), `terms_url` and the
   known limitations.
2. Implement `handles()` and one method per declared capability (for
   `monitor` also the syntax checks Core runs on monitoring results, which
   accept nothing by default). Return
   timezone-aware times; set `drm_protected`, `availability` and the
   availability window from the provider's data; set `LicenseInfo.spdx_id`
   only for an exactly identified licence.
3. Fetch over HTTP only with `SafeHttpClient` (section 7), never with a
   plain client: also for thumbnails, subtitles and other URLs a provider
   returns, because `check_remote_url` checks only their syntax.
4. Use recorded fixtures for tests; never contact the provider in CI.

## 7. HTTP client and built-in providers

**`SafeHttpClient`** (`http.py`) is the only way providers fetch over HTTP:

- Every request runs `check_destination` first and connects to a checked IP
  address, sending the original host name as `Host` header and TLS server
  name, so certificates are verified against the name and a changing DNS
  answer cannot redirect the connection. If the first address refuses the
  connection, the next checked address is tried.
- Redirects are followed by the client itself (at most 5): each target is
  validated with the provider's policy, resolved and checked again. Proxy
  variables from the environment are ignored (`trust_env=False`), because a
  proxy would resolve names itself. Connections are not kept alive for
  reuse: a pooled connection is matched by address and port only, so one
  whose certificate was checked for one name could otherwise serve another.
- `GET` and `HEAD` only; 30 s timeout (10 s to connect); a fixed
  `User-Agent`. `iter_bytes(max_bytes=)` stops a body at a size limit.
- Other modules that call remote services (metadata matching, artwork)
  use it too, from `framehall.sources`: `SafeHttpClient`, `SafeResponse`,
  `FetchError`, `FetchFailure`, with their own `UrlPolicy` (host
  allowlist, HTTPS on 443, scope `PUBLIC`) whose `network` is the server's
  `NetworkRules` (`detect_network_rules()` once at startup, the same rules
  the provider registry gets). `system_resolver` is the production
  resolver; tests pass a fake one. Decoded JSON from remote servers is
  checked with `nesting_exceeds` (Python's decoder has no nesting limit of
  its own on every version).
  Failures are `FetchError` with a code (`connection_failed`, `timeout`,
  `http_status`, `too_large`, `not_media`, `protocol_error`,
  `refused_by_gateway`) and no URL.
- With `gateway` set (from `ProviderContext.egress_gateway`), requests go
  through the egress gateway instead of to a checked address: HTTPS in a
  `CONNECT` tunnel (TLS end to end, the certificate is still checked against
  the name here), HTTP in absolute form. Names are not resolved locally;
  ports other than 80 and 443 are refused before asking the gateway. A
  refusal by the gateway is `refused_by_gateway` and is not retried.

**`EgressProxy`** (`egress.py`) is for tools that open their own
connections, such as yt-dlp (security review finding 2, re-review R8). Such
a tool gets the proxy's URL and no other way out:

- The proxy listens on `127.0.0.1` on a free port and requires a random
  password (`Proxy-Authorization: Basic`, user `framehall`), so other local
  processes cannot use it. The URL contains the password: never log it.
- `CONNECT host:port` (HTTPS): the authority is validated with the
  provider's `UrlPolicy` (scheme `https`, ports, host rules), the name is
  resolved by the proxy, every address must pass `check_destination` with
  the server's network rules, and only a checked address is connected to.
  TLS stays end to end, so the tool still verifies certificates.
- Plain HTTP in absolute form (`GET`, `HEAD`, `POST` only) is checked the
  same way and sent upstream in origin form with the validated `Host`,
  without proxy and hop-by-hop headers, with `Connection: close`. Other
  methods are refused (405); origin-form and `https://` targets are not
  proxy requests (400).
- Refusals answer with a status code and an `X-Framehall-Refusal` header
  carrying the reason (`address_not_allowed`, `port_not_allowed`, ...), and
  are logged with that reason only, never with the host or URL.
- Limits: 16 KiB request head, 100 header lines, 10 s to send the head,
  10 s to connect, 60 s without traffic closes a connection, 32 connections
  at a time. Connection attempts go to each checked address in turn.

```python
async with EgressProxy(provider.url_policy) as proxy:
    run_tool(proxy=proxy.url)   # every connection of the tool is checked
```

**Egress gateway** (`gateway.py`, security review DL-2). The in-process
checks above protect against what FRAMEHALL asks for, not against a
compromised parser (yt-dlp, deno, FFmpeg). So the `downloader` container
has no route out: it sits on an internal network shared only with the
gateway, a service of its own that is the downloader's only way to the
internet.

- The gateway is `EgressProxy` listening on its internal network, without
  a password (it holds no secrets, mounts nothing and has no database), and
  serving only the client networks given with `--clients`. Other peers are
  disconnected at once, before anything is read, and hold none of the
  clients' connection slots (review GW-1; logged as `client_not_allowed`).
  `0.0.0.0/0` and `::/0` are refused as client networks.
- It resolves every name itself and connects only to public addresses on
  ports 80 and 443 (`gateway_policy`): loopback, private, link-local,
  shared (CGNAT), multicast, unique local, reserved and documentation
  ranges are refused, as is every IPv4-mapped IPv6 address, the gateway's
  own addresses, the networks it is attached to and its routers (the
  Docker gateway is the host; `gateway_rules` reads them from `/proc/net`).
- In the downloader, `FRAMEHALL_SOURCES_EGRESS_GATEWAY=host:port` sets
  `egress_gateway` in the provider context. The loopback `EgressProxy` of
  each yt-dlp call checks the URL against the provider's policy and then
  opens a `CONNECT host:port` tunnel through the gateway (`upstream`)
  instead of resolving the name; the gateway's refusal reason is passed on
  to the tool. `SafeHttpClient` uses the gateway as its proxy (above), and
  `ProviderRegistry.accept_url` skips its DNS check.
- Health check: `python -m framehall.sources.gateway --check` asks
  `GET /healthz` over loopback; only the gateway answers it, two such
  checks at a time from outside the client networks.
- Logs name the refusal reason, never the host or URL. Up to 128
  connections at a time (`--max-connections`).

```sh
python -m framehall.sources.gateway --listen 0.0.0.0:3128 --clients 172.30.10.0/24
python -m framehall.sources.gateway --check     # container health check
```

Local-network destinations (`allow_local_network` of direct URLs and
MediathekView) cannot be reached through the gateway; with the gateway in
place they work only from Core, not in download jobs.

**Direct URL** (`direct-url`, `providers/direct_url.py`): single video or
audio files on any public web server.

- Accepts `https` and `http` on ports 80 and 443; the administrator can add
  ports (`extra_ports`) and allow the listed local networks
  (`allow_local_network`, then on 80, 443 and the listed local ports only).
  It is registered last because it accepts any URL that is otherwise valid.
- `resolve_item` sends `HEAD` (or a one-byte range request where `HEAD` is
  refused) and builds the item from `Content-Type`, `Content-Length`,
  `Last-Modified` and `Content-Disposition`. Web pages and streaming
  manifests (HLS, DASH) are refused as `not_media`; files larger than
  `max_file_size_mib` (default 50 GiB) as `too_large`.
- Downloads need a recorded rights basis (`rights_holder` or
  `written_permission`), see [PROVIDERS.md](PROVIDERS.md).
- `download(url, directory, filename, progress=)` uses the shared transfer
  code (`transfer.py`, also used by other file providers):
  - Data goes to `<name>.part`; the server's validator (strong `ETag`, else
    `Last-Modified`) is kept in `<name>.part.validator`. A later attempt
    resumes with `Range` and `If-Range`, so a file that changed on the server
    starts over instead of being spliced; without a validator it starts over.
    A server that ignores the range restarts the file, a wrong range answer
    resets it, and an already complete partial file is published.
  - Requests ask for `Accept-Encoding: identity`; a content-encoded body is
    refused, because byte offsets must refer to the file itself.
  - The size limit also holds without `Content-Length`.
  - Partial and validator files are opened without following symbolic links
    and without blocking, and must be regular files with one link (no FIFO,
    no planted link to another file).
  - The finished file is published with a hard link (rename where links are
    unsupported) and never replaces an existing file. File names pass
    `safe_filename` (no directory parts, no control or format characters,
    at most 255 bytes, extension kept).

**Local directory** (`local-directory`, `providers/local_directory.py`):
media files on the server or on mounted shares (NAS).

- The administrator configures named roots (`roots: {"movies":
  "/srv/media/incoming"}`). Locations are `<root>/<relative path>`; items
  carry `local:<root>/<path>` locators, which are never links. It takes no
  URLs.
- System directories (`/`, `/etc`, `/proc`, `/usr`, ...) are never roots,
  nor anything that is, contains or lies inside the directories the registry
  protects (`protected_paths`: the configuration, data and database
  directories).
- Paths are checked twice: as text (no absolute paths, `..`, NUL or control
  characters, at most 4096 bytes) and after resolving symbolic links, which
  must stay inside the root. Links that lead outside a root and special
  files (devices, sockets, FIFOs) are skipped in listings and refused when
  named. Hidden files are skipped unless configured.
- Listings are recursive (`max_depth`, default 8), capped at `max_entries`
  (default 10,000, marked `truncated`), sorted, and paged with an opaque
  cursor. Files are only read, never changed, moved or deleted.
- Downloads are permitted as the administrator's own storage
  (`own_storage`); the media library imports the file in place.

**MediathekView** (`mediathekview`, `providers/mediathekview/`): search in
the German-language public broadcaster media libraries through the
MediathekView film list or MediathekViewWeb, and private copies after the
administrator's confirmation. Details: [MEDIATHEKVIEW.md](MEDIATHEKVIEW.md).

**YouTube** (`youtube`, `providers/youtube/`): videos, playlists and
channel tabs through yt-dlp as a library, every call through its own
`EgressProxy`; disabled by default, downloads only with a recorded rights
basis. yt-dlp's socket helper, proxy handler and external downloaders are
patched so that no connection leaves outside the proxy (the standard
library's `NO_PROXY` exceptions included). No title or other text reaches
yt-dlp's output template, which yt-dlp expands with environment variables:
files are staged as `download.<ext>` and moved to their safe name by
FRAMEHALL. Details: [YOUTUBE.md](YOUTUBE.md).

## 8. Limitations

- Provider state is stored in `source_providers`
  (`PostgresProviderStateStore`), as plain JSON. A provider with secret
  settings cannot be stored there (`secret_storage_unavailable`) until
  secret fields are encrypted at rest with a key outside the database
  (security review finding 3); that needs a cryptography dependency and an
  ADR.
- yt-dlp opens its own connections, so `check_destination` does not cover
  them; the YouTube provider sends all of its traffic through `EgressProxy`
  and refuses external downloaders, so FFmpeg never reads URLs
  ([YOUTUBE.md](YOUTUBE.md) section 3). The proxy checks connections, not
  what the tool does with the data. yt-dlp runs inside the Core process;
  a separate tool process in a network whose only route is the proxy is a
  later hardening step (security review E-2).
- Network facts (own addresses, attached networks) are detected when the
  registry is built: for every download attempt in the worker, once at
  start elsewhere. Inside a Docker bridge network the host's own LAN address is not
  visible, so the installer should pass it as a deny list entry, and the
  settings should suggest listing single hosts rather than the whole LAN.
- Downloads run as jobs in the `downloader` container
  ([DOWNLOADS.md](DOWNLOADS.md)). Before a release enables them, the
  downloader gets its own database role (DL-1) and reaches the internet
  only through the egress gateway (DL-2, section 7), which DevOps runs as
  a service of its own. Provider caches (the
  MediathekView index) live in files under `state_directory`, not in
  PostgreSQL.
- Paths are checked before they are opened, and a directory on a share
  others can write to can be swapped in between. Local source files are
  therefore opened only through `open_inside` (`paths.py`), which checks the
  opened descriptor again (regular file, same device and inode, still inside
  the root; [DOWNLOADS.md](DOWNLOADS.md) section 7).
- The administrator settings in `NetworkRules` (local networks, hosts,
  ports, deny list) are constructor arguments for now; they become server
  settings with WP-B7. Until then nothing is listed, so local-scope
  providers reach no private address.
- Rights bases are an input to `decide_download`. The API records them per
  download (who, when; [API.md](API.md)); per source with subscriptions
  (WP-S6).
