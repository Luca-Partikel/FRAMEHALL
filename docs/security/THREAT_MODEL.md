# FRAMEHALL threat model

- Work package: WP-SEC1 ([TASKS.md](../TASKS.md) §4.6)
- Owner: Security workstream
- Version: 6, 2026-12-08 (after the worker roles: the rows in §10.4
  checked against `main` at 50cab674; the rows in §10.3 against 17b29639
  after the first release PR; the download path as checked for version 4
  against 5331113, §10.2; every other status as checked for version 3
  against 0b2b4c4, §10.1)
- Scope: the target architecture in [ARCHITECTURE.md](../ARCHITECTURE.md) and
  the ADRs, plus a review of the code on `main` at the time of writing (the
  Core skeleton: settings, logging, errors, health, system info, database
  layer, CLI, CI workflows).

Many components described here exist now; the statuses say which controls
are on `main` and §10 lists the evidence. Planned rows describe parts that do
not exist yet. The model states what can go wrong, how bad it would be, which control prevents it
and which work package owns that control. The authentication, session and
authorisation controls are specified in detail in
[AUTH_REQUIREMENTS.md](AUTH_REQUIREMENTS.md).

## 1. Method

- **STRIDE per component.** Each component in §5 is analysed for Spoofing,
  Tampering, Repudiation, Information disclosure, Denial of service and
  Elevation of privilege. Only threats that are plausible for FRAMEHALL are
  listed.
- **Rating.** Likelihood (L, M, H) and impact (L, M, H) give the risk:

  | Likelihood \ Impact | Low | Medium | High |
  | --- | --- | --- | --- |
  | **High** | Medium | High | Critical |
  | **Medium** | Low | Medium | High |
  | **Low** | Low | Low | Medium |

  Ratings are **inherent**: they describe the risk if the listed mitigation
  were missing, because most mitigations are not implemented yet. The Status
  column says what exists today.
- **Status values:** `planned` (mitigation assigned, not built), `partial`
  (some of it exists), `implemented` (exists and is tested), `accepted`
  (risk accepted, reason given), `open` (needs a decision, see §7).
- **Owner.** Work package ids from [TASKS.md](../TASKS.md) (`B2`, `M4`,
  `SEC3`, ...) or proposed in §9. Ranges in TASKS.md are numbered in the
  order of their description: B9 libraries and storage roots, B10 scan and
  import, B11 metadata providers, B12 artwork cache, B13 collections and
  search, B14 duplicates; M6 analysis in import, M7 streaming endpoints, M8
  transcode sessions, M9 subtitle extraction; A1 is the first Apple work
  package. **Every High and Critical risk names at least one owner work
  package.** `core/tests/security/test_threat_model.py` checks this, the risk
  arithmetic, the id format and the summary register in §8.

## 2. System, objectives and assumptions

### 2.1 Deployment assumptions

- One household or small group runs one server: Debian, Docker Compose,
  `framehall-core`, `framehall-worker`, PostgreSQL, Valkey and optionally
  Caddy ([ADR-0003](../adr/0003-service-topology.md),
  [ADR-0014](../adr/0014-deployment.md)).
- Servers are often reachable from the internet (port forwarding, own
  domain, tunnels) so that phones and TVs work away from home. FRAMEHALL is
  designed for that case; a LAN-only installation is the easier case.
- HTTPS is the default for every installation, including LAN-only ones;
  plain HTTP is an explicit, warned opt-in
  ([ADR-0015](../adr/0015-https-by-default.md), decision D-1).
- Docker Engine 28.0 or later. FRAMEHALL's internal networks use gateway
  mode `isolated` (CONT-08); install, update and repair refuse older
  engines.
- The host operating system, the Docker daemon and everyone with host root or
  membership of the `docker` group are trusted and out of FRAMEHALL's control.
- Everyone who can write into a library folder is trusted for the content of
  that library: FRAMEHALL cannot tell a renamed file from a real one (FILE-07).
  Age ratings from files can only make content stricter.

### 2.2 Security objectives

| Id | Objective |
| --- | --- |
| O1 | Only authenticated users reach anything except the documented public endpoints. |
| O2 | Users see and change only what their role and active profile allow; child restrictions hold on the server for every way content is reached. |
| O3 | A FRAMEHALL administrator cannot gain code execution on the host or in a container through the web interface or API. Installing a plugin is the single, explicit exception. |
| O4 | Untrusted input (media files, subtitles, URLs, provider responses, metadata, uploads) cannot read or write outside its intended directories, reach internal services or execute code. |
| O5 | Original media files are never modified or deleted without explicit user authorisation. |
| O6 | Secrets (passwords, PINs, tokens, provider credentials, database credentials) are never stored or transmitted in clear where avoidable, and never appear in logs, URLs, API responses or backups in clear. |
| O7 | FRAMEHALL works without contacting a central service; data leaves the server only through providers an administrator enabled. |
| O8 | Released images, installers and plugins are traceable to reviewed source. |

### 2.3 Assets

| Id | Asset | Main concern |
| --- | --- | --- |
| AS1 | Account credentials: password hashes, PIN hashes | Confidentiality |
| AS2 | Session secrets: access, refresh, CSRF, setup and playback tokens | Confidentiality, integrity |
| AS3 | Original media files, including personal videos | Integrity, availability, confidentiality |
| AS4 | Personal data: viewing history, watchlists, profiles (including children), devices, IP addresses | Confidentiality |
| AS5 | Server configuration and secrets: database and Valkey credentials, provider API keys and cookies | Confidentiality |
| AS6 | The host and containers: compute, filesystem, position inside the home network | Integrity |
| AS7 | Derived data: metadata, artwork cache, transcodes, extracted subtitles | Integrity, availability |
| AS8 | Audit log | Integrity |
| AS9 | Backups | Confidentiality, integrity |
| AS10 | Source repository, CI and release artefacts | Integrity |
| AS11 | Service availability: streaming, jobs, downloads | Availability |

### 2.4 Threat actors

| Id | Actor | Typical goal |
| --- | --- | --- |
| TA1 | Anonymous internet attacker, including automated scanners and credential stuffing | Account takeover, host foothold, data theft |
| TA2 | Attacker on the local network (guest Wi-Fi, compromised IoT device) | Sniffing, access to internal services |
| TA3 | Authenticated household member with a lower role, including a child | Reach content or settings above their role or age rating |
| TA4 | Holder of a lost or stolen client device | Use the stored session, read offline media |
| TA5 | Author of malicious content: media files, subtitles, playlists, remote pages, provider responses, metadata | Code execution, file disclosure, SSRF, XSS |
| TA6 | Malicious or compromised plugin author | Code execution inside Core |
| TA7 | Supply-chain attacker: dependency, base image, CI action, build or release channel | Code execution on every installation |
| TA8 | FRAMEHALL administrator going beyond the role | Host access (O3), other users' private data |

Out of scope: attackers with host root or `docker` group access, physical
attacks on the server, compromise of the operator's own workstation, and the
legal question of which downloads are permitted (handled by the Source
Manager research, [ADR-0010](../adr/0010-source-manager.md)).

## 3. Trust boundaries and data flows

```mermaid
flowchart LR
  subgraph TB1[TB1 Internet and LAN - untrusted]
    Browser[Studio in a browser]
    Apple[iOS, iPadOS, tvOS apps]
  end
  subgraph Host[Server host - operator trusted]
    subgraph TB2[TB2 Web tier]
      Caddy[Caddy, optional]
      Core[framehall-core\nREST, WebSocket, streaming]
    end
    subgraph TB3[TB3 Worker and untrusted-input processing]
      Worker[framehall-worker]
      Downloader[downloader\nsources queue, yt-dlp, deno]
      Gateway[egress gateway]
      Tools[FFmpeg, FFprobe, yt-dlp]
      Plugins[Plugins, Phase 9]
    end
    subgraph TB4[TB4 Data services - internal network only]
      PG[(PostgreSQL)]
      VK[(Valkey)]
    end
    subgraph TB5[TB5 Filesystem]
      Media[(Media roots, read-only)]
      Data[(config, downloads, transcode,\nmetadata, backups, logs)]
    end
  end
  Ext[TB6 External providers\nmetadata, YouTube, broadcasters, URLs]
  Installer[TB7 Installer, runs as root]
  Supply[TB8 Supply chain\nPyPI, npm, images, CI actions]

  Browser & Apple -->|HTTPS or LAN HTTP\ncookies or bearer tokens| Caddy --> Core
  Core --> PG & VK & Media & Data
  Worker --> PG & VK & Media & Data
  Worker -->|argument lists, timeouts| Tools
  Tools -->|reads untrusted files| Media
  Worker -.->|outbound HTTP| Ext
  Downloader -->|own role and Valkey user| PG & VK
  Downloader -->|import root only| Media
  Downloader -->|only route out| Gateway -.->|public addresses,\nports 80 and 443| Ext
  Core -.->|outbound HTTP| Ext
  Plugins -.-> Core
  Installer -->|writes Compose, secrets, config| Host
  Supply -.->|packages, images, releases| Host
```

| Boundary | What crosses it | Controls at the boundary |
| --- | --- | --- |
| TB1 Clients to web tier | Credentials, tokens, API requests, uploads, WebSocket messages, range and HLS requests | TLS (when configured), authentication on every request, CSRF for cookies, rate limits, input validation, request size limits |
| TB2 Web tier internals | Authenticated requests to services | Permission dependencies, object-level checks, content restriction helper |
| TB3 Worker to subprocesses | Paths and URLs from the library and users, media bytes | Argument lists, protocol and format allowlists, timeouts, resource limits, non-root, minimal mounts (SEC6) |
| TB4 Core/worker to data services | SQL, cache keys, pub/sub messages | Internal Docker network only, credentials, bound parameters, no authority stored in Valkey; each job process connects as its own database role with row-level security and as its own Valkey user that may not use the event bus, and announces changes only as id-only hints that Core checks and resolves from the rows (CONT-06, CONT-07, WS-04) |
| TB5 Processes to filesystem | Reads of media, writes of derived data | Path containment in configured roots, read-only media mounts, sanitised file names |
| TB6 Server to external providers | Outbound requests, responses, downloaded files | URL policy against SSRF, HTTPS verification, response validation, size limits |
| TB7 Installer to host | Root operations, generated secrets, firewall and proxy changes | Signed releases, plan review, no silent overwrite, 0600 secrets |
| TB8 Supply chain to repository and releases | Dependencies, actions, base images, release artefacts | Lock files with hashes, pinned action SHAs, audits, signing (SEC2, SEC8) |
| TB9 Plugins to Core | Plugin code and its calls | Isolation and permission model (SEC7) |
| TB10 Downloader to the rest of the server | Job rows, results, progress and error text it writes; files in the import root; outbound connections of yt-dlp and deno | Own database role with row-level security and column grants, own Valkey user without the event bus, own internal networks, egress only through the gateway; Core treats what it writes as untrusted (CONT-07, CONT-08, FILE-08, SRC-07) |

## 4. Cross-cutting controls

These controls apply to every component; the tables in §5 refer to them.

1. **Deny by default.** `/api/v1` requires authentication except an explicit
   list of public endpoints; every endpoint declares a permission
   ([AUTH_REQUIREMENTS.md](AUTH_REQUIREMENTS.md) AZ-1, AZ-2).
2. **Server-side authorisation only.** Role, active profile and content
   restrictions are evaluated in Core for every request, never in clients.
3. **One path helper.** All filesystem access derived from data (library
   scans, streaming, artwork, subtitles, downloads, restores) goes through one
   shared helper that resolves the real path and enforces containment in a
   configured root. One implementation, owned by Backend, reviewed by
   Security; the CTO decides its module location.
4. **One outbound URL policy.** All server-initiated HTTP (metadata, artwork,
   sources) goes through one client that enforces the SSRF policy in SRC-01;
   tools that open their own connections (yt-dlp, FFmpeg) are covered by the
   egress controls of SEC6.
5. **Subprocesses** are started with argument lists, never a shell, with
   timeouts and resource limits ([ADR-0009](../adr/0009-media-engine.md)).
6. **Secrets** come from files (`*_FILE`) or generated files with mode 0600,
   are redacted from logs, never returned by the API after being set, and
   never placed in URLs.
7. **Errors** are RFC 9457 problem details without internal details
   ([ADR-0007](../adr/0007-api-conventions.md)).
8. **Audit events** for authentication, administration and security
   settings ([AUTH_REQUIREMENTS.md](AUTH_REQUIREMENTS.md) AU-1).
9. **Least privilege for containers**: non-root, no Docker socket, dropped
   capabilities, read-only root filesystem where possible, media mounted
   read-only ([ADR-0014](../adr/0014-deployment.md)).

## 5. STRIDE analysis per component

### 5.1 REST API (`framehall-core`, `/api/v1`)

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| API-01 | E | An endpoint is added without an authorisation dependency and is reachable anonymously or by any role (broken access control). | M/H | High | Router-level authentication for all of `/api/v1` with an explicit public list; every route declares a permission; a route inventory test fails on any route that is neither public-listed nor permission-checked. | B3, SEC3 | partial |
| API-02 | T | Mass assignment: request models accept fields the caller may not set (`role`, owner ids, `is_child`, `max_age_rating`, `disabled`). | M/H | High | Separate input and output models per operation with `extra="forbid"`; privileged fields only on dedicated admin endpoints; tests that send forbidden fields. | B3, B4, SEC3 | partial |
| API-03 | I | Insecure direct object references: ids of sessions, profiles, progress entries, downloads or playback sessions belonging to other users are accepted. UUIDv7 ids are time-ordered and appear in URLs, so they are not secrets. | M/H | High | Every service query is scoped to the caller (owner or visibility rule); other users' objects answer 404; IDOR tests per resource type. | B3, B4, SEC3 | implemented |
| API-04 | D | Unbounded request bodies, page sizes, expensive filters or slow clients exhaust memory and workers. | M/M | Medium | Request size limits (small default for JSON, explicit limits for uploads), `limit` capped at 200 (ADR-0007), server timeouts, rate limits on expensive endpoints. | SEC4 | planned |
| API-05 | I | Error responses leak stack traces, SQL, file paths or exception messages. | L/M | Low | Problem-details handlers return generic messages; unexpected errors are logged with the request id only. | Foundation | implemented |
| API-06 | S | Spoofed `X-Forwarded-For` bypasses per-IP rate limits and falsifies audit records when forwarded headers are trusted too broadly (finding F-04). | M/M | Medium | Forwarded headers trusted only from configured proxies; the setting is validated as addresses or networks and `*` is refused in production; one client-IP function used by Uvicorn, rate limiting and audit. | B2, SEC4 | implemented |
| API-07 | I | Another web origin reads the API with the user's cookies through a permissive CORS configuration. | L/H | Medium | Studio is same-origin; no CORS headers by default; additional origins only as an explicit list, never a reflected origin with credentials; tests. | SEC4 | implemented |
| API-08 | I | Fingerprinting: `/api/v1/system/info`, `/health/ready` and the OpenAPI document reveal version and dependency state without authentication. | H/L | Medium | Needed for client discovery and orchestration; keep installations updated; API docs off by default in production (F-01). | B7, B8 | accepted |

### 5.2 Authentication and sessions

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AUTH-01 | S | Credential stuffing and password guessing against an internet-exposed login. | H/H | Critical | Per-account progressive delays and per-IP limits, generic errors, Argon2id, minimum length and a common-password blocklist, audit of failure bursts (AUTH_REQUIREMENTS PW, RL). | B2, SEC3 | partial |
| AUTH-02 | E | Server takeover before setup: whoever reaches a fresh server first creates the SUPERADMIN. | M/H | High | One-time 256-bit setup token from `<config>/setup-token` (0600), consumed atomically, limited validity, rate-limited; setup endpoints disabled once a SUPERADMIN exists; no default credentials (AUTH_REQUIREMENTS SU). | B2, SEC3 | implemented |
| AUTH-03 | I | The setup token leaks through container logs or log shipping before the owner completes setup. | M/H | High | Log the token file path and the setup URL, not the token (installer reads the file); token invalid after use and after 24 hours. Changes ADR-0006, see D-3. | B2, I6 | partial |
| AUTH-04 | S | A stolen access or refresh token (XSS, device theft, logs, proxy logs, URLs) is used to impersonate the user. | M/H | High | Opaque tokens stored as hashes, 15-minute access tokens, refresh rotation with reuse detection that revokes the session family, tokens never in URLs, `HttpOnly` cookies, session list with revoke, revocation on password change (AUTH_REQUIREMENTS SE). | B2, B6, SEC3 | implemented |
| AUTH-05 | T | Cross-site request forgery against cookie-authenticated Studio requests. | M/H | High | `SameSite=Strict`, per-session CSRF token in a request header on unsafe methods, `Origin` and `Sec-Fetch-Site` checks; bearer-authenticated requests ignore cookies (AUTH_REQUIREMENTS BR-2, BR-3). | B2, F3, SEC3 | implemented |
| AUTH-06 | I | Plain HTTP on the LAN: passwords and tokens cross the network in clear, and browsers do not store `Secure` cookies for `http://<lan address>`, so the ADR-0006 cookie design cannot work there. | M/H | High | HTTPS by default, including an installer-managed certificate for LAN use; `Secure` cookies in production and `https_required` for browser logins over plain HTTP; plain HTTP only as an explicit, warned opt-in (ADR-0015). | B2, I6, SEC4 | partial |
| AUTH-07 | I | Account enumeration through login, setup or user-name responses and timing. | M/L | Low | Identical responses for unknown user and wrong password, dummy hash verification for unknown users. | B2 | implemented |
| AUTH-08 | D | Parallel logins with Argon2id (64 MiB each) exhaust memory or CPU on small servers. | M/M | Medium | Rate limits before hashing, hashing in a bounded thread pool, password length cap (AUTH_REQUIREMENTS PW-2, PW-3). | B2 | implemented |
| AUTH-09 | E | Brute force of a 4-digit profile PIN lets a child select an adult profile. | M/M | Medium | PIN attempt limits with lockout per profile (10 failures, then the account password), peppered hashes, trivial PINs refused (PIN-4), child accounts can never select non-child profiles (AUTH_REQUIREMENTS PIN, RL-4). | B4, SEC3 | implemented |
| AUTH-10 | R | Security-relevant actions cannot be traced afterwards. | M/M | Medium | `audit_events` for authentication, administration and security settings, with actor, session and client IP (AUTH_REQUIREMENTS AU-1). | B1, B7 | implemented |
| AUTH-11 | D | The only SUPERADMIN forgets the password and operators resort to editing the database by hand. | M/M | Medium | Host-side recovery command that requires a shell on the server, audited (AUTH_REQUIREMENTS PW-8). | B3 | implemented |

### 5.3 Authorisation, roles, profiles and child restrictions

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AUTHZ-01 | E | Vertical privilege escalation: a USER or ADMIN performs SUPERADMIN-only actions, or an ADMIN grants itself or others a higher role. | M/H | High | Fixed permission set per role, checked by dependencies; nobody grants a role above their own; last-SUPERADMIN protection; endpoint × role matrix test. | B3, SEC3 | implemented |
| AUTHZ-02 | E | Child restriction bypass: content above `max_age_rating` is reachable through search, collections, artwork, details, streaming URLs, events, continue watching or offline downloads. | M/H | High | One content-visibility helper used by every content query, streaming endpoint and event audience filter; unrated content hidden from child profiles by default; tests per surface. Automatic metadata matches give an unrated item the provider's certification, so a wrong match can make an adult title visible to child profiles; uncertain matches wait for an administrator (MA-4). | B4, B13, M7, B6, SEC3 | implemented |
| AUTHZ-03 | E | The active profile is taken from the request instead of the session, so a client switches to a PIN-protected profile without the PIN. | M/H | High | Active profile stored on the session; profile ids in requests are never used for authorisation; tests. | B4, SEC3 | implemented |
| AUTHZ-04 | I | Household privacy: users or admins see other users' watch history, profiles or sessions beyond what account management needs. | M/M | Medium | Per-user scoping; admin views limited to account management; admin capabilities documented. Decision D-6. | B3, B4 | open |
| AUTHZ-05 | E | Disabled or demoted users keep access through existing sessions or open WebSockets. | M/M | Medium | Role and disabled flag read per request with the session; disabling revokes sessions; `session.revoked` closes sockets. | B3, B6 | implemented |

### 5.4 WebSocket events (`/api/v1/events`)

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| WS-01 | S | Cross-site WebSocket hijacking, or a weak workaround because Studio cannot read its `HttpOnly` access token to send it as the first message (ADR-0007). | M/M | Medium | One-time, short-lived socket ticket obtained over an authenticated REST call and sent as the first message; `Origin` check for browser connections. Decision D-2, implemented. | B6, SEC3 | implemented |
| WS-02 | I | Events reach the wrong audience: other users' progress, admin events, or titles a child profile may not see. | M/M | Medium | Audience computed on the server per event from user, role and profile restrictions; tests. | B6, SEC3 | implemented |
| WS-03 | D | Connection floods, unauthenticated idle sockets or slow consumers exhaust memory. | M/M | Medium | Authentication deadline for the first message, per-user connection cap, bounded send queues, message size limit. | B6 | implemented |
| WS-04 | T | A job process compromised by hostile input publishes events itself: a bus message names its own audience and every socket believes it, so the process could show forged text to every user or send a child profile titles it may not see. | M/M | Medium | Only Core publishes on the event bus; the job processes' Valkey users may not (DR-5, CONT-06). They send hints with a kind and ids only, on their own queues' channels; Core subscribes to exact channel names, checks each hint's size before reading it and its shape strictly, caps pending ids, reads the rows itself and builds every event's data and audience from them; a rating taken from a hint reaches only ids and the kind of change (WR-2, WR-3). | B6, SEC6 | implemented |

### 5.5 Streaming and playback

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| STR-01 | I | Direct Play reads a file outside the library roots through a manipulated identifier or a stale database path. | L/H | Medium | Stream by media version id only; the stored path is re-validated against the current roots; read-only open; clients never send paths. | M7, SEC3 | implemented |
| STR-02 | I | Playback URLs carry long-lived credentials because native players and `<video>` cannot always send headers; the URLs leak through logs, history or sharing. | M/H | High | Separate playback tokens bound to session and media version with a short lifetime, never the access or refresh token; query strings redacted from access logs (AUTH_REQUIREMENTS SE-8). | M7, B2, SEC3 | implemented |
| STR-03 | E | Another user's transcode session, playlist or segments are fetched by guessing identifiers. | M/M | Medium | Random session identifiers bound to the auth session; authorisation on every playlist and segment request. | M8 | implemented |
| STR-04 | D | Many concurrent or abandoned transcodes exhaust CPU, GPU and the transcode volume. | H/M | High | Per-user and per-server transcode limits, idle timeouts and cleanup, free-space checks for the transcode cache, queue priorities. | M8 | partial |
| STR-05 | D | Requests with many overlapping byte ranges waste bandwidth and CPU. | L/M | Low | Single range per request or a small cap on ranges. | M7 | implemented |
| STR-06 | D | A signed-in viewer starts, replaces and abandons sessions or asks for subtitles, so work outlives its session and fills the transcode queue: other users' copy and transcode runs wait behind it (SR-1, SB-1). | M/M | Medium | At most two running runs per session; subtitle conversions capped per server and per account, skipped when no session plays the file, backed off after a failure and queued below stream runs. | M6–M9 | implemented |
| STR-07 | T | A subtitle title from a media file changes how a player parses the HLS master playlist: line separators or tag text in the title make hls.js load the subtitle playlist from another host or replace the variant's attributes (SB-2). | L/M | Low | Titles reduced to printable text without line or paragraph separators, format characters or `#`, and capped in length; players may leave the renditions out. | M6–M9 | implemented |

### 5.6 File access, libraries and uploads

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FILE-01 | I | Path traversal and symlink escapes (`..`, absolute paths, symlinks inside media roots) make scans, streaming, artwork or subtitle extraction read outside the configured roots. | M/H | High | Shared path helper (§4.3): resolve the real path, require containment in a configured root, explicit symlink policy, `O_NOFOLLOW` where possible; traversal and symlink fixtures in tests. | B9, S4, SEC3 | implemented |
| FILE-02 | E | An administrator sets a storage root to `/`, the FRAMEHALL `config` directory or the database directory and reads secrets or system files through the library (O3). | M/H | High | Refuse FRAMEHALL data directories and system paths as roots; containers mount only media directories; roots validated on the server. | B9, I3 | implemented |
| FILE-03 | T | Original media is modified or deleted by a feature (delete, rename, tag writing) or a failed import (O5). | L/H | Medium | Media mounted read-only by default; destructive operations only through an explicit authorisation flow; derived files in separate directories. | B10, I3 | implemented |
| FILE-04 | T | Download and import paths built from remote metadata (titles, channel names) escape the target directory or overwrite files. | M/H | High | Sanitised file name templates (no separators, no `..`, length and reserved-name limits), final containment check, exclusive create. | S5, SEC3 | implemented |
| FILE-05 | D | Downloads, transcodes, artwork or logs fill the disk and stop PostgreSQL and the server. | M/H | High | Free-space checks before downloads and transcodes, per-directory limits, log rotation, database on its own volume where possible, alerts. | S5, M8, I3 | partial |
| FILE-06 | T | Uploaded files (avatars, subtitles, backups to restore) are oversized, decompression bombs or polyglots. | M/M | Medium | Size and type limits, content sniffing, re-encoded images, `X-Content-Type-Options: nosniff`, served from non-executable locations. | B4, SEC4 | implemented |
| FILE-07 | T | Anyone who can write into a library folder (users of an SMB or NFS share, other accounts on the host) decides what the library holds: a file renamed to the title and year of a children's film becomes a version of it, links point into other libraries, and folders or links swapped while a scan runs make it list names outside the media folders. | M/M | Medium | Write access to library folders is trusted for content (§2.1). Links are followed only inside the media folders and checked again where they are used (LR-2); an `.nfo` file may raise an age rating but never lower it or lock the item; administrator edits are kept by scans; FIFOs and devices are never opened; FRAMEHALL mounts media read-only. | B9, B10 | implemented |
| FILE-08 | T | The downloader writes into a library folder (the import root): a compromised downloader plants or replaces files in that library, and whoever may rename entries in the import root or the folders above it swaps the staging folder for a link while a download runs and redirects the downloader's writes (DJ-7). | M/M | Medium | Import roots only from the server environment, each exactly one library's root inside a media root and never a link, recorded by Core with device and inode and compared by the downloader at run time (IR-1 to IR-10); staging folders 0700 of the downloader's user, checked through their descriptor before reuse (DJ-1); a root that group or others may write without the sticky bit, or that another user owns, is refused (DJ-7); providers write through the held descriptor of their work folder, and placement compares it with the folder opened from the root, so a replaced root or ancestor is refused (DJ-7b, DJ-7c); finished files linked into place from directory descriptors with exclusive create (DJ-2); library write access stays a trust boundary (FILE-07). | S5, I6 | implemented |

### 5.7 FFmpeg, FFprobe and worker jobs

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| MEDIA-01 | E | A crafted media or subtitle file exploits a demuxer or decoder bug in FFmpeg or FFprobe and runs code in the worker. | M/H | High | Patched FFmpeg (pinned build, regular image rebuilds); processing only in the worker container, non-root, no Docker socket, media read-only, `no-new-privileges`, resource limits; stronger isolation evaluated in SEC6. | M4, I2, SEC6 | partial |
| MEDIA-02 | I | Protocol abuse: a library file that is really an HLS or concat playlist makes FFmpeg read local files (for example under `config/`) or fetch internal URLs and embeds the result in a transcode. | M/H | High | `-protocol_whitelist` limited to local files for library input, demuxer allowlist that refuses playlist formats for library files, `file:` prefixed absolute paths, malicious playlist fixtures in tests. | M2, M4, SEC6 | implemented |
| MEDIA-03 | E | Argument or filter injection: file names starting with `-` are parsed as options; paths inside filter graphs (`subtitles=`) break out of the filter syntax. | M/H | High | Argument lists only (ADR-0009), every path passed as `file:<absolute path>`, filter arguments escaped or subtitles passed as separate inputs, hostile file name fixtures. | M4, SEC6 | implemented |
| MEDIA-04 | D | Pathological inputs (huge dimensions, endless streams, deep nesting) hang FFprobe or FFmpeg or exhaust memory. | M/M | Medium | Timeouts, `-probesize` and `-analyzeduration` limits, memory and CPU limits, kill the process group on timeout. | M2, M4 | partial |
| MEDIA-05 | T | A job payload carries an arbitrary path or URL and the worker trusts it because jobs come from Core. | L/H | Medium | Jobs created only by service functions after authorisation; workers re-validate paths and URLs; typed payloads. | B5 | implemented |
| MEDIA-06 | E | GPU device nodes in a container widen the kernel and driver attack surface. | L/M | Low | Devices mapped only to the transcode worker and only when hardware acceleration is enabled. | M5, I3 | planned |
| MEDIA-07 | E | Server settings with free-form executable paths or extra FFmpeg arguments turn administration into command execution (O3). | M/H | High | No executable paths or raw argument strings in settings; executables fixed in the image; options as typed enumerations. | M5, B7 | implemented |

### 5.8 Source Manager, providers and yt-dlp

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SRC-01 | I | Server-side request forgery: user-supplied URLs, redirects or DNS rebinding make the worker reach internal services (PostgreSQL, Valkey, router administration, cloud metadata addresses, local admin interfaces). yt-dlp extractors open further connections on their own. | H/H | Critical | URL policy: `http` and `https` only; resolve and refuse loopback, private, link-local, multicast and reserved ranges for IPv4, IPv6 and IPv4-mapped addresses; check again on every redirect and connect to the checked address; explicit admin allowlist for LAN sources. yt-dlp cannot be routed through one client, so the sources queue runs in its own container (the downloader) on internal networks only, and its one route out is the egress gateway, which resolves every name itself and connects only to public addresses on ports 80 and 443 (D-5, DL-2, GW-1 to GW-7, CONT-08). | S2, S3, SEC6 | implemented |
| SRC-02 | E | Option or template injection into yt-dlp (`exec`, `load-info-json`, config files, output templates, post-processors, external downloaders) leads to command execution or arbitrary file writes. | M/H | High | Python API with an options dictionary built in code; no user-supplied option names; output templates from a fixed internal set; no configuration files loaded; tests. | S3, SEC3 | implemented |
| SRC-03 | T | yt-dlp updates itself or loads plugins at runtime and runs unreviewed code. | L/H | Medium | Version pinned in the lock file, self-update never invoked, plugin directories not loaded, updates through FRAMEHALL releases. | S3 | implemented |
| SRC-04 | I | Provider credentials and cookies leak through logs, API responses or backups. | M/H | High | Write-only in the API, redacted in logs, encrypted at rest with a key stored outside the database so a database dump alone does not reveal them. | S2, B7, SEC3 | partial |
| SRC-05 | D | Huge playlists, endless pagination or very large files exhaust disk, bandwidth or job capacity. | M/M | Medium | Limits per subscription and per cycle, a cap on unfinished downloads, size caps, free-space checks, bandwidth limits, per-provider rate limits (SUB-6, PO-4, PO-5). | S5, S6 | partial |
| SRC-06 | T | Malicious remote metadata (titles, descriptions, thumbnails) carries script payloads or path components. | H/M | High | Treated as untrusted text everywhere: escaped output in Studio and apps, sanitised file names (FILE-04), re-encoded images. | S3, F6, SEC4 | partial |
| SRC-07 | T | What the downloader writes reaches users and administrators: job results, error codes and messages, progress, payload keys and listing titles. A compromised downloader shows spoofed instructions, control or bidi characters or oversized values in Studio, or makes Core act on ids it never asked for. | M/M | Medium | Core reads only jobs whose ids it recorded itself; results size-checked in SQL, parsed strictly and accepted only for what Core asked for; texts reduced to single-line printable text and capped before they are stored; clients get fixed error codes, never the downloader's message; the jobs API shows only checked values (S9-1 to S9-7, SUB-3, JA-1, JA-5). | S9, S6, B5 | implemented |
| SRC-08 | E | Subscriptions and automation rules download with nobody present: a subscription keeps downloading after its owner was disabled, demoted or deleted, a rule widens what a subscription fetches or where it stores files, or one subscription queues thousands of downloads at once. | M/M | Medium | Every cycle checks again that the owner exists, is active and holds `sources.manage`, otherwise the subscription pauses (`owner_lost`, audited); the owner foreign key cascades; each download carries its rights basis and who recorded it; caps on downloads created per cycle and on unfinished downloads in all; the cycle runs only in the worker, never on the downloader's queue; rules apply only to their owner's subscriptions, are never wider than the subscription and take options from a strict allowlist (SUB-1 to SUB-8, RU-1 to RU-7, OP-1 to OP-3, PO-1 to PO-7). | S6, S7 | partial |
| SRC-09 | I | Download requests, their titles and progress, or another user's lookup tasks and subscriptions reach users without the Source Manager permission or child profiles, through the API, task ids or events. | M/M | Medium | `sources.manage` on every Source Manager route and child profiles refused; other users' tasks and subscriptions answer 404 (administrators see all); events about downloads, once there are any, only to holders of the permission (DJ-4, S9-3, SUB-7). | S9, B6 | implemented |

### 5.9 Metadata and artwork providers

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| META-01 | I | Server-side request forgery through artwork URLs taken from provider responses. | M/M | Medium | Same outbound URL policy as SRC-01; artwork fetched and cached by the server, never hot-linked by clients. | B12 | implemented |
| META-02 | E | Image parser bugs and decompression bombs in artwork processing. | M/M | Medium | Size limits before decoding, pixel limits, decoding in the worker, patched libraries. | B12 | implemented |
| META-03 | I | Metadata lookups disclose library contents (titles, hashes) to third parties (O7). | H/L | Medium | Providers are opt-in and document what they receive; no telemetry. Searches typed by users reach the providers too; TVmaze needs no key and is on by default today, so a separate opt-in for online lookups is recommended (MS-4). | B11 | accepted |
| META-04 | S | Spoofed or tampered provider responses. | L/M | Low | HTTPS with certificate verification only; response schema validation. | B11 | implemented |
| META-05 | D | Provider text (community-edited titles and overviews) with NUL, control or bidi characters stops metadata jobs, because PostgreSQL refuses NUL, or disguises titles in clients (MA-1, MS-3). | M/L | Low | Provider text reduced to printable text before it is stored; one badly described entry is skipped instead of ending the job. | B11 | implemented |

### 5.10 Installer and bootstrap

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| INST-01 | T | The `curl \| bash` bootstrap or the installer download is tampered with (compromised web host, DNS, mirror) and runs as root. | M/H | High | Bootstrap only after signed releases exist; signature verification against a key embedded in the bootstrap plus checksums; HTTPS only; inspect-before-run path always documented (ADR-0011). | I1, SEC8 | planned |
| INST-02 | T | The installer weakens existing host configuration (firewall, Docker daemon, proxy, SSH) or exposes ports; ports published by Docker bypass host firewall rules such as `ufw`. | M/H | High | Never overwrite without confirmation; PostgreSQL and Valkey never published on host ports; Core bound to the chosen interface; the plan lists every port and its exposure. | I3, I6 | planned |
| INST-03 | I | Secrets are generated or stored insecurely (weak randomness, world-readable env files, secrets in the installer log). | M/H | High | `secrets` module, files 0600 owned by the service user, `*_FILE` settings or Docker secrets, installer log redaction. | I6 | implemented |
| INST-04 | E | The installer keeps root for steps that do not need it, including scripts from the release archive. | L/H | Medium | Root only for the steps that need it, listed in the plan. | I6 | planned |
| INST-05 | T | Restoring a tampered backup writes outside the data directory or restores configuration that grants access. | L/H | Medium | Archive paths validated (no absolute paths, `..` or escaping links), format version and checksums verified, restore summary shown; restore runs on the host only. | I7 | implemented |
| INST-06 | T | Updates pull unpinned or unsigned images. | M/H | High | Images referenced by digest (ADR-0014), signature and provenance verified before switching, rollback path. | I7, SEC8 | planned |

### 5.11 Containers and deployment

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CONT-01 | E | A web-tier compromise becomes host compromise through the Docker socket, privileged mode or root inside the container. | L/H | Medium | No Docker socket, non-root user, `no-new-privileges`, dropped capabilities, read-only root filesystem, no privileged containers; Docker management only through a separate restricted component (ADR-0014). | I2, I3, SEC4 | implemented |
| CONT-02 | I | PostgreSQL or Valkey is reachable from the LAN or internet, or Valkey runs without authentication on the shared network. | M/H | High | No published ports for data services; generated strong passwords; Valkey authentication; internal network only. | I3 | implemented |
| CONT-03 | I | Secrets in environment variables are visible through `docker inspect`, `/proc` or support bundles. | M/M | Medium | `*_FILE` settings with Docker secrets or 0600 files; diagnostics bundles redact secrets. | I3, B7 | implemented |
| CONT-04 | T | Released images contain vulnerable base image or OS packages. | H/M | High | Slim Debian base, scheduled rebuilds, image scanning in the security workflow once images exist, digest pinning. | I2, SEC2 | partial |
| CONT-05 | E | GPU devices are mapped into the web container. | L/M | Low | Devices only for the transcode worker (ADR-0003). | I3 | planned |
| CONT-06 | E | A tool process compromised by hostile input (FFmpeg, FFprobe, a provider answer) reads its worker container's database and Valkey credentials and changes the database, for example by creating an administrator, or publishes events with a forged audience. | L/H | Medium | Each job process connects as its own database role without superuser-like attributes: `framehall_worker` (media queue), `framehall_transcoder` (transcode and copies), `framehall_metadata` (metadata), `framehall_subscriptions` (the subscription cycle, in its own container without media or a route out), besides `framehall_downloader` (CONT-07). Grants only on the tables its jobs use, none on accounts, sessions, profiles or the audit log (one narrow exception for the cycle's own audit entries); row-level security limits each role to its own queues and job types plus named cross-queue additions, and no role can name a job's creator (WR-1, WR-4). Only the service's own two URLs are mounted. Own Valkey users with no keys, the job wake-up channel and their own hint channels only (WS-04). The worker and the transcoder are only on the internal network and without Core's configuration folder. | SEC6, I6 | implemented |
| CONT-07 | E | A compromised downloader (it runs yt-dlp and deno on content from the internet) uses its database and Valkey access against the rest of the system: it reads or changes other queues' jobs, queues media jobs, or publishes events that the event hub delivers to every socket, because a bus message names its own audience. | M/H | High | Own database role `framehall_downloader` with grants on the job tables and the source tables only (DL-1), row-level security that limits it to the sources queue and the Source Manager's own job types, plus scans that are never full (DR-1, PJ-1, DR-6), and column grants on libraries (DR-2); own Valkey user limited to `PING` and the job wake-up channel, never the event bus (DR-5); only its own credentials mounted; its own internal network for PostgreSQL and Valkey, without Core or the other workers (GW-5); egress only through the gateway (DL-2). | SEC6, B5, I6 | implemented |
| CONT-08 | E | A container that handles internet content reaches services on the host or the LAN through its network's bridge: Docker gives the host an address on every bridge, internal ones included, and filters only forwarded traffic, so sshd, a NAS interface or a router's administration answer a compromised downloader. | M/H | High | Internal networks in gateway mode `isolated`, so their bridges have no address on the host, and without IPv6; Docker Engine 28.0 or later required by install, update and repair (27 refuses the mode, 26 ignores it); the downloader only on internal networks, with the egress gateway as its only route out; the gateway refuses private, loopback and link-local addresses and its own networks (GW-7, II-1, II-2, DL-2). | I3, I6, SEC6 | partial |
| CONT-09 | E | A code execution bug in Core's API process gives full control of the database and the PostgreSQL container: Core and `migrate` connect as the bundled PostgreSQL superuser, which may run programs (`COPY ... TO PROGRAM`), read server files and change any role. | L/H | Medium | Core is the most hardened process (non-root, read-only root file system, no capabilities, internal network for PostgreSQL); planned: a runtime owner role without SUPERUSER, CREATEROLE or BYPASSRLS for the API, the superuser kept for `migrate` and role setup only. | SEC6, I6 | planned |

### 5.12 Plugins (Phase 9)

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PLUG-01 | E | Plugins loaded into the Core or worker process have full access to the database, secrets, files and network; a declared permission model is only a convention there. | H/H | Critical | Decide the isolation model in an ADR before any plugin loading exists (out-of-process plugins behind an API with enforced permissions, or trusted-only plugins with an explicit code-execution warning); no third-party plugin loading until then. | SEC7 | planned |
| PLUG-02 | T | Plugin packages are tampered with or typosquatted, or update silently. | M/H | High | Signed packages, pinned versions with checksums, admin-only installation, no automatic installation from arbitrary URLs. | SEC7 | planned |

### 5.13 Studio web client

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| WEB-01 | E | Stored cross-site scripting from untrusted text (titles, file names, provider metadata, user names, subtitles) runs in an administrator's browser with their session. | M/H | High | React escaping, no raw HTML insertion (lint rule), strict Content Security Policy without inline scripts, subtitles rendered as text, a sanitiser for the few rich-text fields. | F6, SEC4 | partial |
| WEB-02 | E | Third-party scripts run in the FRAMEHALL origin: today the API documentation page loads Swagger UI from a public CDN (finding F-01); later fonts, analytics or embeds could do the same. | M/H | High | No third-party script origins; self-hosted assets; `script-src 'self'`; API documentation disabled by default in production. | B8, SEC4 | implemented |
| WEB-03 | T | Clickjacking of administrative actions. | L/M | Low | `frame-ancestors 'none'`. | SEC4 | implemented |
| WEB-04 | S | Open redirect after login used for phishing. | L/M | Low | Redirect targets limited to relative same-origin paths. | F5 | implemented |
| WEB-05 | I | Browsers or caches keep sensitive API responses. | L/M | Low | `Cache-Control: no-store` on authentication and personal endpoints. | B2, SEC4 | implemented |

### 5.14 Apple applications

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| APPLE-01 | I | Tokens stored outside the Keychain or with a broad accessibility class are read from backups or by other processes. | L/H | Medium | Keychain with a this-device-only accessibility class (after first unlock for background downloads); no tokens in preferences or logs. On tvOS the sign-in is kept for the device, not per Apple TV user (`kSecUseUserIndependentKeychain`): everyone using the Apple TV shares it, so profile PINs and child profiles are the boundary there, and the Top Shelf shows only titles of profiles that turned it on (AT-1, AT-2). | A1 | implemented |
| APPLE-02 | I | Offline downloads are readable on a lost device or by another profile on a shared iPad; restrictions are not applied to offline content. | M/M | Medium | File protection classes, per-profile offline storage, restrictions checked when a download is authorised, remote session revocation documented as stopping sync, not already downloaded files. | A1 | partial |
| APPLE-03 | S | Self-signed certificates or plain HTTP on the LAN lead to blanket transport security exceptions or "accept any certificate" options, enabling interception. | M/H | High | Valid TLS preferred; for self-signed servers trust-on-first-use pinning with explicit confirmation; no global transport security exception; clear warnings for HTTP. | A1, I6 | implemented |
| APPLE-04 | S | Typing passwords with a TV remote pushes users towards short passwords. | M/M | Medium | Device authorisation flow: the TV shows a short code that a signed-in device approves (AUTH_REQUIREMENTS SE-9). | A1, B2 | planned |

### 5.15 Data stores, secrets, logging and backups

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DATA-01 | I | A database dump or backup exposes password and PIN hashes, provider credentials and viewing history. | M/H | High | Backups 0600 with optional passphrase encryption; provider secrets encrypted with a key outside the database; PIN pepper outside the database; token hashes useless without the tokens. | I7, S2, B4 | partial |
| DATA-02 | I | Secrets or personal data reach logs: tokens in URLs or headers, bound SQL parameters in exception messages (finding F-02), request bodies. | M/H | High | Key-based log redaction (exists); `hide_parameters=True` on the engine; query strings of playback URLs never logged; no request body logging; tests. | B1, B2, SEC3 | implemented |
| DATA-03 | T | SQL injection through raw SQL or dynamic sorting and filtering parameters. | L/H | Medium | SQLAlchemy bound parameters; sort fields mapped from an allowlist; lint rule `S608`; CodeQL. | B3, SEC2 | partial |
| DATA-04 | T | Anything on the internal network poisons Valkey data (rate-limit counters, cached values, pub/sub events). | L/M | Low | Valkey holds no authority (ADR-0005, ADR-0006); Valkey authentication; cached values short-lived. | I3, B6 | planned |
| DATA-05 | R | An administrator edits or deletes audit events to hide actions. | L/M | Low | Audit log append-only through the API; host-level tampering is out of scope. | B7 | implemented |

### 5.16 Build, CI and supply chain

| ID | STRIDE | Threat | L/I | Risk | Mitigation | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SUP-01 | T | A compromised, malicious or typosquatted dependency (PyPI, npm) enters the lock files. | M/H | High | Locked and hashed dependencies, a reason for every new dependency in the pull request, `pip-audit` and `npm audit`, licence check, standard library preferred. | SEC2 | partial |
| SUP-02 | T | A third-party CI action is replaced through a moved tag (as in the March 2026 `aquasecurity/trivy-action` compromise, CVE-2026-33634) and steals tokens or tampers with artefacts. | M/H | High | Actions pinned to full commit SHAs (checked by a test), read-only default permissions, `persist-credentials: false`, no secrets in pull request workflows. | SEC2 | partial |
| SUP-03 | E | Script injection in workflows from pull request titles, branch names or commit messages. | M/H | High | Untrusted event data only through environment variables (as `repo-policy.yml` does); no `pull_request_target`; CodeQL analysis of workflows; workflow test. | SEC2 | partial |
| SUP-04 | I | Secrets are committed to the repository. | M/H | High | Pre-commit secret check (exists), full-history secret scanning in CI, GitHub secret scanning with push protection (owner setting). | SEC2 | partial |
| SUP-05 | T | Released images or installers do not match reviewed source (compromised build or registry). | L/H | Medium | Builds only in CI from tags, provenance attestations, image signing, SBOM, digest pinning. | SEC8, I2 | planned |
| SUP-06 | T | Unreviewed code reaches `main` through direct pushes or skipped checks. | M/H | High | Repository ruleset on `main`: pull requests only, required status checks including the security workflow (owner setting, documented in `docs/security/SECURITY_CI.md`). | SEC2 | open |

## 6. Review of the current code

Reviewed: the Core skeleton and CI workflows on `main` at the time of
writing. Severity uses the same scale as §1.

| ID | Severity | Location | Finding | Recommendation | Owner |
| --- | --- | --- | --- | --- | --- |
| F-01 | Medium | `core/src/framehall/app.py` (FastAPI defaults) | `/api/docs` serves Swagger UI whose script and stylesheet load from `cdn.jsdelivr.net` with a floating major version (`swagger-ui-dist@5`) and no subresource integrity (FastAPI 0.165.2, `fastapi/openapi/docs.py`). A CDN compromise would run script in the origin that will serve Studio and its session cookies; opening the page also contacts a third party (O7). The default OAuth redirect helper is mounted at `/docs/oauth2-redirect`, outside `/api`, where it can shadow a future Studio route. | Disable the interactive documentation by default in production (setting, for example `FRAMEHALL_API_DOCS`), or serve pinned Swagger assets from Core; set `swagger_ui_oauth2_redirect_url` under `/api/docs` or disable it. | B8 |
| F-02 | Medium | `core/src/framehall/db/session.py` | The engine is created without `hide_parameters=True`. SQLAlchemy then includes bound parameter values in exception messages, and the unhandled-error handler logs the exception. Verified on 2026-12-08: a unique violation on a text column produced `[parameters: ('fhrt_SECRET-TOKEN-VALUE',)]` in `str(exc)`; with `hide_parameters=True` the message reads `[SQL parameters hidden due to hide_parameters=True]`. Once auth tables exist this puts token hashes, user names and other values into logs. | Create the engine with `hide_parameters=True` (optionally off behind an explicit debug setting in development) and add a test. | B1 |
| F-03 | Low | `core/src/framehall/cli.py` | `framehall serve` binds to `0.0.0.0` by default. The documented developer setup runs Core from source, so a development server is reachable from the whole LAN. | Default to `127.0.0.1`; the container image passes `--host 0.0.0.0` explicitly. | B7, I2 |
| F-04 | Low | `core/src/framehall/config.py`, `cli.py` | `FRAMEHALL_TRUSTED_PROXIES` accepts any string and is passed to Uvicorn's `forwarded_allow_ips`, which treats `*` as "trust every client". A careless value makes `X-Forwarded-For` spoofable once rate limiting and audit use the client IP (API-06). | Validate entries as IP addresses or networks, refuse `*` outside development, log the effective value at startup. | B2 |
| F-05 | Info | `core/src/framehall/health/router.py` | `/health/ready` reports the state of each dependency without authentication. | Accepted for orchestration and installer checks; the detail strings are already generic. | – |

Positive observations: problem-details errors hide internals; the request id
header is validated against a strict pattern before it reaches logs; log
redaction masks sensitive keys and settings keep credentials in `SecretStr`;
the `Server` header is disabled; forwarded headers are only honoured when
proxies are configured; Ruff's `S` rules are enabled; workflows pin actions to
commit SHAs, use read-only permissions and `persist-credentials: false`, and
pass pull request text through environment variables.

## 7. Open security decisions

| ID | Question | Recommendation | Decides |
| --- | --- | --- | --- |
| D-1 | How does Studio authenticate over plain HTTP on a LAN, where browsers refuse `Secure` cookies (AUTH-06)? | **Decided 2026-12-08, [ADR-0015](../adr/0015-https-by-default.md):** HTTPS by default, including LAN installations; plain HTTP only as an explicit opt-in with a permanent warning in Studio and the apps (AUTH_REQUIREMENTS BR-4). | Decided |
| D-2 | How does Studio authenticate the WebSocket when its access token is an `HttpOnly` cookie (WS-01)? | **Implemented in B6** (53812a6): a one-time socket ticket from `POST /api/v1/events/ticket` (CSRF-protected, 30 seconds, stored hashed, rate-limited), sent as the first message (AUTH_REQUIREMENTS BR-6). | Decided |
| D-3 | Is the setup token written to the log (ADR-0006) or only to the file (AUTH-03)? | **Implemented in B2:** file only (mode 0600); the log names the file and `framehall setup-token`, which prints a new token while no SUPERADMIN exists. Still open: a validity limit of 24 hours (AUTH-03 stays partial). | Backend, Installer/DevOps |
| D-4 | Plugin isolation model (PLUG-01). | ADR before Phase 9 implementation (SEC7). | CTO, Security |
| D-5 | Egress control for the sources queue, because yt-dlp opens its own connections (SRC-01). | **Decided and implemented:** a policy-enforcing egress gateway (`framehall.sources.gateway`, the `gateway` service) checks every connection of the downloader against the SRC-01 policy. The downloader runs the sources queue on internal networks without a route of their own (gateway mode `isolated`, Docker Engine 28 or later, CONT-08). | Decided |
| D-6 | What may administrators see of other users' activity (AUTHZ-04)? | Account and session management only; no viewing history of other accounts by default. | Owner |

## 8. High and critical risk register

Every High and Critical risk from §5 with its owner work packages. The test
checks that this table and §5 agree.

| ID | Risk | Summary | Owner |
| --- | --- | --- | --- |
| API-01 | High | Endpoint without authorisation | B3, SEC3 |
| API-02 | High | Mass assignment | B3, B4, SEC3 |
| API-03 | High | Insecure direct object references | B3, B4, SEC3 |
| AUTH-01 | Critical | Credential stuffing and password guessing | B2, SEC3 |
| AUTH-02 | High | Server takeover before setup | B2, SEC3 |
| AUTH-03 | High | Setup token in logs | B2, I6 |
| AUTH-04 | High | Stolen token reuse | B2, B6, SEC3 |
| AUTH-05 | High | Cross-site request forgery | B2, F3, SEC3 |
| AUTH-06 | High | Plain HTTP on the LAN | B2, I6, SEC4 |
| AUTHZ-01 | High | Vertical privilege escalation | B3, SEC3 |
| AUTHZ-02 | High | Child restriction bypass | B4, B13, M7, B6, SEC3 |
| AUTHZ-03 | High | Profile switch without PIN | B4, SEC3 |
| STR-02 | High | Credentials in playback URLs | M7, B2, SEC3 |
| STR-04 | High | Transcode exhaustion | M8 |
| FILE-01 | High | Path traversal and symlink escapes | B9, S4, SEC3 |
| FILE-02 | High | Storage root pointing at secrets | B9, I3 |
| FILE-04 | High | Download paths from remote metadata | S5, SEC3 |
| FILE-05 | High | Disk exhaustion | S5, M8, I3 |
| MEDIA-01 | High | FFmpeg memory corruption | M4, I2, SEC6 |
| MEDIA-02 | High | FFmpeg playlist and protocol abuse | M2, M4, SEC6 |
| MEDIA-03 | High | FFmpeg argument and filter injection | M4, SEC6 |
| MEDIA-07 | High | Executable paths or raw arguments in settings | M5, B7 |
| SRC-01 | Critical | Server-side request forgery | S2, S3, SEC6 |
| SRC-02 | High | yt-dlp option and template injection | S3, SEC3 |
| SRC-04 | High | Provider credential leaks | S2, B7, SEC3 |
| SRC-06 | High | Malicious remote metadata | S3, F6, SEC4 |
| INST-01 | High | Tampered bootstrap or installer | I1, SEC8 |
| INST-02 | High | Weakened host configuration and exposed ports | I3, I6 |
| INST-03 | High | Insecurely generated or stored secrets | I6 |
| INST-06 | High | Unpinned or unsigned updates | I7, SEC8 |
| CONT-02 | High | Data services reachable | I3 |
| CONT-04 | High | Vulnerable images | I2, SEC2 |
| CONT-07 | High | Downloader access to jobs and the event bus | SEC6, B5, I6 |
| CONT-08 | High | Host and LAN reachable from internet-facing containers | I3, I6, SEC6 |
| PLUG-01 | Critical | In-process plugins | SEC7 |
| PLUG-02 | High | Tampered plugin packages | SEC7 |
| WEB-01 | High | Stored cross-site scripting | F6, SEC4 |
| WEB-02 | High | Third-party scripts in the origin | B8, SEC4 |
| APPLE-03 | High | Interception through certificate exceptions | A1, I6 |
| DATA-01 | High | Database dump or backup disclosure | I7, S2, B4 |
| DATA-02 | High | Secrets in logs | B1, B2, SEC3 |
| SUP-01 | High | Malicious dependency | SEC2 |
| SUP-02 | High | Moved CI action tags | SEC2 |
| SUP-03 | High | Workflow script injection | SEC2 |
| SUP-04 | High | Committed secrets | SEC2 |
| SUP-06 | High | Unreviewed code on `main` | SEC2 |

## 9. Proposed work packages

Risks that no existing work package covers completely. The CTO decides
whether to add them to [TASKS.md](../TASKS.md); until then they are tracked
here.

| WP | Work package | Covers | Proposed owner | Depends on |
| --- | --- | --- | --- | --- |
| SEC6 | Isolation of untrusted-input processing: FFmpeg and FFprobe protocol and demuxer allowlists, hostile-input fixtures, process and container limits, egress control for the sources queue (D-5), least-privilege database and Valkey credentials for workers, with Media Engine and Source Manager | MEDIA-01, MEDIA-02, MEDIA-03, SRC-01, CONT-06, CONT-07, CONT-08 | Security | M2, M4, S2, I2 |
| SEC7 | Plugin security model ADR: isolation, permissions, signing and update policy, before any plugin loading is implemented | PLUG-01, PLUG-02 | Security with Backend | – |
| SEC8 | Release integrity: SBOM, image signing and provenance, verification in the bootstrap, installer and updates, with Installer/DevOps | INST-01, INST-06, SUP-05 | Security | I1, I2 |

## 10. Maintenance

- Update this document in the same pull request when a change adds a
  component, a trust boundary, an external service or dependency class, or
  changes authentication, authorisation, file handling or deployment.
- Security reviews of workstream pull requests check them against the
  relevant section and add or re-rate risks.
- Full review before every release (Phase 10).

| Version | Date | Change |
| --- | --- | --- |
| 1 | 2026-12-08 | First version (WP-SEC1); D-1 decided in ADR-0015. |
| 2 | 2026-12-08 | Statuses checked against `main` (0a7c990), evidence in §10.1; FILE-07 and CONT-06 added; D-3 implemented, D-5 decided. |
| 3 | 2026-12-08 | Statuses checked against `main` (0b2b4c4): events, profiles, Studio sign-in, installer maintenance and the metadata providers count now; STR-06, STR-07, FILE-08, META-05 and CONT-07 added; D-2 implemented. |
| 4 | 2026-12-08 | The download path checked against `main` (5331113), evidence in §10.2: downloader container, egress gateway, isolated networks and Docker Engine 28, import roots, Source Manager API, subscriptions. SRC-07, SRC-08, SRC-09, CONT-08 and trust boundary TB10 added; D-5 implemented. |
| 5 | 2026-12-08 | Statuses checked against `main` (17b29639) after the first release PR, evidence in §10.3: playback and streaming, offline downloads and copies, the jobs view, server settings and audit, metadata and artwork, Studio served by Core, the Apple apps. F-01 fixed (WEB-02 implemented). Open for the next release: CONT-06. |
| 6 | 2026-12-08 | Worker roles checked against `main` (50cab674), evidence in §10.4: CONT-06 implemented; WS-04 (events from job processes) and CONT-09 (Core's API still uses the database superuser) added; TB4 updated. |

### 10.1 Status evidence (version 3)

The statuses below were checked for version 3. Rows that §10.2 lists again
were checked again for version 4.

Statuses changed since version 1, each with what exists on `main` at 0b2b4c4
and what is still missing. `implemented` means the whole mitigation exists and
has tests; `partial` lists the missing part. Changes that are reviewed but not
yet on `main` (libraries, playback sessions, HLS streaming and subtitles,
download jobs and their credentials, metadata matching and artwork, the worker
services) do not count yet.

| ID | Status | On `main` | Missing |
| --- | --- | --- | --- |
| API-01 | partial | Router-level authentication; `test_every_backend_endpoint_is_covered` fails on a Backend endpoint missing from the role matrix | Inventory over every `/api/v1` route of every workstream (SEC3) |
| API-02 | partial | Separate input and output models; roles only through the user administration endpoints; profile restrictions changed only through the checks in the profile service | Unknown fields are ignored, not refused: no model sets `extra="forbid"` yet; later resources |
| API-03 | partial | Sessions, users and profiles scoped to the caller or to administrators; other accounts' profiles answer 404 | Progress, downloads and playback sessions (not on `main`) |
| API-06 | implemented | Trusted proxies validated as addresses or networks, `*` and `/0` refused in production (F-04); one `client_ip`; behind Caddy only private ranges trusted (c2dfa0f) | Follow-up: a dedicated frontend network with a pinned subnet |
| AUTH-01 | partial | Per-account and per-client limits (IPv6 per /64), Argon2id, common-password list and derived-password checks, identical failures, `auth.login.failed` audit events | Alerting on bursts of failures |
| AUTH-02 | implemented | 256-bit setup token in a 0600 file, consumed atomically, setup closed once a SUPERADMIN exists (`tests/auth/test_setup.py`) | – |
| AUTH-03 | partial | The token is never logged; the log names the file (D-3) | 24-hour validity |
| AUTH-04 | implemented | Opaque hashed tokens, short access tokens, rotation with reuse detection, session list and revoke, revocation on password change; open sockets check their session per event and every `events_revalidate_seconds` and close when it ends (53812a6, `tests/events`) | – |
| AUTH-05 | implemented | `SameSite=Strict`, CSRF token header for cookie requests, `Origin` and `Sec-Fetch-Site` checks in Core; Studio sends `X-CSRF-Token` on every request (421bbe3, `studio/src/api/session.test.ts`) | – |
| AUTH-06 | partial | HTTPS through Caddy by default in the Compose stack, `FRAMEHALL_COOKIE_SECURE=always`, `https_required` for cookie logins over HTTP; the internal root and its fingerprint served for clients (547beca) | Plain-HTTP warning in Studio (BR-4) |
| AUTH-07 | implemented | Dummy hash for unknown users; `test_wrong_password_and_unknown_user_look_the_same` | – |
| AUTH-08 | implemented | Limits checked before hashing, bounded hashing that fails fast (`test_hashing_fails_fast_when_too_much_work_waits`), password length cap | – |
| AUTH-09 | partial | Peppered PIN hashes; 5 wrong PINs lock the profile in that session, 10 a day until the account password is entered; child accounts select only child profiles (`tests/profiles/test_profiles.py`) | Exactly four digits and refusal of trivial PINs (PIN-1, PIN-4; Backend, reviewed, not on `main`, which accepts 4 to 8 digits) |
| AUTH-10 | partial | Audit events for logins, re-authentication, token reuse, session revocation, user administration and profiles (`profile.restrictions.changed`, `profile.pin.locked` and others) | Server settings (B7) |
| AUTH-11 | implemented | `framehall users reset-password` on the host, audited as `user.password.reset` (`tests/users/test_account_security.py`) | – |
| AUTHZ-01 | implemented | Fixed role permissions, role matrix test over every Backend endpoint, guarded administrator takeovers (14400eb) | – |
| AUTHZ-03 | implemented | The active profile lives on the auth session (`auth_sessions.profile_id`); `active_profile` never takes a profile id from the request (`test_the_restriction_comes_from_the_sessions_own_profile`, `test_pins_protect_selection`) | – |
| AUTHZ-05 | implemented | Role and disabled flag read per request; disabling revokes sessions; open sockets apply role and restriction changes and close for disabled accounts (`test_role_changes_apply_to_open_sockets`, `test_disabled_accounts_cannot_connect`) | – |
| WS-01 | implemented | Socket tickets: 30 seconds, stored hashed, CSRF-protected and rate-limited endpoint, refused for revoked sessions; same-origin check for browser handshakes (53812a6, `tests/events/test_socket.py`) | – |
| WS-02 | implemented | Audience per event on the server: users, sessions, roles and content age rating against the active profile (`test_content_events_follow_the_active_profile`, `test_a_restriction_change_applies_to_open_sockets`) | Follow-up: library progress events must use the content audience (LIB-3, with the libraries) |
| WS-03 | implemented | First message within 5 seconds, at most 256 unauthenticated sockets and 16 per client address, 16 sockets per user, 64 KiB messages, send queue of 256 (53812a6, 2e2c039, `test_unauthenticated_sockets_are_capped`, `test_sockets_per_user_are_capped`) | – |
| STR-01 | partial | The Media Engine opens Direct Play files at use time below a pinned library root and refuses links out of it (ce9155d, 8ba1d4a) | Stream endpoints by media version id (M6–M9, B10, not on `main`) |
| MEDIA-02 | implemented | Protocol and demuxer allowlists before every `-i` (`input_options`), `file:` inputs; HLS playlists and concat lists refused (`tests/media/test_analysis_errors.py`) | – |
| MEDIA-03 | implemented | Argument lists only, `file:` paths, escaped filter arguments (M4 review) | – |
| MEDIA-04 | partial | Tool timeouts; a tool that runs too long or whose caller is cancelled is killed and reaped | `-probesize` and `-analyzeduration` limits, memory and CPU limits for tool processes (M2, SEC6) |
| MEDIA-05 | partial | Typed job payloads (B5); Media Engine resolves paths against the roots again | Library and stream jobs (B10, M8) |
| SRC-01 | partial | URL policy with checks on every redirect (S2), egress proxy for tool connections (D-5) | Sources worker container behind the proxy |
| SRC-02 | implemented | yt-dlp through its Python API with options built in code and fixed output templates; titles kept out of templates (4e80c4a) | – |
| SRC-03 | implemented | yt-dlp pinned in the lock file, never self-updated, plugin directories emptied before use | – |
| SRC-04 | partial | Provider secret fields typed as secrets, masked in status output and logs, a masked value refused as input | API without secret read-back (B7), encryption at rest with a key outside the database (S2 review, finding 3) |
| SRC-05 | partial | Download manager limits and free-space checks (S5 domain logic) | Wiring into jobs, subscription limits (S6) |
| SRC-06 | partial | Remote titles kept out of paths and templates | Studio and app rendering (F6) |
| META-04 | implemented | Provider clients go through `SafeHttpClient` with certificate verification and the provider's own hosts only (`provider_policy`); responses validated by frozen models that refuse unknown fields (8238b92, `tests/metadata`) | – |
| FILE-01 | partial | Containment for local source roots (S4) and download targets (S5); the Media Engine opens files at use time below a pinned root (`MediaRoot`, ce9155d, 8ba1d4a) | Library scans and the stream endpoints (B9, M6–M9, not on `main`) |
| FILE-03 | partial | Core mounts media read-only in the Compose stack | Worker and transcoder services (I6 follow-up, reviewed) |
| FILE-04 | partial | Sanitised names, containment and exclusive create in the download manager | Wiring into download jobs (S5-1..3) |
| FILE-05 | partial | Free-space checks before downloads | Transcode cache limits (M8), log rotation |
| INST-03 | implemented | 256-bit secrets from `/dev/urandom`, files 0400 owned by the one service that reads them, never in `.env`, Compose files, environment variables or command lines; the installer checks their owners (`plan/ownership.py`) and keeps the setup token out of its log (bbcee13) | – |
| INST-05 | implemented | Restore only from root-owned files, checked once (043daa2); format version and SHA-256 per file verified; entries outside their folder, links, devices, unknown owners and group- or world-writable modes refused; extraction with `O_EXCL` and `O_NOFOLLOW` into a fresh target (`installer/tests/test_manage_backup.py`) | – |
| CONT-01 | implemented | Every service non-root, read-only root filesystem, `cap_drop: ALL`, `no-new-privileges`, no Docker socket; checked by `deploy/tests/compose-stack-test.sh` | – |
| CONT-02 | implemented | PostgreSQL and Valkey unpublished on an internal network, Valkey password required; checked by the stack test | – |
| CONT-03 | implemented | Credentials as Docker secrets and `*_FILE` settings; the diagnostic report is checked to hold no password (`installer/tests/e2e/maintain-on-this-machine.sh`, 49d444f) | – |
| CONT-04 | partial | Slim Debian base pinned by digest | Image scanning job, scheduled rebuilds (SEC2, I2) |
| WEB-04 | implemented | `safeNext` keeps return paths on Studio's own relative paths (3063526, `studio/src/app/next-path.test.ts`) | – |
| WEB-05 | implemented | `Cache-Control: no-store` on API responses without their own caching (`tests/auth/test_sessions.py`) | – |

Findings in §6 on `main` at 0b2b4c4: F-02 and F-04 are fixed. F-01 (API
documentation loads Swagger UI from a CDN) and F-03 (`serve` binds `0.0.0.0`
by default) are still open.

### 10.2 Status evidence for the download path (version 4)

Checked against `main` at 5331113. These are the controls that must exist
before a release enables Source Manager downloads. Every Security condition
from the reviews of the downloader, its credentials, the egress gateway, the
import roots, the download jobs, the Source Manager API and the
subscriptions is on `main`. The only gaps are the ones listed under Missing.

| ID | Status | On `main` | Missing |
| --- | --- | --- | --- |
| SRC-01 | implemented | URL policy with checks on every redirect (S2). The downloader runs the `sources` queue on the internal networks `downloader-backend` and `downloader-gateway` only, with `FRAMEHALL_SOURCES_EGRESS_GATEWAY` as its only way out. The `gateway` service resolves every name itself, connects only to public addresses on ports 80 and 443, serves only the downloader's subnet and admits clients before they hold connection slots (`framehall.sources.gateway`, `tests/sources/test_gateway.py`, `tests/sources/test_egress.py`). `deploy/tests/compose-stack-test.sh` checks that the downloader reaches PostgreSQL, Valkey and the gateway but not Core or the other workers (GW-5) | Accepted: the gateway also reaches the server's own public address on ports 80 and 443, where Core requires authentication anyway (GW-3, II-5); an administrator deny list for public destinations is a later option |
| SRC-05 | partial | Download manager limits, size caps and free-space checks wired into the download jobs (S5-1..3, IR-7). Subscriptions: at most 200 per server, 5,000 items each, 4 monitor jobs at once, 200 new downloads per cycle and none while 1,000 subscription downloads are unfinished (`framehall.sources.subscriptions.service`, SUB-6) | Bandwidth limits and concurrency caps of automation rules (S7, PO-4, PO-5; design reviewed, not built) |
| SRC-07 | partial | Core reads only lookup and monitor jobs whose ids it stored itself. Results are size-checked in SQL and parsed strictly, and only ids Core asked for are accepted. Texts pass `strip_unsafe` and are capped before they are stored (S9-1, S9-2, SUB-3). Failed tasks answer only a fixed `error.code` (S9-7) | The jobs API shows the downloader's error messages, progress and event details unchecked (JA-1). This is fixed by Backend's job-events change, which is reviewed but not on `main`. Payload keys need the same check (JA-5, Backend) |
| SRC-08 | partial | Subscriptions: the owner checked every cycle and paused as `owner_lost` with an audit event; owner foreign key `ON DELETE CASCADE`; rights basis and its recorder on every download; the cycle on the worker's `default` queue only, never claimable by the downloader, which has no grants on the subscription tables (SUB-1 to SUB-8, `tests/sources/test_subscriptions.py`, `tests/sources/test_lock_keys.py`) | Automation rules (S7; design reviewed with RU-1 to RU-7, OP-1 to OP-3 and PO-1 to PO-7, not built) |
| SRC-09 | implemented | Every Source Manager route needs `sources.manage`. Nothing is allowed while a child profile is active. Other users' tasks and subscriptions answer 404. The route inventory fails on an uncovered endpoint (`tests/sources/test_api_authorisation.py`, `tests/sources/test_subscriptions_api.py`). The Source Manager sends no events yet | – |
| FILE-04 | implemented | Sanitised names, containment and exclusive create in the download manager, wired into the download jobs with no-follow folder creation, `$` refused in folder names and cancellation on timeout (S5-1..3, `tests/sources/test_download_templates.py`, `tests/sources/test_download_storage.py`) | – |
| FILE-08 | implemented | Import roots only from `FRAMEHALL_SOURCES_IMPORT_ROOTS`, each one library's root. The identity Core records (device and inode) is compared by the downloader at run time (`check_import_root`, `import_root_identity`, IR-1 to IR-10). Staging is checked through its descriptor (DJ-1), and roots that others may write are refused (DJ-7). `hold_work_directory` gives providers a descriptor path to their work folder, and placement refuses a replaced root or ancestor (DJ-7b to DJ-7e, `tests/sources/test_download_workdir.py`). A linked `Downloads/` folder is refused by the installer (IR-9) | – |
| CONT-06 | partial | The downloader has its own role and Valkey user (CONT-07) | Core's worker, the transcoder and the metadata worker still use the database owner's URL (T-1, MW-1; release gate) |
| CONT-07 | implemented | Role `framehall_downloader` with exactly its grants. Row-level security limits it to the `sources` queue and the Source Manager's job types, plus scans that are never full (migrations `b19017ef7648`, `3b7e41a3071a`, `36e6d6cb4379`, `f70518fad691`; `tests/library/test_downloader_role.py`: `test_the_role_has_exactly_its_grants`, `test_the_role_writes_exactly_the_job_types_of_its_queue`, `test_the_role_cannot_read_accounts_or_the_catalogue`). Its Valkey user may use only `PING` and `framehall:jobs:wake` (`deploy/scripts/init-data-root.sh`). The event publisher stops after `NOPERM` (DR-5). Only its own secrets are mounted | – |
| CONT-08 | partial | Every internal network (`backend`, `downloader-backend`, `downloader-gateway`, `metadata-backend`) is `internal`, without IPv6, in gateway mode `isolated` (`deploy/compose.yaml`). The installer requires Docker Engine 28.0 for install, update and repair (`installer/tests/test_plan_checks.py`, `installer/tests/test_docker.py`). The stack test checks that the host has no address on the internal networks (GW-7) | The metadata worker's `metadata-egress` is an ordinary bridge, so it reaches the LAN and the host (MW-3). The metadata worker parses provider JSON and stores artwork without decoding it |

### 10.3 Status evidence after the first release (version 5)

Checked against `main` at 17b29639, after release PR #52. Every row that
changed status in version 5 is listed, plus the rows whose missing part
changed. Each row names what is on `main` and what is still missing.

| ID | Status | On `main` | Missing |
| --- | --- | --- | --- |
| API-01 | partial | `test_every_backend_endpoint_is_covered` (`tests/users/test_authorisation_matrix.py`) covers every route of the OpenAPI document under the Backend prefixes, playback, offline downloads and search included; `test_every_source_manager_endpoint_is_covered` covers the Source Manager | One inventory over `app.routes`: routes left out of the OpenAPI document (`/api/v1/stream/*`, `HEAD` of a download's file) are covered by their own tests only (SEC3) |
| API-02 | partial | Input models of settings, playback, offline downloads and the Source Manager refuse unknown fields | Auth, user, profile and library input models still ignore unknown fields |
| API-03 | implemented | Playback sessions and offline downloads are found only through the caller's account and active profile, otherwise 404 (`test_downloads_belong_to_one_profile_of_one_account`, `test_progress_and_stop`, `test_limits`); stream URLs resolve only for their own session (`test_every_refusal_is_the_same_404`) | – |
| API-07 | implemented | Core adds no CORS middleware; Studio is served by Core from the same origin (0c562733); `tests/media/streaming/test_router.py` checks that no `Access-Control-Allow-Origin` is sent | – |
| AUTH-09 | implemented | PINs exactly 4 digits, one digit repeated and straight runs refused with `422 weak_pin` (`framehall.profiles.pins`), lockouts as in version 3 | – |
| AUTH-10 | implemented | Server settings changes audited as `settings.changed` with actor, session and client address; audit log readable through `GET /api/v1/audit` only (6f296398) | – |
| AUTHZ-02 | implemented | One `ContentRestriction` from the session's active profile, with unrated content hidden from child profiles, used by items, search, person pages and images, artwork, watchlist, home, playback sessions, offline downloads and event audiences (`framehall.profiles.restrictions`; `tests/profiles/test_restrictions.py`, `test_restricted_profiles_find_only_what_they_may_see`, `test_a_stricter_profile_limit_ends_its_sessions`); uncertain metadata matches wait for an administrator (`MetadataState.NEEDS_CONFIRMATION`, MA-4) | Collections (B13, parked) must use it when they are built |
| STR-01 | implemented | Streams by playback session and media version only; the stored path is opened below a pinned media root with no-follow descriptors and refused when the file changed (`test_a_changed_file_ends_the_session`, `test_a_run_outside_the_media_folders_is_refused`) | – |
| STR-02 | implemented | Stream tokens in the URL path, bound to one playback session and version, with an absolute lifetime of the duration plus 4 hours and at most 24 hours (ST-1 to ST-8); access and application logs mask them (`test_access_log_and_app_logs_hide_stream_tokens`); Caddy writes no access log | – |
| STR-03 | implemented | Sessions belong to the sign-in that started them and end on sign-out, profile switch or password change; every playlist, segment and file request resolves the token against the live session (`test_resolve_checks_the_sign_in_on_every_request`, `test_switching_profile_or_signing_out_ends_sessions`) | – |
| STR-04 | partial | 2 CPU transcodes and 10 copy runs per server, 5 sessions per account, stale sessions ended and runs swept (`framehall.playback.service`, `test_limits`, `test_stale_sessions_end`); offline copies check free space first (DC-2); the transcoder has memory and process limits | A budget and free-space check for the HLS runs in `transcode/` (Media Engine, next) |
| STR-05 | implemented | Only single byte ranges are served; a request for several ranges gets the whole file (`framehall.media.ranges`, `tests/media/test_ranges.py`) | – |
| STR-06 | implemented | At most two running runs per session; subtitle conversions capped per server and account, skipped without a live session, paused after a failure and queued below stream runs (SR-1, SB-1, `tests/media/streaming/test_subtitles.py`) | – |
| STR-07 | implemented | Track titles reduced to printable text without separators, format characters or `#`, at most 128 characters, in Core and the Media Engine (SB-2, `tests/playback/test_track_names.py`) | – |
| FILE-01 | implemented | Scans, streams, subtitles, offline copies, artwork and local artwork open files below pinned roots through descriptors with `O_NOFOLLOW`, then check the type (`framehall.library.roots`, `framehall.media.files`, `framehall.media.streaming.copy_cache`, `framehall.library.artwork`) | – |
| FILE-02 | implemented | Library roots only inside the media roots from the server environment and never overlapping FRAMEHALL's own directories (`resolve_library_root`); Compose mounts only the media folder | – |
| FILE-03 | implemented | Core, the worker and the transcoder mount the media folder read-only; only the downloader writes, into `media/Downloads` (FILE-08); FRAMEHALL has no feature that deletes or renames originals | – |
| FILE-05 | partial | Free-space checks before downloads and offline copies; container logs rotated (10 MB, 3 files) | HLS runs (STR-04); alerts |
| FILE-06 | implemented | Profile pictures size- and type-checked and re-encoded in the sandboxed renderer (release gates AV-1 to AV-7); `nosniff` and `X-Frame-Options: DENY` on every response of Core; no other uploads | – |
| FILE-07 | implemented | The library review fixes (LIB-1 to LIB-5) are on `main`: folders checked by device and inode, `.nfo` ratings only raise, administrator edits kept; files opened non-blocking and refused unless regular | Accepted Info: LIB-8, LIB-9 |
| MEDIA-01 | partial | FFmpeg and FFprobe run only in the worker and the transcoder, as non-root users with read-only media, no capabilities, `no-new-privileges` and memory and process limits on the transcoder | Scheduled image rebuilds (CONT-04); limited credentials for those containers (CONT-06); no sandbox around the tools |
| MEDIA-04 | partial | Tool timeouts that kill and reap; copies run at `nice` 10; transcoder memory and process limits | `-probesize` and `-analyzeduration` limits; memory and process limits on the `worker` service, which runs FFprobe |
| MEDIA-05 | implemented | Job payloads are typed and carry ids or 32-hex keys, never paths or URLs; workers read paths from the database and open them below pinned roots; the downloader may queue only normal scans (DR-1) | – |
| MEDIA-07 | implemented | Server settings hold only the server name and download roles, as typed values; FFmpeg, FFprobe and `nice` are found by name in the image (`framehall.media.tools`) | Any later setting stays a typed value |
| SRC-04 | partial | Secret settings are masked in the API and the logs, and a masked value is refused as input | Encryption at rest with a key outside the database (S2 review, finding 3) |
| SRC-07 | implemented | The jobs view shows only checked values: reference keys and values by pattern, error codes only, messages hidden for the sources queue and scans, details by allowlist, single-line printable text, no creator for rows the downloader may write, nothing for personal job types (d6f9d91e, 212b4f21, JA-1 to JA-6); undecodable JSON reads as null (c143e434, JA-7) | – |
| META-01 | implemented | Artwork is fetched by the metadata worker through `SafeHttpClient` from the provider's own image hosts only and served by Core from `metadata/`; clients never load provider URLs | – |
| META-02 | implemented | The server never decodes artwork: bytes are stored with a type from their magic bytes and a checked content type; the Apple apps decode with a type allowlist and an 8192-pixel cap (AP-8); profile pictures decode only in the sandbox | – |
| META-03 | accepted | The owner decided on 2026-12-08 that the providers (TMDB, TVmaze) and search lookups stay on by default; the installer says what they receive, and `FRAMEHALL_METADATA_PROVIDERS` turns them off (MS-4) | – |
| META-05 | implemented | Provider and `.nfo` text passes `strip_unsafe` before it is stored; a database error on one item skips that item (`framehall.metadata.text`, `framehall.library.matching`) | – |
| CONT-06 | partial | The downloader has its own role and Valkey user (CONT-07) | Core's worker, the transcoder and the metadata worker still connect as the bundled database user, which is a superuser (T-1, MW-1); open for the next release |
| WEB-01 | partial | React escaping and no raw HTML insertion anywhere in Studio; Core serves Studio with a strict CSP (`script-src 'self'`, no inline scripts, `object-src 'none'`, `base-uri 'none'`) | A lint rule that refuses raw HTML insertion |
| WEB-02 | implemented | Studio loads nothing from other origins (`script-src 'self'`). The API documentation page, whose Swagger UI comes from a CDN, is off in production unless `FRAMEHALL_API_DOCS=true` (the image sets `FRAMEHALL_ENVIRONMENT=production`), and FastAPI's OAuth helper page is gone (F-01, `tests/test_studio.py`) | – |
| WEB-03 | implemented | `frame-ancestors 'none'` on Studio and `X-Frame-Options: DENY` on every response of Core (`test_every_response_says_nosniff_and_no_framing`) | – |
| APPLE-01 | implemented | Tokens in the Keychain with `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` (`KeychainCredentialStore`); the tvOS sign-in is per device (AT-2) | – |
| APPLE-02 | partial | Downloads recorded per server, user and profile and excluded from backups (`OfflineStore`); Core checks the profile's restriction when a download is created and when its file is read | An explicit file protection class for downloaded files (the system default applies) |
| APPLE-03 | implemented | HTTPS by default; plain HTTP only for local-network addresses, with a warning, and the transport security exceptions cover exactly those ranges (`ServerAddress`, Info.plist); self-signed servers by trust on first use with the fingerprint shown (A1, TR-1 to TR-3). Checked by reading the code | – |
| DATA-01 | partial | PIN hashes peppered with a key outside the database; backups owned by root (INST-05) | Provider secrets encrypted with a key outside the database (SRC-04); an optional passphrase for backups |
| DATA-02 | implemented | `hide_parameters=True` on the engine (F-02); key-based redaction; stream tokens and secret query values kept out of access and application logs (`tests/test_logging.py`); no request bodies logged | – |
| DATA-05 | implemented | The audit log has a read-only API (`GET /api/v1/audit`); nothing in Core edits or deletes audit rows | Host-level tampering stays out of scope |

Findings in §6: F-01 is fixed (the API documentation page is off in
production by default). F-03 (`serve` binds `0.0.0.0` by default; the image
needs it, a development setup does not) is still open.

### 10.4 Status evidence for the worker roles (version 6)

Checked against `main` at 50cab674 (#58: Backend's worker roles and hints,
DevOps' deployment). Security reviews: `B-worker-roles.md` (findings WR-1 to
WR-5 closed) and `W9-worker-roles-deploy.md`.

| ID | Status | On `main` | Missing |
| --- | --- | --- | --- |
| CONT-06 | implemented | Roles `framehall_worker`, `framehall_transcoder`, `framehall_metadata` and `framehall_subscriptions` with exactly their grants, row-level security on `jobs` and `job_events` per role, no creator on jobs a role adds, the cycle's downloads and audit entries tied to an enabled subscription and its owner (migration `5e1d7c0b9a42`; `tests/test_worker_roles.py`: `test_the_role_has_exactly_its_grants`, `test_the_role_adds_exactly_its_job_types`, `test_the_role_sees_and_changes_only_its_own_jobs`, `test_the_role_cannot_name_a_job_s_creator`, `test_the_role_cannot_touch_accounts_sessions_or_audit`); every job test runs as its queue's role (`tests/job_roles.py`). `framehall migrate` sets each role's login from its password file and warns about superuser-like attributes (DR-3). Compose mounts only each service's own URLs; Valkey users per service from `deploy/scripts/init-data-root.sh`; the stack test checks each service's `current_user`, its attributes, refused reads of password and token hashes and audit details, refused `COPY TO PROGRAM` and the Valkey refusals (`deploy/tests/compose-stack-test.sh`) | – |
| WS-04 | implemented | Job processes publish hints only (`framehall.events.hints.HintPublisher`); Core subscribes to exact channel names and resolves hints from the rows (`HintResolver`); `tests/playback/test_hints.py` (`test_a_long_hint_is_refused_before_it_is_read`, `test_each_queue_sends_only_its_kinds`, `test_job_hints_announce_only_jobs_of_their_queue`, `test_an_earlier_rating_from_a_hint_sends_ids_only`, `test_removed_items_must_be_gone`, `test_a_worker_s_valkey_user_reaches_core_only_through_its_hint_channels`); the jobs view shows error messages of every queue as one short printable line (WR-1) | – |
| MEDIA-01 | partial | As in §10.3; the worker and the transcoder now hold only their own limited credentials (CONT-06) | Scheduled image rebuilds (CONT-04); no sandbox around the tools |
| CONT-09 | planned | – | A runtime owner role without SUPERUSER for Core's API; `migrate` keeps the superuser for migrations and role logins |
