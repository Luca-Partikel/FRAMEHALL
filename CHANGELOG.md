# Changelog

All notable changes to FRAMEHALL are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project will follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
once it publishes releases. Before 1.0.0, minor versions may contain breaking
changes.

## [Unreleased]

### Added

- Clean repository policy (`docs/development/CLEAN_DEVELOPMENT_POLICY.md`)
  with its enforcement: attribution and secret checks in `tools/`, the
  `commit-msg` and `pre-commit` git hooks in `.githooks/`, and the
  `Repository policy` CI workflow for pull requests and pushes to `main`.
- Pull request template.
- Engineering rules for contributors and automated agents
  (`docs/development/ENGINEERING_RULES.md`). AI assistant configuration stays
  in local clones: it is listed in `.gitignore` and rejected by the checks.
- Architecture documentation (`docs/ARCHITECTURE.md`), architecture decision
  records ADR-0001 to ADR-0014 with an index (`docs/DECISIONS.md`), roadmap
  (`docs/ROADMAP.md`) and workstream briefs with ownership and acceptance
  criteria (`docs/TASKS.md`).
- Core skeleton (`core/`): settings, structured logging, application factory,
  problem-details error responses, `GET /health/live`, `GET /health/ready`,
  `GET /api/v1/system/info`, async database layer, Alembic setup and a test
  harness against PostgreSQL and Redis-compatible services.
- Development services in `deploy/compose.dev.yaml` (PostgreSQL 17, Valkey 8)
  and the Core CI workflow.
- Project documents: README, LICENSE (GNU AGPL v3), CONTRIBUTING,
  CODE_OF_CONDUCT (Contributor Covenant 2.1), SECURITY, API, DATABASE,
  DEPLOYMENT, INSTALLATION and DEVELOPMENT guides.
- Database foundation: `server_instance`, `users`, `profiles`,
  `auth_sessions` and `audit_events` with the first migration, naming
  conventions and an audit record helper.
- Source Manager provider research (`docs/sources/PROVIDERS.md`) and the
  provider interface with registry and URL safety checks
  (`core/src/framehall/sources/`).
- Media Engine: deterministic test media generated with FFmpeg at test time
  and FFprobe analysis into typed results (`core/src/framehall/media/`); the
  Core CI job installs FFmpeg.
- Threat model and authentication security requirements
  (`docs/security/`), ADR-0015 (HTTPS by default, plain HTTP only as an
  explicit opt-in) and the `Security` CI workflow: dependency audit, license
  check, secret scanning and CodeQL.
- Supported versions and the vulnerability disclosure process in
  `SECURITY.md`.
- Core container image (`core/Dockerfile`) with a readiness smoke test and
  the `Deploy` CI workflow.
- Installer system detection library and `framehall-installer detect`
  (`installer/`), and the installer distribution and release signing
  decision (ADR-0011).
- FRAMEHALL Studio scaffold (`studio/`: Vite, React, strict TypeScript) with
  the design system, app shell and component gallery
  (`docs/design/DESIGN_SYSTEM.md`).
- Media Engine: playback decision per client (Direct Play, Remux, Direct
  Stream, Transcode), FFmpeg command builder for HLS fMP4 streaming and
  subtitles, hardware encoder detection with CPU fallback, and HLS segment
  plans, playlists, codec strings and byte ranges for the streaming
  endpoints that follow.
- Source Manager: direct URL and local directory providers, hardened file
  transfers, the MediathekView provider for ARD, ZDF, ARTE and 3sat with
  private copies after the administrator's confirmation (ADR-0010
  amendment), and an egress proxy that checks every connection of external
  tools.
- Core image with FFmpeg and fonts for the Media Engine; the `Deploy`
  workflow runs the Media Engine tests against the image's FFmpeg.
- Production Compose stack (`deploy/compose.yaml`) with HTTPS by default,
  and the interactive installer (`framehall-installer`) with plan review
  and preview.
- Studio API layer: typed client for Core with cookie and CSRF
  authentication, problem-details errors and TanStack Query.
- Authentication: first-run setup with a setup token, login, refresh token
  rotation with reuse detection, logout, session list and revocation, rate
  limits.
- User administration with roles and permissions, password change,
  temporary passwords, re-authentication for sensitive operations, absolute
  session lifetime, account recovery command and a common-password check.
- Persistent job framework with retries, crash recovery, cancellation,
  pause and resume, and the `framehall worker` command.
- Source Manager: the YouTube provider through yt-dlp (disabled by default,
  downloads only with a recorded rights basis, all traffic through the
  egress proxy) and the download manager's domain logic.
- Installer: real, unattended and resumable installation of the
  production stack; Deno in the Core image for the YouTube provider.
- Profiles with PINs, profile selection, child profiles and age
  restrictions.
- `core/openapi.json`, kept current by CI, and the `framehall openapi`
  command.
- Test strategy and test review checklist (`docs/testing/`).
- End-to-end test harness for a running stack (`e2e/`) and the `End-to-end`
  workflow.
- README banner, three section images and a social preview image in the
  Amethyst palette (`docs/assets/readme/`). The wordmark and tagline are set
  in Mona Sans on top of the images.
- Studio: first-run setup, sign-in, temporary-password change, profile
  choice with PIN and an account menu, in the Amethyst design system with
  one typeface (`docs/design/DESIGN_SYSTEM.md`).
- Live events: the `/api/v1/events` WebSocket with one-time tickets for
  browsers, server-side audiences and sockets that close when their session
  is revoked.
- Installer maintenance: backup and restore, update with automatic
  rollback, repair, diagnostics and an uninstall that keeps media.
- The internal root certificate at `/.well-known/framehall/root-ca.crt` for
  the apps to pin on first use; the installer and `diagnose` print its
  SHA-256 fingerprint.
- Studio brand: the hall backdrop on the screens before sign-in, an intro
  with a start sound after sign-in (both can be turned off) and the app
  icons.
- Source Manager: the SSRF-safe HTTP client and JSON limits are part of the
  module's public interface for other modules.
- Metadata: file and folder name parser, NFO reader and sidecar subtitle
  names, matching at TMDB (with the administrator's own key) and TVmaze,
  and an opt-in IMDb ratings import (`docs/metadata/`).
- Intro, recap and credits markers from chapter names and audio
  fingerprints, computed on the server only.
- Media Engine: library files opened at use time with Direct Play byte
  ranges, keyframes read from MP4 and Matroska indexes, HLS runs that
  restart after a seek with keyframe pieces, and the worker side of HLS
  streams with progress and stall detection.
- Libraries with checked roots and a folder picker, library scans into
  items and versions, item browsing, metadata edits, watch progress and
  the home rows (continue watching, next up, recently added).
- Playback sessions: start, progress and stop, with limits per account and
  server and stream tokens that are masked in every log line.
- Production stack: worker, transcoder and downloader services for
  background jobs, FFmpeg runs and Source Manager jobs; the media folder is
  mounted read-only, and only the downloader reaches the internet.
- Installer: the root certificate's short fingerprint for TVs, and the
  steps to replace the internal root after its key leaks.
- Studio: the profile hall, with the intro playing into it, profiles that
  open as doors and the PIN entry beside the chosen profile.
- Threat model version 2: every status checked against `main`, and two new
  risks (FILE-07 library folder content, CONT-06 tool process credentials).
- Websites (`website/`): the product site framehall.de in German and English,
  the documentation site doc.framehall.de built from the repository's Markdown
  with search and a quick start in both languages, and the API reference
  api.framehall.de built from `core/openapi.json`. They are static files that
  run under a strict Content-Security-Policy, checked by the `Website`
  workflow.
