# Deploying FRAMEHALL

> **Status: not deployable yet.** There is no release, no published container
> image and no production Compose file. The Core image can be built from
> source and is tested in CI (see [Core image](#core-image)). This document
> describes the target deployment, the image and the current developer setup.
> The Installer/DevOps workstream implements the production pieces (see
> [TASKS.md](TASKS.md), WP-I2 to WP-I7).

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

## Core image

Status: **implemented and tested in CI; not published yet** (WP-I2). The
image is built from [`core/Dockerfile`](../core/Dockerfile):

```sh
docker build -t framehall-core:dev core/
```

| Property | Value |
| --- | --- |
| Base | `python:3.13-slim-trixie` (Debian 13), pinned by digest |
| Build | Multi-stage. `uv sync --locked --no-dev --no-editable` installs the locked dependencies and the `framehall` package into `/opt/framehall/venv`; the runtime stage contains no uv, no source tree and no build cache |
| User | uid/gid `10001` (`framehall`), never root. Another `--user` works too, because the image needs no passwd entry |
| Entrypoint | `framehall`; default command `serve` on port 8080. `migrate` applies the migrations and exits; the worker command follows with WP-B5 |
| Health check | `framehall-healthcheck` requests `GET /health/ready` on `127.0.0.1:8080` (override with `FRAMEHALL_HEALTHCHECK_URL`). Worker containers serve no HTTP and override the check in Compose |
| Environment | `FRAMEHALL_ENVIRONMENT=production`; everything else as in [core/README.md](../core/README.md#configuration) |
| Writes | None in the image. Runs with a read-only root filesystem; give it a `tmpfs` on `/tmp` |
| Architectures | `linux/amd64` and `linux/arm64`, each built and tested on a native CI runner |
| Media tools | `ffmpeg` and `ffprobe` from Debian (FFmpeg 7.1) with x264, x265, libvpx, SVT-AV1, Opus, LAME, zimg (tone mapping) and libass (subtitle burn-in); `fontconfig` with the DejaVu fonts and a font cache built into the image. Versions follow Debian trixie and its security updates at build time |

The Media Engine runs FFmpeg as the container user. It writes HLS segments
and transcodes only to its cache directories, never into the image or the
media libraries, which stay read-only. Drivers for hardware encoding
(VA-API, Quick Sync, NVENC) are not in the image yet; they follow with the
worker container that runs the transcode queue
([ADR-0003](adr/0003-service-topology.md)).

### Run options

Recommended options (the production Compose file, WP-I3, will set them):

- `read_only: true` with `tmpfs: [/tmp]`
- `cap_drop: [ALL]` and `security_opt: ["no-new-privileges:true"]`
- secrets as files: `FRAMEHALL_DATABASE_URL_FILE=/run/secrets/database_url`
  (the file must be readable by the container user)
- only Core's port published; PostgreSQL and Valkey stay on the internal
  Compose network

### Testing the image

[`deploy/tests/core-image-smoke.sh`](../deploy/tests/core-image-smoke.sh)
builds the image, starts PostgreSQL 17 and Valkey 8 with
[`deploy/tests/compose.core-image.yaml`](../deploy/tests/compose.core-image.yaml),
runs `framehall migrate` from the image, starts Core with the run options
above and a random database password, and checks that the container is
healthy, `/health/ready` reports every check `ok`, `/health/live` and
`/api/v1/system/info` answer, Core runs as uid 10001 and its root filesystem is
read-only. It removes its containers and volumes when it ends.

Before the stack starts, it runs
[`deploy/tests/media-tools-check.sh`](../deploy/tests/media-tools-check.sh)
in the image as uid 10001, with a read-only root filesystem, a `tmpfs` on
`/tmp` and no network. The check runs every tool for real: FFmpeg and FFprobe
6 or later, the encoders listed above plus AAC, AC-3 and E-AC-3, HDR to SDR
tone mapping, subtitle burn-in (the frame must change, so a missing font
fails), a Matroska file read back with FFprobe and the HLS muxer. It also
fails when fontconfig has no usable cache, because the container user cannot
write one. The script runs on any host with FFmpeg too.

```sh
deploy/tests/core-image-smoke.sh                                # build and test
FRAMEHALL_IMAGE=framehall-core:dev deploy/tests/core-image-smoke.sh   # test an existing image
```

CI runs the same script in the `Deploy` workflow
([`.github/workflows/ci-deploy.yml`](../.github/workflows/ci-deploy.yml)) on
amd64 and arm64 runners, after linting the Dockerfile (hadolint), the shell
scripts (ShellCheck) and the Compose files.

Before the smoke test, the same CI job runs the Media Engine tests
(`core/tests/media`) inside the built image, as uid 10001 with a read-only
root filesystem and no network, with
[`deploy/tests/media-tests.Dockerfile`](../deploy/tests/media-tests.Dockerfile).
The runner's FFmpeg comes from Ubuntu and the image's from Debian, so this is
where the Media Engine is tested against the FFmpeg version it ships with.

### Updating base images

`PYTHON_IMAGE` and `UV_IMAGE` at the top of the Dockerfile name a tag and a
digest. Update both together, rebuild and run the smoke test. Releases will
reference the published image by digest (ADR-0014).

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
