# Deploying FRAMEHALL

> **Status: not deployable yet.** There is no release, no published container
> image and no production Compose file. This document describes the target
> deployment and the current developer setup. The Installer/DevOps workstream
> implements the production pieces (see [TASKS.md](TASKS.md), WP-I2 to WP-I7).

## Target deployment

Decisions: [ADR-0003](adr/0003-service-topology.md) (service topology) and
[ADR-0014](adr/0014-deployment.md) (deployment and storage layout).

- **Platform:** Debian stable on amd64 or arm64 with Docker Engine and the
  Docker Compose plugin.
- **Services:**

| Service | Role |
| --- | --- |
| `framehall-core` | API, WebSocket events, streaming endpoints, built Studio assets |
| `framehall-worker` | Same image; runs persistent jobs from the `default`, `media`, `transcode` and `sources` queues |
| `postgres` | PostgreSQL 17, system of record |
| `valkey` | Redis-compatible server for job wake-ups, events, rate limits and caches |
| `caddy` (optional) | TLS and reverse proxy, only when the installer manages it |

- **Images:** built in CI, published to a registry (planned: GHCR) and
  referenced by digest in released Compose files.
- **Hardening:** non-root containers, read-only root filesystems where
  possible, dropped capabilities, no Docker socket mounts in the web tier.
- **Network:** works on a local network without a domain. HTTPS through a
  FRAMEHALL-managed Caddy or an existing reverse proxy is optional. Existing
  proxy and firewall configuration is never overwritten without consent.

### Storage layout

Default host directories (every path configurable, libraries may span several
disks):

```
/srv/framehall/
├── config/       configuration, setup token, secrets files
├── database/     PostgreSQL data
├── media/        movies, series, documentaries, music, personal videos
├── downloads/    Source Manager downloads before import
├── transcode/    temporary HLS segments
├── metadata/     artwork and metadata cache
├── cache/        other disposable caches
├── backups/      database dumps and configuration backups
└── logs/         installer and service logs
```

Media always lives outside container filesystems. FRAMEHALL never modifies or
deletes original media files without explicit authorisation.

### Backups (planned)

Backups cover the database dump plus `config/` and `metadata/`. Media is the
user's responsibility unless they choose to include it. Updates take a backup
first and keep a rollback path (WP-I7).

## Current developer setup

What exists today is a development environment: backing services in Docker,
Core running from source.

```sh
# from the repository root
docker compose -f deploy/compose.dev.yaml up -d
```

`deploy/compose.dev.yaml` starts:

- `postgres:17` – PostgreSQL for development and tests;
- `valkey/valkey:8` – Valkey, a Redis-compatible server under the BSD license.
  The Redis client library talks to it unchanged.

The development services use development-only credentials and bind to
localhost. Never reuse them on a reachable server.

Then run Core from source as described in [core/README.md](../core/README.md)
(`uv sync`, `uv run alembic upgrade head`, `uv run framehall serve`). The
health endpoints are documented in [API.md](API.md).
