# ADR-0014: Deployment and storage layout

- Status: Accepted (baseline)
- Date: 2026-12-08
- Owner: Installer/DevOps

## Decision

- Target: Debian stable on amd64 and arm64 with Docker Engine and the Compose
  plugin. Images are built in CI, published to a registry (planned: GHCR) and
  referenced by digest in released Compose files.
- Containers run as a non-root user, with read-only root filesystems where
  possible, dropped capabilities and no Docker socket mounts. Docker
  management, if ever exposed in Studio, goes through a separate restricted
  component, never the web tier.
- Default host layout under `/srv/framehall/`: `config/`, `database/`,
  `media/` (movies, series, documentaries, music, personal), `downloads/`,
  `transcode/`, `metadata/`, `cache/`, `backups/`, `logs/`. Every path is
  configurable and libraries may span multiple disks.
- FRAMEHALL works on a LAN without a domain; HTTPS via a managed Caddy or an
  existing reverse proxy is optional.
- Development uses `deploy/compose.dev.yaml` (PostgreSQL and Redis only); the
  application runs from source.

## Consequences

Backups cover the database dump plus `config/` and `metadata/`; media is the
user's responsibility unless they choose to include it.
