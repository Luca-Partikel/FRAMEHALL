# ADR-0010: Source Manager provider model

- Status: Accepted (baseline)
- Date: 2026-12-08
- Owner: Source Manager

## Decision

- Providers implement a common interface and declare explicit capabilities
  (resolve single item, list playlist, list channel, monitor, list formats,
  subtitles, download permitted, external playback link). Code paths check
  capabilities; no provider is assumed to support everything.
- Providers are registered, enabled, disabled, configured and tested
  individually, and are designed to move to the plugin system (Phase 9).
- yt-dlp (Unlicense) is the evaluated backend for YouTube providers, pinned in
  `core/uv.lock`, called through its Python API behind the provider interface.
- Public broadcaster providers (ARD, ZDF, ARTE, 3sat) start with documented
  research of official APIs, terms of use, availability windows and geo
  restrictions. Download is offered only when provider and content permit it;
  otherwise only metadata and an external playback link.
- Never bypass DRM, paywalls, geo-blocking or other technical protection.
- All monitoring and downloading runs as persistent jobs (ADR-0005); the
  frontend never downloads anything itself.

## Consequences

Legal constraints are part of each provider's definition of done. Provider
tests use recorded fixtures, not live network calls, in CI.
