# YouTube provider (yt-dlp)

Status: **implemented and tested, 2026-12-08 (WP-S3).** Code:
`core/src/framehall/sources/providers/youtube/`; tests:
`core/tests/sources/test_youtube_*.py`. Legal background and decisions:
[PROVIDERS.md](PROVIDERS.md) section 3; interface:
[PROVIDER_INTERFACE.md](PROVIDER_INTERFACE.md).

## 1. What it does

| Capability | Behaviour |
| --- | --- |
| `resolve_item` | A video from `youtube.com/watch?v=`, `youtu.be/`, `/shorts/`, `/live/`, `youtube-nocookie.com/embed/` |
| `list_playlist` | `youtube.com/playlist?list=`, paged (`page_size`, default 50) |
| `list_channel` | `/channel/UC...`, `/@handle`, `/c/...`, `/user/...`; the `videos` tab unless `shorts` or `streams` is named |
| `monitor` | Listings with stable video ids; subscriptions come with WP-S6 |
| `list_formats`, `subtitles` | Formats without storyboards or DRM; uploaded subtitles and automatic captions in the video's own language (not the ~100 automatic translations) |
| `external_link` | `https://www.youtube.com/watch?v=<id>` |
| `download` | Only with a rights basis recorded for the source |

Decisions from PROVIDERS.md section 3, as implemented:

- **Disabled by default.** Enabling it is the administrator's choice; the
  provider status carries YouTube's terms URL and the limitations for the
  settings screen (`GET /api/v1/sources/providers`, [API.md](API.md)).
- **Downloads only with a rights basis** (`rights_holder`: "I am the
  uploader", `written_permission`). The download rules accept no open
  licence: YouTube names its Creative Commons option in words, which is
  shown but never mapped to an SPDX id (Q1, Q2 open).
- DRM, unavailability (private, members-only, sign-in required) and
  premieres come first in the decision (PROVIDER_INTERFACE.md section 3).
  Live streams and premieres are not downloaded.
- No cookies, no logins, no age-gate or geo bypass. Such videos are
  reported as unavailable with a reason code (`ItemUnavailableError`:
  `private`, `members_only`, `age_restricted`, `sign_in_required`,
  `geo_blocked`, `removed`, `not_yet_available`, `unsupported`).

## 2. Links

`links.py` recognises the link forms above and rebuilds them from
validated ids (video id: 11 characters `[A-Za-z0-9_-]`; playlist ids with a
known prefix; channel ids `UC` plus 22 characters; handles `@` plus 3 to 30
characters). yt-dlp only ever receives these canonical URLs, never the text
a user submitted: tracking parameters, `redirect` links and lookalike hosts
are not passed on.

## 3. How yt-dlp is run

yt-dlp 2026.12.6 and yt-dlp-ejs 0.9.0 are pinned runtime dependencies of
Core (both Unlicense; yt-dlp-ejs also bundles MIT and ISC code). yt-dlp runs
as a library in a worker thread; every call gets its own egress proxy
(PROVIDER_INTERFACE.md section 7). The settings implement the conditions of
the security reviews (finding 2, R8 and the egress proxy review):

1. **All traffic through the proxy.** `proxy` is the `EgressProxy` URL.
   The proxy's policy is the provider's URL policy from the registry
   (server network rules included), narrowed to HTTPS on port 443 and to
   YouTube's and Google's hosts (`youtube.com`, `youtu.be`,
   `youtube-nocookie.com`, `googlevideo.com`, `ytimg.com`, `ggpht.com`,
   `googleapis.com`, `googleusercontent.com`, `google.com`). In the
   `downloader` the proxy does not resolve names: it sends every checked
   connection through the egress gateway (DL-2, PROVIDER_INTERFACE.md
   section 7), which resolves them and allows only public addresses.
2. **No way around the proxy.** yt-dlp's socket helper is limited to the
   proxy of the current call and refuses any other address before a DNS
   lookup; only the built-in `urllib` and `websockets` request handlers are
   used; the standard library's `NO_PROXY` exceptions (which would send
   `localhost` or internal names directly) do not apply.
3. **Native downloaders only.** Format selection allows only `https`,
   `m3u8_native` and `http_dash_segments`; yt-dlp's own HTTP, HLS and DASH
   downloaders are the only ones allowed, and external downloaders (FFmpeg,
   aria2c, curl, ...) are refused process-wide, also where yt-dlp would fall
   back to FFmpeg on its own. FFmpeg is used only to merge the downloaded
   local video and audio files.
4. **Nothing extends it.** Only the `youtube`, `youtube:tab` and
   `youtube:playlist` extractors are loaded (no generic extractor), plugin
   directories are disabled, remote JavaScript components are never fetched,
   no file URLs.
5. **No message logging.** yt-dlp's messages (which in debug output include
   the proxy URL and its password) are classified for error codes and never
   logged; there is no verbose mode.
6. **JavaScript challenges** run in deno, which yt-dlp starts without
   network or file permissions (`--no-remote`, no `--allow-*`).
7. **No text in yt-dlp's templates** (security review Y-1). yt-dlp expands
   environment variables (`$VAR`, `${VAR}`) and `~` in its output template
   and paths, so a title such as `Clip ${DATABASE_URL}` would otherwise put
   a secret into a file name or write outside the download directory. yt-dlp
   therefore writes `download.<ext>` into a staging directory
   `framehall-<hex>` inside the destination (the same name for every attempt
   of a video, so partial files are resumed); FRAMEHALL then moves the
   finished file to its safe name with a hard link that never replaces an
   existing file or link, and removes the staging directory. Destination
   and cache paths containing `$` or starting with `~` are refused.
8. **Programs come from server configuration** (Y-2): the deno and FFmpeg
   executables are `ProviderContext.tools` (`ToolPaths`), set by the server,
   never provider settings that an administrator account or the API could
   change. FFmpeg's merger runs with `-protocol_whitelist file` before
   every input (Y-3), so it opens local files only.

Downloads: format `bv*[height<=?H]+ba` with the protocol and DRM filters,
falling back to the best single file (`max_height`, default 1080); merged
into MKV or MP4 when FFmpeg is present, otherwise single files only. The
size limit (`max_file_size_mib`) holds for single files and fragmented
streams. Partial files are resumed; an existing finished file of the same
name is never reused or replaced. File names are `<title> [<id>].<ext>`,
made safe and at most 200 bytes before the extension.

## 4. Configuration

| Setting | Default | Meaning |
| --- | --- | --- |
| `page_size` | 50 | Entries per playlist or channel page (1 to 200) |
| `max_height` | 1080 | Highest resolution to download |
| `max_file_size_mib` | 51200 | Size limit per download |

deno and FFmpeg are not provider settings: the server passes their paths as
`ToolPaths` (from its own configuration); without one, `deno` and `ffmpeg`
are looked up on the server's `PATH`.

The self-test reports the yt-dlp version, whether deno and FFmpeg were
found, and that the egress proxy starts. It does not contact YouTube.

## 5. Tests

- `test_youtube_runner.py` runs **real yt-dlp** with fixture extractors
  through the real egress proxy. The connector that stands in for the
  internet records every address the proxy connects to. Extractors that try
  cloud metadata (`169.254.169.254`, by name and address), loopback,
  `host.docker.internal`, a private LAN address, the attached Docker
  network, a name with mixed public and loopback records, a non-standard
  port and an internal HTTPS host are all refused, with the connector never
  called; also with `NO_PROXY` listing those hosts. Further tests cover a
  download through the proxy, the size limit, refused RTMP and FFmpeg-only
  formats, disabled external downloaders, plugins and request handlers,
  that nothing is logged, and the provider's format selection with
  yt-dlp's own selector. For Y-1: names with `${VAR}`, `$VAR`, `$$`, `%`
  and `~` stay literal with the variables set, a directory-valued variable
  writes nothing elsewhere (also when the run fails), destinations with
  `$` are refused, an existing file or planted link is never replaced, and
  separate video and audio are merged by real FFmpeg in the staging
  directory. For Y-3: the merger's input arguments.
- `test_youtube_mapping.py` covers link parsing (including lookalike hosts
  and redirect links) and the mapping of info dictionaries shaped like
  yt-dlp's output: text cleaning, unsafe thumbnail links, availability,
  premieres, DRM, formats, subtitles and listings.
- `test_youtube_provider.py` covers routing, paging and cursors,
  permissions (no download without a rights basis; DRM, unavailability and
  premieres before the rights basis), live streams, existing files, invalid
  ids and configuration.

The fixture info dictionaries are written by hand in yt-dlp's format,
because the development environment cannot reach YouTube. A recording from
a real installation can replace them later.

## 6. Limitations

- The staging directory `framehall-<hex>` lives in the destination while a
  download runs or waits for its next attempt; library scans should skip
  it. `discard_partial` removes it when a download is abandoned; the
  download manager runs at most one download per video and destination,
  because both would share it (WP-S5, [DOWNLOADS.md](DOWNLOADS.md)).
- YouTube changes often and blocks some server addresses ("sign in to
  confirm you are not a bot"); yt-dlp must be updated regularly (pinned
  version, update path in PROVIDERS.md section 9) and such videos are
  reported as `sign_in_required`.
- deno must be installed in the Core image for most formats (DevOps);
  FFmpeg for merging.
- Thumbnails and subtitles are listed, not fetched; fetching them later
  goes through `SafeHttpClient`.
- Download jobs, queueing, retries and a time limit per job come with the
  download manager (WP-S5); the API records the rights basis per download
  ([API.md](API.md)), per source with subscriptions (WP-S6).
- The patches to yt-dlp (socket helper, proxy handler, external
  downloaders) depend on yt-dlp internals; the runner tests fail if an
  update changes them, so updates are checked by CI before they land.
