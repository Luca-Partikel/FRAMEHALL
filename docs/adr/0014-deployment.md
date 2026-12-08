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

## Addendum: backups, updates and rollback (WP-I7, 2026-12-08)

- **Format.** A backup is a directory `framehall-<UTC time>-<reason>` in
  `<data>/backups/` (root, 0700): `database.dump` from `pg_dump
  --format=custom` (a logical dump: consistent while Core runs and
  independent of PostgreSQL's file layout), `config.tar` and `metadata.tar`
  (directories and regular files only, numeric owners and modes) and
  `manifest.json` (format 1: time, reason, installer version, settings,
  image, schema revision, PostgreSQL version, size and SHA-256 per file).
  Copying the database directory was rejected: it needs the stack stopped
  and ties a backup to one PostgreSQL release.
- **Safety.** Backups are written under a hidden name and renamed when
  complete. They share the data root's disk with PostgreSQL, so a backup
  that would leave less than 2 GiB free is refused. A restore checks every
  checksum and that only root can change the backup; it unpacks only
  directories and regular files with owners FRAMEHALL uses (root, 999,
  10001, 10002), drops set-id bits and never follows links. A backup holds
  the database and Valkey passwords and Caddy's CA key: copies must be kept
  as safe as the server.
- **Restore** replaces the data (`config/` except the Compose project,
  `metadata/`, the database in one transaction) after a safety backup, and
  puts everything back if a step fails. **Rollback** also restores the
  backup's Compose project and settings, so the earlier version runs again.
- **Update** prepares the new project and images while the old version runs,
  then stops, backs up, switches, starts (migrations run) and checks
  readiness; if the new version does not become ready it rolls back to the
  before-update backup by itself. Database migrations need not be reversible
  for this: the rollback restores the dump.
- **Uninstall** keeps the data root by default; deleting data keeps
  `media/`, `downloads/` and `backups/` and makes a backup first.
- Not yet: automatic retention of old backups, scheduled backups, including
  media, and the maintenance modes in the interactive installer.
