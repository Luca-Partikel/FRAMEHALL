# Workstreams and tasks

The CTO maintains this file. Workstreams report status in their pull requests;
the CTO updates the tables here when work is merged. Status words:
BACKLOG, PLANNED, IN_PROGRESS, IN_REVIEW, TESTING, BLOCKED, DONE.

## 1. Current status (2026-12-08)

| Workstream | Branch prefix | State | Current focus |
| --- | --- | --- | --- |
| CTO / foundation | `foundation/` | DONE | Foundation merged; CTO reviews and integrates workstream bundles |
| Backend | `backend/` | IN_PROGRESS | WP-B1 to WP-B6 and WP-B8 merged (database foundation, authentication, users and roles, profiles, job framework, live events WebSocket, OpenAPI export in `core/openapi.json`), with WP-B9 (libraries with checked roots and a folder picker) and the first part of WP-B10 (library scans, item browsing, metadata edits, watch progress, playback sessions with stream tokens) and the follow-ups of their security reviews; then search, profile pictures in a locked-down renderer, periodic jobs, offline downloads, WP-B7 (server settings, audit log API, diagnostics) and the jobs HTTP API (list, detail, cancel) |
| Media Engine | `media/` | IN_PROGRESS | WP-M1 to WP-M5 merged (analysis, playback decision, FFmpeg command builder, hardware acceleration) with the groundwork for M7 and M8 (segment plans, playlists, codec strings, byte ranges), Direct Play serving of files opened at use time, keyframes from MP4 and Matroska indexes, HLS runs that restart after a seek, and the worker side of HLS streams (FFmpeg runs with progress and stall detection); next the stream router and the `media.stream` job on Backend's playback sessions (M7 to M9) |
| Source Manager | `sources/` | IN_PROGRESS | WP-S1 to WP-S4 merged, with the MediathekView provider (first part of WP-S8, private copies per ADR-0010), the egress proxy for tool connections, the WP-S5 download manager logic and the SSRF-safe HTTP client exported for other modules; next the job integration of downloads on the merged job framework; secret encryption still precedes the PostgreSQL state store |
| Frontend | `studio/` | IN_PROGRESS | WP-F1 to WP-F3 merged, with WP-F4 first-run setup (setup token, administrator, server name), server settings for administrators, WP-F5 (sign-in, temporary-password change, profile choice with PIN, profile management with PINs, pictures and age limits, user management for administrators, signed-in devices), the Amethyst design system, the brand intro (hall backdrop, intro with start sound, app icons), the profile hall (profiles as doors, PIN entry beside the profile), library administration (folder picker, scans, titles to check with match confirmation, manual search and TMDB or TVmaze links) and the Source Manager section (link lookup and search, downloads, subscriptions, providers with the private-copy confirmation), in English and German; the web player next |
| Installer/DevOps | `devops/` | IN_PROGRESS | WP-I1 to WP-I7 merged (distribution decision, Core image with FFmpeg and Deno, production Compose, detection library, interactive installer, deployment executor, maintenance: backup, restore, update with rollback, repair, diagnose, uninstall), the internal root certificate for the apps (with a short fingerprint for TVs and steps to replace it after a key leak) and the worker, transcoder and downloader services (media read-only; only the downloader reaches the internet, with process and memory limits and only the settings it needs); next a dedicated network for the reverse proxy and Core, worker health checks, the downloader's own database role and public-only egress, and GPU support for the transcoder |
| Security | `security/` | IN_PROGRESS | WP-SEC1 threat model (with ADR-0015; version 2 checks every status against `main`), WP-SEC2 security CI and WP-SEC5 disclosure policy merged; reviews of WP-S2 to WP-S5, the MediathekView provider, the egress proxy, WP-M4 filter graphs, Media Engine stream serving, HLS runs and the HLS stream runner, WP-B2 to WP-B6, libraries and playback sessions, the metadata parser, providers and markers, Studio sign-in and profile PINs, WP-I6, WP-I7, the root certificate endpoint, the worker and downloader services and Backend's review fixes done; WP-SEC6 to WP-SEC8 open |
| Metadata | `metadata/` | IN_PROGRESS | WP-MD1 (file and folder names, NFO files, sidecar subtitle names), WP-MD2 (TMDB with the administrator's own key, TVmaze, opt-in IMDb ratings import) and WP-MD4 (intro, recap and credits markers) merged as libraries; Backend's jobs and routes that call them next, then artwork checks (MD3) |
| QA | `qa/` | IN_PROGRESS | WP-Q1 test strategy merged; WP-Q2 end-to-end harness groundwork merged (partially implemented) |
| Apple | `apple/` | IN_PROGRESS | WP-A1 workspace and `FramehallKit` on the owner's Mac; library, playback and offline downloads wait for B9 to B14 and M6 to M9 |

## 2. Rules for every workstream

1. **Setup.** Fresh clone, then the clone setup in
   `docs/development/CLEAN_DEVELOPMENT_POLICY.md` §4 (git hooks path, identity,
   signing). Read `docs/development/ENGINEERING_RULES.md`, `docs/ARCHITECTURE.md`, the ADRs for your area
   and your brief below.
2. **Branches and PRs.** Branch from the latest `main` as
   `<prefix>/<topic>`. One work package per branch where possible. Commit
   locally, rebase on the latest `main`, and hand over to the CTO a git bundle
   (`git bundle create <topic>.bundle origin/main..HEAD`) plus a PR
   description that follows the PR template and contains the real commands
   and results. **Hosted sessions never push and never create pull requests,
   reviews or comments**: the owner's decision is that every push, PR and
   merge runs on the owner's Mac with the owner's own login
   (`docs/development/CLEAN_DEVELOPMENT_POLICY.md` §6). Reading the public
   repository (clone, fetch) is fine. The CTO reviews and integrates; CI runs
   when the branch is pushed from the owner's Mac.
3. **Ownership.** Edit only your owned paths. Need a change elsewhere? Say so
   in your PR description or ask the CTO; for interfaces between modules,
   propose an ADR change.
4. **Shared files.**
   - `core/pyproject.toml` / `core/uv.lock`: add the dependencies your module
     needs in your own PR, with the reason. On a lock conflict, take `main`'s
     lock and run `uv lock` again.
   - `core/src/framehall/api/router.py`: add one `include_router` line for
     your module's router; nothing else.
   - `core/src/framehall/db/registry.py`: add one line to `MODEL_MODULES` for
     each module that defines database models; nothing else.
   - Alembic: exactly one head. Before merging, rebase and point your
     migration's `down_revision` to the current head; the test suite fails on
     multiple heads.
5. **Quality gates** (all must pass in CI, run locally first): policy checks,
   `ruff check`, `ruff format --check`, `mypy`, `pytest` for Core; the
   equivalent gates for other projects once they exist.
6. **Honesty.** Report planned / prototype / partially implemented /
   implemented / tested. Never present placeholders as features; never claim
   a result you did not observe.
7. **Hand-back format.** Summary, changed files, tests performed, actual
   results, known limitations, outstanding issues.

## 3. Shared foundation (CTO) – delivered with the foundation PRs

- Clean repository policy, git hooks, CI checks, engineering rules
  (`docs/development/ENGINEERING_RULES.md`).
- Architecture, ADRs 0001–0014, roadmap, this file.
- Core skeleton in `core/`: settings, logging, app factory, problem-details
  errors, health endpoints, `/api/v1/system/info`, async database layer,
  Alembic setup with an empty history, test harness against real PostgreSQL
  and Redis, `ci-core.yml`, `deploy/compose.dev.yaml`.
- Community and legal files: LICENSE, CONTRIBUTING, CODE_OF_CONDUCT,
  SECURITY (initial), CHANGELOG.

## 4. Workstream briefs

### 4.1 Backend – FRAMEHALL Core (Phases 1 and 2)

**Mission:** a secure, tested server core that every client and module builds
on. **Owned paths:** `core/src/framehall/{app.py,config.py,logging.py,cli.py}`,
`core/src/framehall/{db,api,health,auth,users,profiles,jobs,events,server,library}/`,
`core/migrations/`, `core/tests/` (except `media/`, `sources/`, `security/`, `metadata/`, `markers/`),
`core/pyproject.toml`, `.github/workflows/ci-core.yml`, `docs/API.md`,
`docs/DATABASE.md`. **ADRs:** 0004, 0005, 0006, 0007.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| B1 | Database foundation: first migration (`server_instance`, `users`, `profiles`, `auth_sessions`, `audit_events`), UUIDv7 ids, timestamps, naming conventions | `alembic upgrade head` and `downgrade base` tested on a fresh database; single-head test; models typed | Foundation |
| B2 | Authentication: Argon2id, setup token flow, login, refresh with rotation and reuse detection, logout, session list and revoke, rate limits | Tests for every path including wrong password, 429 on brute force, refresh reuse revoking the family, single-use setup token, no default credentials | B1 |
| B3 | Users and roles: admin CRUD, self-service password change, permission dependency, last SUPERADMIN protection, disabling a user revokes sessions | Authorisation matrix test (every endpoint × every role) | B2 |
| B4 | Profiles: CRUD, PIN set/verify with lockout, profile selection bound to the session, child restrictions (`max_age_rating`), reusable content restriction helper | Child accounts cannot select adult profiles or change restrictions; PIN lockout tested | B3 |
| B5 | Job framework per ADR-0005 (time-boxed Procrastinate evaluation first, recorded in the ADR), `framehall worker` CLI | Tests: crash/lease-expiry recovery, idempotency, retry with backoff, cancellation, per-queue concurrency | B1 |
| B6 | Events: Redis event bus, `/api/v1/events` WebSocket with first-message auth and audience filtering, `session.revoked` closes sockets | WebSocket tests for auth failure, delivery, filtering, revocation | B2 |
| B7 | Server settings (admin), audit log API, system info and diagnostics basics | Admin-only enforcement tested; settings validated and versioned | B3 |
| B8 | OpenAPI export (`core/openapi.json`) checked in CI; `docs/API.md` | CI fails when the export is stale | B2 |
| B9–B14 | Phase 2: libraries and storage roots (path validation), scan and import jobs, metadata provider interface with manual match confirmation, artwork cache, collections and search, duplicate detection | Each with tests; originals never modified | B5, M2 |

### 4.2 Media Engine (Phase 2 analysis, Phase 3 streaming)

**Mission:** reliable analysis, Direct Play first, efficient transcoding.
**Owned paths:** `core/src/framehall/media/`, `core/tests/media/`,
`core/tests/fixtures/media/`. **ADR:** 0009. M1–M5 need only the Core skeleton.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| M1 | Test media generator using FFmpeg `lavfi`: H.264/AAC MP4, HEVC MKV with two audio tracks and subtitles, VP9/Opus WebM, MOV, M4V, audio (MP3, FLAC, ALAC, WAV, AAC, Opus), subtitles (SRT, VTT, ASS), an HDR10-tagged sample, a corrupted file | Deterministic, generated at test time and cached, no large binaries committed | Foundation |
| M2 | FFprobe analysis → typed result (container, codecs, resolution, frame rate, bitrate, tracks, languages, HDR, duration, size) | Tests over every fixture; timeouts and corrupt input handled with clear errors | M1 |
| M3 | Playback decision engine: client capability model and Direct Play / Direct Stream / Remux / Transcode decision with reasons | Table-driven tests covering every mode and the reasons | M2 |
| M4 | FFmpeg command builder: remux, transcode, HLS fMP4 output, subtitle handling | Integration tests produce HLS from fixtures and validate it with FFprobe | M2 |
| M5 | Hardware acceleration detection (QSV, VAAPI, NVENC) with test encode, configuration and CPU fallback | Unit tests with simulated probes; fallback tested | M4 |
| M6–M9 | Integration: analysis jobs in library import, streaming endpoints (range, HLS sessions, progress), transcode session lifecycle and cleanup, subtitle extraction | Authenticated endpoint tests; seeking and resume tested | B5, B9, B10 |

### 4.3 Source Manager (Phase 4)

**Mission:** a complete, legally careful source and download system.
**Owned paths:** `core/src/framehall/sources/`, `core/tests/sources/`,
`docs/sources/`. **ADRs:** 0005, 0010.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| S1 | Provider research: YouTube (yt-dlp), ARD, ZDF, ARTE, 3sat, direct URLs, local directories – APIs, metadata, download permissions, quality levels, subtitles, availability, terms, geo restrictions → `docs/sources/PROVIDERS.md` | Sources cited; explicit "download permitted?" per provider and content type; open legal questions listed for the owner | – |
| S2 | Provider interface, capability model, registry (register, enable, disable, configure, test), URL validation with SSRF protection | Tests including malicious URLs and private-network addresses | Foundation |
| S3 | yt-dlp provider: single video, playlist, channel listing, metadata, formats, thumbnails, subtitles | Tests run on recorded fixtures without network access; yt-dlp pinned | S2 |
| S4 | Direct URL and local directory providers | Tests including path traversal attempts | S2 |
| S5 | Download manager domain logic: queue model, priorities, limits, pause/resume/cancel, retry policy, progress/speed/ETA, storage checks, safe filename templates | Pure-logic tests first; job integration after B5 | S2, B5 |
| S6 | Subscriptions and monitoring: import modes (all, new, future, selected), playlist order, unavailable items, schedules | Monitoring cycle tested end to end with fixtures and a simulated restart | S3, S5, B9 |
| S7 | Automation rules: conditions, actions, schedules, bandwidth limits | Rule evaluation tests; rules persisted | S6 |
| S8 | Public broadcaster providers per S1 findings | Download offered only where permitted; tests on fixtures | S1, S2 |
| S9 | API endpoints for the Studio Source Manager section | Authorisation tests | S5, B3 |

### 4.4 Frontend – FRAMEHALL Studio (Phase 5) and design system

**Mission:** a premium, consistent, accessible web experience.
**Owned paths:** `studio/`, `.github/workflows/ci-studio.yml`, `docs/design/`.
**ADR:** 0008.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| F1 | Scaffold: Vite, React, TypeScript strict, Tailwind, ESLint, Prettier, Vitest, Playwright, `ci-studio.yml`; record router and primitive library choice in ADR-0008 | CI green; production build works | Foundation |
| F2 | Design system: tokens (colour, typography, spacing, radius, elevation, motion), components (buttons, inputs, poster and backdrop cards, dialogs, navigation, focus states, skeletons, error states, toasts), responsive rules; `docs/design/DESIGN_SYSTEM.md`; gallery route | Component tests, axe checks without violations, visible keyboard focus | F1 |
| F3 | API layer: types generated from `core/openapi.json`, cookie + CSRF auth, problem-details handling, TanStack Query | Tests with mocked API responses | F1, B8 (snapshot until then) |
| F4 | Onboarding wizard (setup token → administrator → server name ...) | E2E test against a running Core | F3, B2, B7 |
| F5 | Login, profile picker with PIN, user and session management | E2E tests; server errors shown correctly | F3, B3, B4 |
| F6+ | Dashboard with real data only, media management, Source Manager UI, server management | Unavailable data shown as such, never faked | later WPs |

### 4.5 Installer and DevOps (Phase 6, images, CI infrastructure)

**Mission:** installing FRAMEHALL is easier than writing a Compose file.
**Owned paths:** `installer/`, `deploy/`, `core/Dockerfile`,
`.github/workflows/{ci-installer,ci-deploy,release}*.yml`, `docs/DEPLOYMENT.md`,
`docs/INSTALLATION.md`. **ADRs:** 0003, 0011, 0014.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| I1 | Distribution and signing decision (zipapp/pipx vs. PyInstaller/Nuitka vs. containerised installer; minisign vs. Sigstore); bootstrap design with inspect-before-run | ADR-0011 updated with the comparison and decision | – |
| I2 | Core image: multi-stage `core/Dockerfile` with uv, non-root, healthcheck; CI build | Image builds in CI and passes `/health/ready` against Compose services | Foundation |
| I3 | Production Compose (`deploy/compose.yaml`): core, worker, PostgreSQL, Redis, optional Caddy profile, volumes per ADR-0014, healthchecks, env template | CI brings the stack up and checks readiness; restart keeps data | I2 |
| I4 | Detection library: OS, distribution, CPU, RAM, architecture, disks, filesystems, mounts, free space, network, Docker/Compose/Caddy, existing installs, port conflicts, GPUs | Unit tests on captured fixtures from Debian 12/13 and Ubuntu | – |
| I5 | Textual TUI: modes, hardware summary, storage and network steps, plan review, live log, help, abort | Snapshot tests of screens | I4 |
| I6 | Deployment executor: config generation, pinned images, migrations, health checks, setup token and URL output; idempotent and resumable | Tested on disposable VMs (procedure documented) | I3, I5 |
| I7 | Update with backup and rollback, repair, backup/restore, diagnostics, uninstall preserving media | VM tests for each mode | I6 |

### 4.6 Security (all phases)

**Mission:** security designed in, verified continuously.
**Owned paths:** `SECURITY.md`, `docs/security/`, `core/tests/security/`,
`.github/workflows/security.yml`. Reviews every workstream's PRs for security.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| SEC1 | Threat model (`docs/security/THREAT_MODEL.md`): trust boundaries, STRIDE per component (API, auth, WebSocket, streaming, file access, FFmpeg workers, source providers and yt-dlp, installer and bootstrap, containers, plugins), mitigations mapped to WPs | Every high risk has an owner WP | – |
| SEC2 | Security CI: dependency audit (pip-audit; npm audit once Studio exists), secret scanning, SAST (CodeQL workflow or Semgrep), container scanning once images exist, dependency license check | Workflow green on `main`; findings triaged | Foundation |
| SEC3 | Review of B2–B4 against ADR-0006 and OWASP ASVS L2; security tests in `core/tests/security/` (authorisation matrix, IDOR, path traversal, token handling) | Tests in CI; review notes in PRs | B2–B4 |
| SEC4 | Hardening: security headers and CSP for Studio, CORS, request size limits, container hardening review | Header tests; documented settings | F1, I2 |
| SEC5 | `SECURITY.md` process, supported versions, disclosure policy (owner enables private vulnerability reporting in GitHub settings) | Process documented | – |
| SEC6 | Isolation of untrusted-input processing with Media Engine and Source Manager: FFmpeg and FFprobe protocol and demuxer allowlists, hostile-input fixtures, process and container limits, egress control for the sources queue (threat model MEDIA-01 to MEDIA-03, SRC-01) | Hostile-input and egress tests in CI; limits documented | M2, M4, S2, I2 |
| SEC7 | Plugin security model ADR with Backend: isolation, permissions, signing and update policy (PLUG-01, PLUG-02) | ADR accepted before any plugin loading is implemented | – |
| SEC8 | Release integrity with Installer/DevOps: SBOM, image signing and provenance, verification in the bootstrap, installer and updates (INST-01, INST-06, SUP-05) | Release artefacts signed and verified before use | I1, I2 |

### 4.7 QA (all phases)

**Mission:** confidence through meaningful tests.
**Owned paths:** `docs/testing/`, `e2e/`, `.github/workflows/e2e.yml`.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| Q1 | Test strategy (`docs/testing/TEST_STRATEGY.md`): pyramid per component, environments, fixture policy, coverage targets, flaky-test policy, required checks, destructive tests only on VMs | Reviewed by CTO; referenced from CONTRIBUTING | – |
| Q2 | End-to-end harness in `e2e/`: start the stack, run API flows (setup → login → users → profiles → events) | Runs in CI on every PR touching `core/` | B2, B6, I3 |
| Q3 | Media and installer test matrices; release regression checklist | Documented and partly automated | M4, I6 |
| Q4 | Test review on every PR: meaningful assertions, failure paths covered | Review comments in PRs | – |

### 4.8 Apple (Phases 7 and 8)

Owned path `apple/`. Needs macOS with Xcode (runs on the owner's Mac).
First WP when started: A1 workspace, `FramehallKit` package, minimum OS
decision, API client against `core/openapi.json`, CI plan (macOS runner).

### 4.9 Metadata and markers (Phase 2)

**Mission:** recognise what a file is and find its metadata, without
touching the library. **Owned paths:** `core/src/framehall/metadata/`,
`core/src/framehall/markers/`, `core/tests/metadata/`,
`core/tests/markers/`, `docs/metadata/`. Both are pure libraries: no file system walk and no
database access. Backend keeps the migrations, tables, routes and job
wiring (B9 to B14) and calls them; FFmpeg for markers runs only in the
worker. Remote providers go through the Source Manager's `SafeHttpClient`
with a host allowlist.

| WP | Work package | Acceptance criteria | Depends on |
| --- | --- | --- | --- |
| MD1 | File and folder name parser (movies, shows, music, videos), NFO reader, sidecar subtitle names | Table-driven tests; samples, trailers and extras recognised; input sizes capped | Core skeleton |
| MD2 | Metadata providers: TMDB with the administrator's own key, TVmaze; IMDb ratings only as the opt-in dataset import | Recorded fixtures without network access; provider attribution shown; terms in `docs/` | MD1, S2 |
| MD3 | Artwork validation (type, size, dimensions) before the artwork cache | Malformed and oversized images rejected in tests | MD2, B9–B14 (artwork cache) |
| MD4 | Intro and credits detection (markers) | Tests on generated media; runs in the worker only | MD1, M2, B5 |
