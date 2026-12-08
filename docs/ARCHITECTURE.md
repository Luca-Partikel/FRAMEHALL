# FRAMEHALL Architecture

Status: **accepted baseline, 2026-12-08.** Decisions referenced here are
recorded as ADRs in [`docs/adr/`](adr/) and indexed in [DECISIONS.md](DECISIONS.md).
Implementation status of every part is tracked in [TASKS.md](TASKS.md); this
document describes the target design, not what already exists.

## 1. Principles

1. **Self-hosted and decentralised.** Every installation is independent. No
   central FRAMEHALL service is needed for installation, login, playback or
   updates checks; optional online services (metadata providers, source
   providers) are explicit, replaceable and can be disabled.
2. **Modular monolith.** One Python codebase (`core/`) with strict internal
   module boundaries, deployed as two process types (API and worker). No
   microservices until a measured need exists ([ADR-0002](adr/0002-modular-monolith.md)).
3. **The server is the authority.** All authorisation, content restrictions
   and validation happen in Core. Clients only use the versioned API.
4. **User media is never modified** without explicit authorisation. Derived
   data (artwork cache, transcodes, subtitles extracted) lives in separate
   directories.
5. **Durable work.** Anything long-running (scans, analysis, downloads,
   transcodes) is a persistent job that survives restarts.

## 2. System context

```mermaid
flowchart LR
  subgraph Clients
    Studio[FRAMEHALL Studio\nweb, React]
    iOS[FRAMEHALL iOS/iPadOS\nSwiftUI]
    TV[FRAMEHALL TV\ntvOS SwiftUI]
  end
  subgraph Server[User's server - Docker Compose on Debian]
    Caddy[Caddy\noptional TLS/reverse proxy]
    API[framehall-core\nFastAPI: REST + WebSocket\nserves Studio assets]
    Worker[framehall-worker\njobs: scans, analysis, transcodes,\nsource monitoring, downloads]
    PG[(PostgreSQL)]
    Redis[(Redis)]
    FS[(Media and data volumes\n/srv/framehall)]
  end
  Ext[Metadata and source providers\noptional, replaceable]
  Studio & iOS & TV -->|HTTPS /api/v1, WS| Caddy --> API
  API --> PG & Redis & FS
  Worker --> PG & Redis & FS
  Worker -->|FFmpeg / FFprobe / yt-dlp| FS
  Worker -.-> Ext
  API -.-> Ext
```

## 3. Deployable units

| Unit | Runs | Notes |
| --- | --- | --- |
| `framehall-core` | `framehall serve` (Uvicorn, FastAPI) | REST API, WebSocket events, HTTP range streaming, HLS playlist/segment delivery, serves the built Studio SPA |
| `framehall-worker` | `framehall worker` (same image) | Executes jobs from named queues (`default`, `media`, `transcode`, `sources`); concurrency per queue is configurable |
| `postgres` | PostgreSQL 17 | System of record: users, library, jobs, settings, audit log |
| `redis` | Valkey 8 (Redis-compatible, BSD-3-Clause; Redis 7+ also works) | Job wake-ups, event fan-out (pub/sub), rate limiting, short-lived caches and locks. Losing Redis data loses no durable state |
| `caddy` (optional) | Caddy 2 | Only when the installer manages TLS/reverse proxy; otherwise users bring their own proxy |

The proposed separate `framehall-transcoder` and `framehall-source-manager`
containers are **not** created initially: they are queues served by the
worker image. Splitting a queue into its own container later is a deployment
change (`framehall worker --queues transcode`), not a code change
([ADR-0003](adr/0003-service-topology.md)).

## 4. Core module structure

Package `framehall` in `core/src/framehall/`:

| Module | Responsibility | Workstream |
| --- | --- | --- |
| `app.py`, `config.py`, `logging.py`, `cli.py` | App factory, settings (`FRAMEHALL_*`), structured logging, CLI | Backend |
| `db/` | Engine, sessions, declarative base, naming conventions, UUIDv7 ids | Backend |
| `api/` | API router assembly, problem-details errors, pagination, dependencies | Backend |
| `health/` | Liveness/readiness | Backend |
| `auth/` | Passwords, sessions and tokens, setup flow, rate limiting, permissions | Backend |
| `users/`, `profiles/` | Accounts, roles, profiles, PINs, devices | Backend |
| `events/` | Event bus (Redis pub/sub) and WebSocket endpoint | Backend |
| `jobs/` | Persistent job framework used by all long-running work | Backend |
| `server/` | Server configuration, system info, diagnostics, audit log | Backend |
| `library/`, `metadata/` | Libraries, media items, versions, metadata providers, artwork, collections, import | Backend (Phase 2) |
| `media/` | FFprobe analysis, playback decisions, direct play/stream, HLS, transcoding, hardware acceleration | Media Engine |
| `sources/` | Providers, subscriptions, monitoring, download manager, automation rules | Source Manager |
| `plugins/` | Plugin manifest, loader, permission model | Phase 9 |

Dependency rule: `media/` and `sources/` depend on `jobs/`, `library/`,
`events/` and `db/` through their public functions and models; nothing in
the base layers imports `media/` or `sources/`. Cross-module calls go through
each module's `service.py` (or equivalent public interface), never through
another module's private helpers.

## 5. Data model (overview)

Detailed conventions: [DATABASE.md](DATABASE.md). Entity groups:

- **Identity:** `users` (role: `superadmin | admin | user | child`, disabled
  flag, password hash), `profiles` (belongs to user; display name, avatar,
  PIN hash, `max_age_rating`, language, `is_child`), `devices`, `auth_sessions`
  (device-bound, refresh-token family, active profile), `audit_events`.
- **Server:** `server_settings` (typed JSON document with version),
  `server_instance` (server id generated on first start).
- **Library:** `libraries` (type, storage roots), `media_items` (movie,
  series, season, episode, music, personal video), `media_versions` (a file;
  technical analysis), `media_streams` (audio/video/subtitle tracks),
  `metadata` (provider ids, titles, descriptions, people, ratings),
  `artwork`, `collections`.
- **Playback:** `playback_progress` (per profile and item: position,
  completed, last played), `watchlist_entries`, `playback_sessions`.
- **Jobs:** `jobs` (id, queue, type, payload, state, priority, attempts,
  `run_after`, lease owner and expiry, idempotency key, progress, result,
  error), `job_events` (state transition log).
- **Sources:** `providers` (registration, enabled, configuration),
  `sources` / `subscriptions` (URL, provider, schedule, destination rules),
  `source_items` (detected remote items with state), `downloads`,
  `automation_rules`.

Every content query is filtered by the active profile's age restriction in
the service layer (server-side), not in clients.

## 6. Key flows

**Authentication** ([ADR-0006](adr/0006-authentication-and-sessions.md)):
first start generates a one-time setup token (written to the data directory
and the log); the setup wizard uses it to create the SUPERADMIN. Login returns
an opaque access token (short-lived) and refresh token (rotated on every use,
reuse revokes the session family). Studio receives them as `HttpOnly`,
`SameSite=Strict` cookies with a CSRF header; native apps keep them in the
Keychain. Selecting a profile with a PIN binds the profile to the session.

**Media import (Phase 2):** library scan job walks storage roots (path
validated against configured roots) → new/changed files become `media_versions`
→ analysis job runs FFprobe → metadata match job queries providers; ambiguous
matches wait for manual confirmation → artwork job caches images → events
notify clients.

**Playback (Phase 3)** ([ADR-0009](adr/0009-media-engine.md)): client sends
its capabilities → playback decision returns Direct Play (HTTP range on the
original file), Direct Stream / Remux (container change, codecs copied) or
Transcode (HLS, fMP4 segments, worker job) → progress reports update
`playback_progress` → other devices see it through events.

**Source download (Phase 4)** ([ADR-0010](adr/0010-source-manager.md)):
monitoring job for a subscription asks the provider for new items → each
item is checked for availability, download permission and duplicates →
download job (persistent, resumable where the provider allows) → validation →
import into the target library → notification.

## 7. Cross-cutting concerns

- **API:** `/api/v1`, OpenAPI is the contract, RFC 9457 problem details,
  cursor pagination, WebSocket at `/api/v1/events` ([ADR-0007](adr/0007-api-conventions.md)).
- **Jobs:** PostgreSQL is the system of record; workers claim with
  `FOR UPDATE SKIP LOCKED` and hold renewable leases; Redis only signals
  ([ADR-0005](adr/0005-job-system.md)).
- **Configuration:** process settings from environment (`FRAMEHALL_*`, with
  `_FILE` variants for secrets); runtime settings in `server_settings`,
  editable by admins through the API.
- **Logging:** structured JSON (structlog) to stdout; request id per request;
  secrets, tokens and PINs are never logged.
- **Security:** see [SECURITY.md](../SECURITY.md) and the threat model in
  `docs/security/` (owned by the Security workstream).
- **Storage layout:** `/srv/framehall/{config,database,media,downloads,sources,transcode,metadata,cache,backups,logs}`
  by default, every path configurable, multiple media roots supported, media
  never inside container filesystems ([ADR-0014](adr/0014-deployment.md)).

## 8. Clients

- **Studio** ([ADR-0008](adr/0008-frontend-stack.md)): React + TypeScript SPA
  built with Vite, served by Core from the same origin. API types generated
  from OpenAPI.
- **Apple** ([ADR-0012](adr/0012-apple-applications.md)): SwiftUI apps for
  iOS/iPadOS and tvOS sharing a Swift package (API client, models, offline
  store, playback). Built on macOS with Xcode.

## 9. Installer

Python + Textual TUI ([ADR-0011](adr/0011-installer.md)). Detects hardware and
existing services, configures storage and networking, writes the Compose
project, deploys pinned images, runs migrations, prints the setup token and
access URL. Releases ship as a reproducible Python zipapp with a
minisign-signed checksum list and CI build provenance (ADR-0011). The
`curl | bash` bootstrap is a planned distribution channel that requires signed
releases first; an inspect-before-run path is always offered.

## 10. Open decisions and risks

| Topic | Status | Owner |
| --- | --- | --- |
| Job library: in-house on PostgreSQL vs. Procrastinate | Decided in WP-B5 ([ADR-0005](adr/0005-job-system.md)): in-house | Backend |
| Studio router/component library details | Decided in WP-F1 ([ADR-0008](adr/0008-frontend-stack.md)) | Frontend |
| Mediathek download permissions per provider | Research before implementation | Source Manager |
| YouTube terms of service and download legality per jurisdiction | Document; downloads only where permitted | Source Manager + owner |
| Installer distribution format and signing | Decided in WP-I1 ([ADR-0011](adr/0011-installer.md)): zipapp, minisign, Sigstore provenance; owner generates the release key before the first release | Installer/DevOps + owner |
| License identifier AGPL-3.0-only vs -or-later | Pending legal review | Owner |
| Hardware transcoding test coverage in CI (no GPUs) | Self-hosted runner or manual matrix | Media Engine + QA |
| Repository settings cannot be changed from hosted agent sessions | Owner changes them in GitHub | Owner |
