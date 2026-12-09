# Deploying FRAMEHALL

> **Status: no release yet.** There is no published container image and no
> installer. The Core image builds from source and the production Compose
> stack runs and is tested in CI (see [Core image](#core-image) and
> [Production Compose](#production-compose)); it can be set up by hand. This
> document describes the target deployment, the image, the production stack
> and the developer setup. The Installer/DevOps workstream implements the
> remaining pieces (see [TASKS.md](TASKS.md), WP-I5 to WP-I7).

## Target deployment

Decisions: [ADR-0003](adr/0003-service-topology.md) (service topology) and
[ADR-0014](adr/0014-deployment.md) (deployment and storage layout).

- **Platform:** Debian stable on amd64 or arm64 with Docker Engine and the
  Docker Compose plugin.
- **Services:**

| Service | Role |
| --- | --- |
| `framehall-core` | API, WebSocket events, streaming endpoints, built Studio assets |
| `framehall-worker` | Same image; runs persistent jobs from the `default`, `media`, `transcode`, `copies`, `sources` and `metadata` queues |
| `postgres` | PostgreSQL 17, system of record |
| `valkey` | Redis-compatible server for job wake-ups, events, rate limits and caches |
| `caddy` (optional) | TLS and reverse proxy, only when the installer manages it |

- **Images:** built in CI, published to a registry (planned: GHCR) and
  referenced by digest in released Compose files.
- **Hardening:** non-root containers, read-only root filesystems where
  possible, dropped capabilities, no Docker socket mounts in the web tier.
- **Network:** works on a local network without a domain. HTTPS is the
  default, also on a local network, through a FRAMEHALL-managed Caddy or an
  existing reverse proxy; plain HTTP is an explicit opt-in
  ([ADR-0015](adr/0015-https-by-default.md)). Existing proxy and firewall
  configuration is never overwritten without consent.

### Storage layout

Default host directories (every path configurable, libraries may span several
disks):

```
/srv/framehall/
├── config/       Compose project, configuration, setup token, secrets, certificates
├── database/     PostgreSQL data
├── media/        movies, series, documentaries, music, personal videos
│   └── Downloads/  finished Source Manager downloads (the import root)
├── downloads/    Source Manager downloads before import
├── transcode/    temporary HLS segments and offline download copies
├── metadata/     artwork and metadata cache
├── profiles/     profile pictures, which only Core reads and writes
├── cache/        other disposable caches
├── sources/      Source Manager state: film-list index, yt-dlp cache
├── backups/      database dumps and configuration backups
└── logs/         installer and service logs
```

Media always lives outside container filesystems. FRAMEHALL never modifies or
deletes original media files without explicit authorisation.

### Backups and updates

Backups cover the database dump plus `config/`, `metadata/` and `profiles/`
(ADR-0014).
Media and downloads are the user's responsibility. The installer makes and
restores them, and every update takes a backup first and rolls back to it if
the new version does not become ready:
[INSTALLATION.md](INSTALLATION.md#maintaining-an-installation). A manual
setup can do the same by hand: `docker compose exec -T postgres pg_dump
--format=custom --username=framehall --dbname=framehall > database.dump`
with the stack running, and an archive of `config/`, `metadata/` and
`profiles/` that keeps numeric owners.

## Core image

Status: **implemented and tested in CI; not published yet** (WP-I2). The
image is built from [`core/Dockerfile`](../core/Dockerfile), in the
repository root, because it holds Studio (`studio/`) as well:

```sh
docker build --file core/Dockerfile --tag framehall-core:dev .
```

| Property | Value |
| --- | --- |
| Base | `python:3.13-slim-trixie` (Debian 13), pinned by digest |
| Build | Multi-stage. `uv sync --locked --no-dev --no-editable` installs the locked dependencies and the `framehall` package into `/opt/framehall/venv`; a Node 22 stage (`node:22-trixie-slim`, pinned by digest) runs `npm ci --ignore-scripts` and `vite build` for Studio. The runtime stage contains no uv, Node, source tree or build cache. `core/Dockerfile.dockerignore` lets only the files these stages need into the build |
| Studio | The built web interface in `/opt/framehall/studio`, owned by root and only read by the container user. Core serves it from `/`, next to `/api` and `/health` ([ADR-0008](adr/0008-frontend-stack.md)), when `FRAMEHALL_STUDIO_DIR` names that folder. Compose sets it for the `core` service only; the workers and the egress gateway do not get it |
| User | uid/gid `10001` (`framehall`), never root. Another `--user` works too, because the image needs no passwd entry |
| Entrypoint | `framehall`; default command `serve` on port 8080. `migrate` applies the migrations and exits; `worker` runs background jobs |
| Health check | `framehall-healthcheck` requests `GET /health/ready` on `127.0.0.1:8080` (override with `FRAMEHALL_HEALTHCHECK_URL`). Worker containers serve no HTTP: Compose gives them `framehall worker --check` instead |
| Environment | `FRAMEHALL_ENVIRONMENT=production`; everything else as in [core/README.md](../core/README.md#configuration) |
| Writes | None in the image. Runs with a read-only root filesystem; give it a `tmpfs` on `/tmp` |
| Architectures | `linux/amd64` and `linux/arm64`, each built and tested on a native CI runner |
| Media tools | `ffmpeg` and `ffprobe` from Debian (FFmpeg 7.1) with x264, x265, libvpx, SVT-AV1, Opus, LAME, zimg (tone mapping), libass (subtitle burn-in) and Chromaprint (audio fingerprints for intro and credits detection); `fontconfig` with the DejaVu fonts and a font cache built into the image. Versions follow Debian trixie and its security updates at build time |
| JavaScript runtime | `deno` 2.9.8 from Deno's official `denoland/deno:bin` image, pinned by digest (about 96 MB). The YouTube provider's yt-dlp solves YouTube's JavaScript challenges in it, started without network, file, environment or process permissions; `DENO_NO_UPDATE_CHECK=1` |

The Media Engine runs FFmpeg as the container user. It writes HLS segments
and transcodes only to its cache directories, never into the image or the
media libraries, which stay read-only. Drivers for hardware encoding
(VA-API, Quick Sync, NVENC) are not in the image yet; they follow for the
`transcoder` service, which runs the transcode queue
([ADR-0003](adr/0003-service-topology.md)).

### Run options

Recommended options ([`deploy/compose.yaml`](../deploy/compose.yaml) sets
them):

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
6 or later, the encoders listed above plus AAC, AC-3 and E-AC-3, a
Chromaprint fingerprint (the muxer must write one), HDR to SDR tone
mapping, subtitle burn-in (the frame must change, so a missing font
fails), a Matroska file read back with FFprobe and the HLS muxer. It also
fails when fontconfig has no usable cache, because the container user cannot
write one. The script runs on any host with FFmpeg too.

The same way, [`deploy/tests/js-runtime-check.sh`](../deploy/tests/js-runtime-check.sh)
checks deno: at least version 2.3.0 (the oldest version yt-dlp accepts), a script
read from stdin runs with the options yt-dlp passes, and that script is
refused network, file, environment and process access. deno runs there
without a home directory or cache and writes nothing.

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

`PYTHON_IMAGE`, `UV_IMAGE` and `DENO_IMAGE` at the top of the Dockerfile
name a tag and a digest. Update both together, rebuild and run the smoke test.
Releases will reference the published image by digest (ADR-0014). Update
deno together with yt-dlp when yt-dlp raises its minimum deno version.

## Production Compose

Status: **implemented and tested in CI; no release yet** (WP-I3). The
installer ([INSTALLATION.md](INSTALLATION.md#installing-from-source), WP-I6)
writes the settings and runs these steps; the stack can also be set up by
hand with an image built from source (see [Manual setup](#manual-setup)).

| File in `deploy/` | Purpose |
| --- | --- |
| [`compose.yaml`](../deploy/compose.yaml) | Services, networks and secrets |
| [`compose.caddy.yaml`](../deploy/compose.caddy.yaml) | Access mode: HTTPS through FRAMEHALL-managed Caddy (default) |
| [`compose.direct.yaml`](../deploy/compose.direct.yaml) | Access mode: Core on a host port |
| [`caddy/Caddyfile`](../deploy/caddy/Caddyfile) | Caddy configuration, filled in from `.env` |
| [`.env.example`](../deploy/.env.example) | Settings template |
| [`scripts/init-data-root.sh`](../deploy/scripts/init-data-root.sh) | Creates the data root with the right owners and generates the secrets |

### Services

| Service | Image | Runs as | Role |
| --- | --- | --- | --- |
| `postgres` | `postgres:17`, pinned by digest | uid 999 | Database in `database/`; health check `pg_isready` |
| `valkey` | `valkey/valkey:8`, pinned by digest | uid 999 | Password required; no persistence, because Valkey holds no durable state (ADR-0004). Another image (`FRAMEHALL_VALKEY_IMAGE`) must be Valkey or Redis 7.2 or later: older servers do not know the `client\|setinfo` permission of the downloader's user and refuse to start |
| `migrate` | Core image | uid 10001 | One-shot `framehall migrate`; Core starts only after it exited with 0 |
| `core` | Core image (`FRAMEHALL_IMAGE`) | uid 10001 | `framehall serve`; media mounted read-only |
| `worker` | Core image | uid 10001 | `framehall worker` on the `media` queue (1 at a time), for example library scans with FFprobe; media mounted read-only; health check `framehall worker --check`: the worker's last report, written to a file in its own `/tmp` after every pass of its loop, is at most 60 seconds old and says the database was reachable |
| `subscriptions` | Core image | uid 10001 | `framehall worker` on the `default` queue (1 at a time): the subscription cycle (`sources.subscriptions`), which checks subscribed channels and queues their downloads for the downloader. It runs apart from `worker` so that the container that runs FFprobe on every file, downloaded ones included, holds no Source Manager rights (Security CONT-06). It works in the database alone: no media or other folders mounted, only on `backend`, no route out; the import root as a setting only; at most 128 processes and 512 MiB of memory without swap; health check as for `worker` |
| `transcoder` | Core image | uid 10001 | `framehall worker` on the `transcode` queue (16 at a time) and the `copies` queue (1 at a time): every playing HLS session holds one long job on `transcode`, copy runs and transcodes alike, while offline download copies for the apps run one after another on `copies` at nice 10, so they never take a slot of live playback, and are kept in `transcode/downloads/`; Core's session limits allow at most 12 live runs (2 CPU transcodes, 10 copy runs), and the rest leaves room for runs still stopping after a seek and for the stream sweep; FFmpeg writes the segments into `transcode/`; media mounted read-only; at most 1024 processes (threads count) and 8 GiB of memory without swap (`FRAMEHALL_TRANSCODER_MEMORY_LIMIT`; the installer sets half the server's memory, from 2 to 8 GiB); the only service that will get GPU devices; health check as for `worker` |
| `downloader` | Core image | uid 10001 | `framehall worker` on the `sources` queue (4 at a time): Source Manager downloads and film-list refreshes with yt-dlp and deno; only on internal networks, it reaches the internet through `gateway` alone; mounts `downloads/`, `sources/` and, read-write, the import root `media/Downloads`, no other media; at most 512 processes and 2 GiB of memory without swap (`FRAMEHALL_DOWNLOADER_MEMORY_LIMIT`); only the settings every process needs (database, Valkey, folders, name, log level) plus the media and import roots and the switch for joining language versions; health check as for `worker` |
| `gateway` | Core image | uid 10001 | The egress gateway (`python -m framehall.sources.gateway`), the downloader's only way out: resolves every name itself and connects only to public addresses on ports 80 and 443; serves only the downloader's network; no folders, secrets, database or Valkey; at most 64 processes and 128 MiB of memory without swap; health check `--check` (`/healthz` over loopback) |
| `metadata` | Core image | uid 10001 | `framehall worker` on the `metadata` queue (1 at a time): asks TMDB and TVmaze for titles, people and artwork of movies and shows and stores the images in `metadata/`, which Core serves; mounts only `metadata/`, no media; the TMDB key as a secret; on its own networks, see below; at most 128 processes and 512 MiB of memory without swap (`FRAMEHALL_METADATA_MEMORY_LIMIT`); health check as for `worker` |
| `caddy` | `caddy:2`, pinned by digest | uid 10002 | Only in the managed HTTPS mode |

The transcoder's memory cap is half the server's memory, from 2 GiB to 8 GiB.
One transcode of a 4K HDR file with tone mapping can need 2 to 3 GiB, so on a
server with 4 GiB of memory or less such a transcode can be stopped when it
reaches the cap. Playback that copies the streams without transcoding needs
about 50 MB per session.

Core, the worker and the transcoder see the media folder
(`FRAMEHALL_MEDIA_ROOT`, by default `media/` in the data root) at the same
path, `/srv/framehall/media`, mounted read-only in all three: FRAMEHALL never
writes into it. `FRAMEHALL_MEDIA_ROOTS` tells Core that libraries may only use
folders inside it. The worker also writes `metadata/` and `cache/`, like
Core. Only the transcoder writes `transcode/`; Core serves the HLS segments
from it and has it read-only. Only the downloader mounts `downloads/` (one
volume, because a download is staged and hard-linked inside it) and
`sources/`. The metadata worker mounts only `metadata/`, where it stores
artwork; Core reads it from there. Only Core mounts `profiles/`, at
`/srv/framehall/profiles`, where it keeps the profile pictures people upload
(`profiles/avatars/<2 hex>/<32 hex>.jpg`, mode 0600): no worker sees them, in
particular not the metadata worker, which writes `metadata/` and talks to
the internet (Security AV-3).

The downloader writes exactly one media folder, the import root
`Downloads/` inside the media folder, mounted read-write at
`/srv/framehall/media/Downloads`, the path under which Core and the workers
see it read-only. `FRAMEHALL_SOURCES_IMPORT_ROOTS` names it in Core, in the
downloader and in `subscriptions`, where subscriptions create their downloads
with Core's checks of the import root (a setting only, nothing mounted); the downloader gets `FRAMEHALL_MEDIA_ROOTS` as a setting only, to
check the import root against it, without a mount of the rest. A download is
staged in a hidden folder inside the import root, so its final rename never
crosses a mount (two bind mounts give `EXDEV` even on one file system), and
library scans skip hidden folders. The installer creates `Downloads/` with
owner 10001 and mode 0750, also in a media folder elsewhere;
`framehall-installer diagnose` reports it when it is missing, belongs to
someone else, is a symbolic link or may be written by group or others.

With `FRAMEHALL_SOURCES_JOIN_LANGUAGE_VERSIONS=true` in `config/compose/.env`
(default `false`; run `docker compose up -d` there after a change), the
downloader joins the German and the original version of a MediathekView film
into one file with both audio tracks and removes the two downloads
([sources/LANGUAGE_VERSIONS.md](sources/LANGUAGE_VERSIONS.md)). It runs FFmpeg
with a lower CPU priority in its own job and writes only in the hidden
staging folders of the import root. A join briefly needs free space for both
files of a pair, and the file system of the media folder must swap two names
in one step (`renameat2` with `RENAME_EXCHANGE`: ext4, XFS and Btrfs can);
where it cannot, the downloader leaves both files as they are. The installer
keeps the line at every update, like every line it does not write itself.

Every container runs as a non-root user with a read-only root filesystem
(`tmpfs` where a service needs scratch space), all capabilities dropped and
`no-new-privileges`. PostgreSQL starts directly as its own user: the data
directory and password file already belong to it, so its entrypoint needs no
root. Caddy binds ports 80 and 443 inside its own network namespace through
the `net.ipv4.ip_unprivileged_port_start` sysctl instead of a capability. No
container mounts the Docker socket. Logs use the `json-file` driver with three
files of 10 MB per container; services restart `unless-stopped`.

The worker, the subscription cycle and the transcoder are only on the `backend` network, which is
`internal` (no published ports, no route out), with PostgreSQL and Valkey.
Core is on `backend` and `frontend`; Caddy only on `frontend`, which holds
only the two of them and has IPv6 off. `frontend` has a fixed subnet,
`FRAMEHALL_FRONTEND_SUBNET` (default `10.217.37.0/28`), because Core trusts
forwarded headers from it alone (below); the installer writes it into `.env`,
checks it like the gateway's subnet, and takes another with
`--frontend-subnet`. PostgreSQL and
Valkey are also on `metadata-backend` and `downloader-backend`, the internal
networks of the metadata worker and the downloader.

Docker gives the host an address on every bridge network, internal ones
included, and filters only traffic it forwards: without more, a container
on an internal network reaches services on the server that listen on all
addresses, such as SSH or a NAS interface. The four internal networks
(`backend`, `downloader-backend`, `downloader-gateway`, `metadata-backend`)
therefore use the bridge gateway mode `isolated`, which gives the host no
address on them (Security GW-7). It needs Docker Engine 28.0, FRAMEHALL's
minimum: 27 refuses the mode and 26 ignores it, so `framehall-installer`
refuses `update` and `repair` on an older Engine too. IPv6 is off on these
networks even where the daemon's default network options turn it on, so
containers get no link-local address on their bridges either (II-2).
`framehall-installer update`
stops the stack with `docker compose down`, which removes the networks, so
the new version creates them isolated; after a manual update, run
`docker compose down` before `up` for the same effect. The metadata worker's
`metadata-egress` and the gateway's `egress` are not internal and cannot be
isolated this way.

The downloader runs parsers on content from the internet (yt-dlp, deno,
FFmpeg), so it gets no route out of its own and no way to Core or the other
workers. It reaches PostgreSQL and Valkey on its own `internal` network
`downloader-backend`, which only they join besides it, so it cannot reach
Core's API and pass itself off as a client behind a proxy (Security GW-5). It
reaches the egress gateway on the `internal` network `downloader-gateway`,
which only the gateway joins besides it. The gateway is also on `egress`, the one network with a route to
the internet, and alone there. Every connection of a download goes to
`FRAMEHALL_SOURCES_EGRESS_GATEWAY` (`gateway:3128`) after the Source
Manager's own checks; the gateway resolves the name and connects only to
public addresses on ports 80 and 443. It refuses loopback, private,
link-local (such as `169.254.169.254`), shared and reserved addresses, its
own networks and the host's bridge addresses, and answers only clients from
`downloader-gateway`. That network has a fixed subnet,
`FRAMEHALL_GATEWAY_SUBNET` (default `10.217.38.0/28`), which is also the
gateway's client list. The installer writes it into `.env` and refuses a
subnet that overlaps a network of the server, Docker's own bridges included;
choose another free private network with `--gateway-subnet` or on its
network screen. To change it on an installation, edit `.env` and run
`docker compose down` before `up`: Compose keeps an existing network's
subnet. A downloader outside the gateway's client list gets no answer: its
downloads fail with `upstream_unreachable`, and the gateway logs
`source_egress_refused` with `client_not_allowed`. Downloads cannot reach
addresses on your local network. The downloader gets no proxy settings: the
Source Manager ignores proxy variables.

The metadata worker also talks to the internet, so it shares no network with
the downloader, Core or the other workers and cannot reach them: it reaches
PostgreSQL and Valkey on its own `internal` network `metadata-backend`, which
only they join besides it, and the internet through its own
`metadata-egress`. Its provider client only connects to the providers' hosts
(`api.themoviedb.org`, `image.tmdb.org`, `api.tvmaze.com`,
`static.tvmaze.com`) over HTTPS, and it gets no proxy settings.

### Access modes

`COMPOSE_FILE` in `.env` selects exactly one access file. Profiles cannot
remove a published port, so each mode is its own file.

**Managed HTTPS (default, `compose.yaml:compose.caddy.yaml`).** HTTPS is the
default for every installation, including LAN-only ones
([ADR-0015](adr/0015-https-by-default.md)). Caddy terminates HTTPS on
`FRAMEHALL_HTTPS_PORT` (443), redirects `FRAMEHALL_HTTP_PORT` (80) to it and
forwards to Core, which is not published.

| Setting | Meaning |
| --- | --- |
| `FRAMEHALL_SITE_ADDRESS` | Host names and IP addresses that clients use, comma-separated, for example `framehall.lan, 192.168.1.20` |
| `FRAMEHALL_TLS_ISSUER` | `internal` (default): certificates from Caddy's own certificate authority, for a server on a local network. `acme`: a public certificate; the site address is a domain that points to this server and ports 80 and 443 are reachable from the internet |
| `FRAMEHALL_TLS_DEFAULT_NAME` | The certificate for clients that send no server name, which is what they do when they connect by IP address. Set it to the server's LAN address |

With `internal`, the root certificate is
`config/caddy/data/caddy/pki/authorities/local/root.crt`. Each device trusts
it once (the installer names the file and its SHA-256 fingerprint when it
finishes, and `framehall-installer diagnose` shows both again). The CA's
private key lies next to it: treat the directory like a secret and include
it in backups, or every device has to trust a new root after a restore.
Caddy renews the server certificates itself.

Caddy also serves the root certificate, never its key, at
`https://<site address>/.well-known/framehall/root-ca.crt` (PEM,
`application/x-pem-file`). Devices that cannot easily install a root, such
as Apple TV, use it: FRAMEHALL's apps download it on first connection, check
that the server's certificate chain leads to it, and show its fingerprint
(on a TV the short form: the first 16 hex digits, 64 bits, in groups of
four). Trust it in the app only if that fingerprint matches the installer's.
With `acme` the address answers 404.

**If the root's key leaks.** The root is valid for about ten years, and its
private key lies in `config/caddy/data/caddy/pki/authorities/local/` and in
every backup (in `config.tar`). If a copy of the data root or of a backup
reaches anyone else, whoever holds the key can pose as this server to every
device that trusts the root, until you replace it. As root, with the data
root at `/srv/framehall`:

```sh
cd /srv/framehall/config/compose
docker compose stop caddy
rm -r ../caddy/data/caddy/pki/authorities/local ../caddy/data/caddy/certificates/local
docker compose up --detach --wait --no-deps caddy
```

Delete the server certificates (`certificates/local`) together with the
authority: otherwise Caddy keeps serving its current certificate, which the
old root signed, until it renews it. When it starts, Caddy creates a new
root, and `framehall-installer diagnose` prints its fingerprint. Then remove
the old root from every device that trusted it and pair each FRAMEHALL app
again in its settings, comparing the new fingerprint. Backups made before
still hold the old root and its key: after a restore or rollback to one of
them, replace the root again. The copy also holds the database and the
service passwords; these steps cover only the certificate authority.

Core trusts forwarded headers in this mode only from the `frontend` network
(`FRAMEHALL_TRUSTED_PROXIES=${FRAMEHALL_FRONTEND_SUBNET}`), which holds only
Caddy and Core. The worker and the transcoder reach Core on `backend`, but a
forwarded header from them is ignored: Core logs and rate-limits their own
address (Security API-06). Core refuses `*` in production. Caddy replaces an
`X-Forwarded-For` header sent by a client with the client's real address, so
Core logs and rate-limits the real client. `frontend` has IPv6 off, so Caddy
always reaches Core from its address there. For the same reason, a client
that connects to Caddy over IPv6 reaches it through Docker's userland proxy,
from the bridge address of `frontend`: Core logs and rate-limits all IPv6
clients as that one address. Processes on the server itself
reach `frontend` from its bridge address, the first one of the subnet, which
Core trusts as well: anyone who can run programs on the server can set the
client address that Core logs.

**Direct port (`compose.yaml:compose.direct.yaml`).** Core is published on
`FRAMEHALL_CORE_BIND:FRAMEHALL_CORE_PORT` (default `0.0.0.0:8080`). Two uses:

- behind a reverse proxy you run yourself that terminates HTTPS: bind to
  `127.0.0.1` when the proxy runs on the same host, and list the address the
  proxy connects from in `FRAMEHALL_TRUSTED_PROXIES`. Docker forwards the
  port to Core over `frontend` (`backend` is internal), so a proxy on the
  same host reaches Core from the first address of
  `FRAMEHALL_FRONTEND_SUBNET` (`10.217.37.1` by default), not from
  `127.0.0.1`; a proxy on another machine keeps its own address;
- plain HTTP on a local network, as an explicit opt-in (ADR-0015): set
  `FRAMEHALL_COOKIE_SECURE=auto` as well. With the default `always`, Core
  refuses browser logins over plain HTTP (Backend implements the setting with
  WP-B2).

### Data root and secrets

`init-data-root.sh` creates the layout from [Storage layout](#storage-layout)
with these owners:

```
/srv/framehall/
├── config/
│   ├── compose/   compose files, caddy/Caddyfile, .env        root     0750
│   ├── secrets/   generated secrets, 0400, owned by the reader root     0755
│   ├── core/      Core configuration and setup token          10001    0750
│   └── caddy/     certificates, internal CA, Caddy state      10002    0700
├── database/                                                   999      0700
├── media/         movies, series, documentaries, music, personal  root  0755
│   └── Downloads/ import root, written by the downloader       10001    0750
├── downloads/ metadata/ profiles/ transcode/ cache/ sources/   10001    0750
├── backups/                                                    root     0700
└── logs/                                                       root     0750
```

The Compose project lives in `config/compose/`, outside everything Core can
write, so a compromised Core cannot change its own deployment.
`FRAMEHALL_MEDIA_ROOT` in `.env` moves the media library elsewhere, for
example to a mounted NAS share; Core only reads it. The media folder must
exist; `init-data-root.sh DATA_ROOT MEDIA_ROOT` then creates only its
`Downloads/` import root (10001, 0750) and refuses one that belongs to someone
else. Neither may be a symbolic link: Docker follows a link in a bind source
each time a container starts, so a linked `Downloads/` would give the
downloader whatever folder it points to. The downloader also refuses an import
root or `downloads/` that group or others may write to without the sticky
bit, because they could change a download before it is imported, so the
script refuses them too. On an SMB or NFS share, the mode the client shows
is made up by the client (`dir_mode`), so what protects the downloads is the
server: there, only the FRAMEHALL account (the one mapped to uid 10001) may
write `Downloads/`. Then mount an SMB share with `uid=10001,dir_mode=0750`
(or `dir_mode=1777`), not `dir_mode=0777`; NFS with `anonuid=10001` on the
server when it does not keep owners.

Profile pictures live in `profiles/avatars/<2 hex>/<32 hex>.jpg` (files 0600,
folders 0750, uid 10001), which only Core mounts. Versions before `profiles/`
kept them in `metadata/avatars/`, which the metadata worker can write.
`init-data-root.sh` moves them once, while `profiles/avatars/` does not
exist: regular files with one link and those names; everything else stays in
`metadata/avatars/`. `repair` runs the script with FRAMEHALL up, so it stops
the metadata worker first while a move is pending; still, nothing follows a
path through a folder a container can change: each picture is renamed
into `.profiles-moving/` in the data root, which only root can reach, checked
there and copied into a new file of uid 10001 with mode 0600; the finished
tree takes the place of `profiles/avatars/` with one rename. An interrupted
move goes on at the next run, and `framehall-installer diagnose` names a
leftover `.profiles-moving/`. Restoring an older backup without `profiles/`
onto the installed version moves its pictures the same way.

Core decodes an uploaded profile picture in a short-lived child process that
locks itself with Landlock. The kernel must have Landlock active (Linux 5.13
or later with `landlock` in `/sys/kernel/security/lsm`); the installer warns
when it is missing, and uploads then fail while everything else works. Core
keeps Docker's default seccomp profile, which allows the Landlock calls; do
not give it `seccomp=unconfined` or a profile without them.

| Secret file | Read by | Content |
| --- | --- | --- |
| `postgres_password` | PostgreSQL (999) | Database password |
| `database_url` | Core (10001) | `postgresql+asyncpg://framehall:<password>@postgres:5432/framehall` |
| `valkey.conf` | Valkey (999) | `requirepass <password>`, persistence off |
| `redis_url` | Core (10001) | `redis://:<password>@valkey:6379/0` |
| `<service>_db_password` | migrate (10001) | Password of the service's database role `framehall_<service>` |
| `<service>_database_url` | that service (10001) | `postgresql+asyncpg://framehall_<service>:<password>@postgres:5432/framehall` |
| `<service>_redis_url` | that service (10001) | `redis://<service>:<password>@valkey:6379/0` |
| `valkey_users.conf` | Valkey (999) | The services' Valkey users: each password's SHA-256 and what the user may do |
| `tmdb_api_key` | Core and the metadata worker (10001) | The TMDB API key or read access token; created empty, which means no key |

`<service>` is `downloader`, `worker`, `subscriptions`, `transcoder` or
`metadata`: the services that handle input from outside, and the subscription
cycle, which holds the Source Manager rights the worker no longer has. The
downloader fetches from the internet, the worker runs FFprobe and the
transcoder FFmpeg on every file, downloaded ones included, and the metadata
worker parses what the providers answer. None of them gets the database owner's URL (a superuser of the
bundled PostgreSQL) or Valkey's default user (Security DL-1, CONT-06): Compose
mounts only the service's own two URLs into it (and the TMDB key into the
metadata worker), and `migrate` gives each role its password from
`<service>_db_password` on every start. The migrations create the roles and
grant each one only the tables its jobs use; docs/DATABASE.md, "Database
roles", lists them. `init-data-root.sh` writes `valkey_users.conf` again on
every run from the `<service>_redis_url` files, so the users' permissions
come from the deployment bundle, and an update adds the users a new version
needs (the update runs the script with FRAMEHALL stopped). No service user
may publish on the event bus, whose messages name their audience, and none
may read or write keys. Each may wake the job queues
(`framehall:jobs:wake`) and publish short hints with ids on its own queues'
channels, `framehall:hints:<queue>:<db>`: `worker` on `media`,
`subscriptions` on `default`, `transcoder` on `transcode` and `copies`,
`metadata` on `metadata`. Core reads the rows those ids name and builds the
events itself.

The downloader's role `framehall_downloader` may use the job tables and read
and mark libraries, and cannot read accounts, sessions, profiles or playback.
Its Valkey user may only
publish and subscribe on the job wake-up channel `framehall:jobs:wake` and
answer `PING`: no keys, no other channel (the event bus included, because its
messages name their audience) and no administration commands. Valkey loads
the user from `valkey_users.conf` with `--include`.

Each password is 256 bits from `/dev/urandom`. The TMDB key is the only
secret the script does not generate: it creates the file empty. Secrets never appear in `.env`,
the Compose files, environment variables or command lines; Compose mounts the
files under `/run/secrets/`. The script only creates what is missing, never
changes an existing file (except `valkey_users.conf`, see above) and refuses
to run when only one file of a pair exists, because a new password would no
longer match the other half. It is safe to run again.

### Metadata providers

After each scan of a movie or show library, the metadata worker matches new
items at TMDB and TVmaze and fetches their details, cast and artwork. TVmaze
needs no key and covers shows. TMDB covers movies and shows and needs a key,
free with an account at themoviedb.org under Settings, API: preferably the
API read access token (the long one that starts with `eyJ`, sent as a bearer
header), else the 32-character API key. Without a key, only shows are
matched. Settings in `.env`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `FRAMEHALL_METADATA_PROVIDERS` | `tmdb,tvmaze` | Providers asked, in order; empty turns matching off |
| `FRAMEHALL_METADATA_LANGUAGE` | `en` | Language of titles and overviews: `de` or `de-DE` |
| `FRAMEHALL_METADATA_COUNTRY` | `US` | Country whose age ratings apply: `DE` gives FSK ratings |
| `FRAMEHALL_SEARCH_LOOKUPS` | `true` | Search suggestions may look typed words up at the providers; `false` keeps searches on this server |

Search: words typed into a search with suggestions may be looked up at TMDB
and TVmaze. To keep searches on this server, set
`FRAMEHALL_SEARCH_LOOKUPS=false` in `config/compose/.env` and run
`docker compose up -d` there. The installer says so at the end of an
installation and an update while the lookups and the providers are on.

The installer writes language and country from the locale it runs in
(`LC_ALL`, `LC_MESSAGES`, then `LANG`, for example `de_DE.UTF-8` gives `de-DE`
and `DE`), or from `--metadata-language` and `--metadata-country` with
`--yes`. Core and every worker get the same values.

The installer writes `.env` from its settings at every installation, repair
and update. Lines that set a variable it does not manage, such as
`FRAMEHALL_SEARCH_LOOKUPS`, `FRAMEHALL_METADATA_PROVIDERS` or a memory limit,
are the administrator's own: they stay, below the comment "Kept from the
previous .env". A variable it manages, such as `FRAMEHALL_IMAGE` or a
subnet, comes from its settings; change those with the installer.

The installer asks for the key, or takes it with `--tmdb-key-file`. To add or
change it later, run `sudo framehall-installer tmdb-key --yes`: it asks for
the key without showing it, replaces `config/secrets/tmdb_api_key` (owner
uid 10001, mode 0400) and restarts Core and the metadata worker; `--remove`
empties the file. Type or paste the key at the prompt, or give `--file`;
`echo <key> | ...` would leave it in the shell history. Delete a key file
after use.

Without the installer, write the key into the existing file, which keeps its
owner and mode, and recreate the two services that read it: they read the key
only when they start, and a plain `docker compose up` leaves them running
because their configuration did not change. As root, with the data root at
`/srv/framehall` (the key is not shown and stays out of the shell history):

```sh
cd /srv/framehall/config/compose
stty -echo; printf 'TMDB key: '; read -r key; stty echo; echo
printf '%s\n' "$key" > ../secrets/tmdb_api_key; unset key
docker compose up --detach --wait --no-deps --force-recreate core metadata
```

Core refuses to start with a value that is neither a TMDB API key nor a read
access token, without repeating it in the message. An empty file turns TMDB
off again.

### Manual setup

Without the installer, as root on a Debian host with Docker Engine and the
Compose plugin, from a checkout of the repository (the installer performs the
same steps):

```sh
repo=$PWD    # the checkout
docker build --tag framehall-core:local --file "$repo/core/Dockerfile" "$repo"
"$repo/deploy/scripts/init-data-root.sh" /srv/framehall

cd /srv/framehall/config/compose
cp "$repo/deploy/compose.yaml" "$repo/deploy/compose.caddy.yaml" \
    "$repo/deploy/compose.direct.yaml" .
mkdir -p caddy && cp "$repo/deploy/caddy/Caddyfile" caddy/
cp "$repo/deploy/.env.example" .env
# In .env: FRAMEHALL_IMAGE=framehall-core:local, FRAMEHALL_SITE_ADDRESS and
# FRAMEHALL_TLS_DEFAULT_NAME (for example: framehall.lan, 192.168.1.20 and
# 192.168.1.20).

docker compose up --detach --wait
docker compose ps
```

Run `docker compose` inside `config/compose/`: Compose reads `.env` and the
`COMPOSE_FILE` list from the working directory. `docker compose down` stops
and removes the containers; all data stays in the data root.

### Testing the stack

[`deploy/tests/compose-stack-test.sh`](../deploy/tests/compose-stack-test.sh)
prepares a throwaway data root, installs the project into it as above and
checks:

- direct mode: the migrations run once, Core becomes healthy and every
  readiness check is `ok`; a client on the host reaches Core from the first
  address of `FRAMEHALL_FRONTEND_SUBNET`; Core, the worker, the transcoder, PostgreSQL and
  Valkey run as their own non-root users with read-only root filesystems, no
  capabilities and `no-new-privileges`; PostgreSQL, Valkey, the worker and
  the transcoder are not published; Valkey refuses commands without its
  password; the worker starts on the `media` queue, the subscription cycle
  on `default` and the transcoder on `transcode`, all three only on the
  `backend` network, the worker and the transcoder running FFprobe and
  FFmpeg; the downloader starts on `sources`, is only on
  `downloader-backend` (internal, shared only with PostgreSQL and Valkey) and
  `downloader-gateway` (internal), reaches PostgreSQL and Valkey but cannot
  resolve or connect to Core or the other workers, writes `downloads/` and
  `sources/`, sees only `Downloads/` of the media
  folder, is limited to 512 processes and 2 GiB of memory without swap, has
  the media and import roots but no proxy or cookie settings, joins no
  language versions unless `.env` says so, and can swap two names in the
  import root in one step (`RENAME_EXCHANGE`, which a join needs); a file the
  downloader writes into the import root reads back in Core, which cannot
  write there; the transcoder is limited to 1024 processes and 8 GiB of
  memory without swap; a file the transcoder writes into `transcode/` reads
  back in Core, which cannot write there; Core, the worker and the
  transcoder read the same file in the media folder at
  `/srv/framehall/media` and cannot write there;
- the egress gateway (Security DL-2): it is the only container on `egress`
  (not internal); `downloader-gateway` is internal, holds only the downloader
  and the gateway and has exactly the subnet the gateway serves; the gateway
  runs hardened as uid 10001, unpublished, without mounts, secrets or
  settings other than its own, with at most 64 processes and 128 MiB without
  swap, and is healthy; the downloader has no default route (the gateway
  has one), a direct connection fails with "network unreachable", public
  names do not resolve and the gateway's name does; Core and the metadata
  worker cannot connect to the gateway; through the gateway, the host's
  bridge addresses, Core's addresses and `169.254.169.254` are refused with
  `address_not_allowed` and ports other than 80 and 443 with
  `port_not_allowed`, while a public address on port 443 is let through;
- a row written before `docker compose down` is still there after the next
  `up`;
- managed HTTPS mode: Core is not published; Caddy runs hardened as uid
  10002; `/health/ready` answers over HTTPS with a certificate from the
  internal CA, by IP address (no server name sent) and by host name; plain
  HTTP redirects to HTTPS; a client's own `X-Forwarded-For` does not reach
  Core's access log; `frontend` is IPv4-only, has the subnet from `.env` and
  holds only Caddy and Core, which trusts forwarded headers from that subnet
  alone, so the worker's forged `X-Forwarded-For` is logged with the worker's
  own address; after the steps for a leaked root key, Caddy has a new
  root, serves it at the download address, and the old root no longer
  verifies the server;
- the metadata worker starts on the `metadata` queue, only on
  `metadata-backend` (internal, shared only with PostgreSQL and Valkey) and
  `metadata-egress` (not internal, no other service), cannot resolve or
  connect to the downloader, Core or the other workers on any of their
  addresses, mounts only `metadata/` and its secrets `metadata_database_url`,
  `metadata_redis_url` and `tmdb_api_key` (empty after the installation), writes
  artwork that Core reads, has no proxy settings, at most 128 processes, 512
  MiB of memory without swap, a `/tmp` tmpfs and 45 seconds to stop; Core
  and the metadata worker read the TMDB key, the worker, the subscription
  cycle, the transcoder and the downloader do not have it; Core, the worker
  and the metadata worker see the same metadata settings;
- own roles (Security CONT-06): the worker, the subscription cycle, the
  transcoder and the metadata worker each have exactly their own two URL
  secrets (and the metadata worker the TMDB key), are connected to
  PostgreSQL as `framehall_<service>`, a role without superuser-like powers
  that cannot read password hashes, session token hashes or audit details and
  cannot run `COPY ... TO PROGRAM`; their Valkey users may publish on
  `framehall:jobs:wake` and their own hint channels and get `NOPERM` for the
  event bus, other queues' hint channels, keys, `CONFIG`, `FLUSHALL` and
  `ACL`, and Valkey's ACL log holds no refusal of what they did; the
  subscription cycle mounts only its secrets, is limited to 128 processes
  and 512 MiB without swap, and has the import root setting, which the
  worker no longer has; a library created over the API is scanned by the
  worker, and the end of the scan (`library.updated`) and its finished job
  (`jobs.changed`) reach an app's event socket, built by Core from the
  worker's hints; no worker logged a refused hint or event;
- the four internal networks are in gateway mode `isolated` with IPv6 off,
  and the host has no address on their bridges (the test refuses an Engine
  older than 28.0); the downloader, the worker and the transcoder have no
  IPv6 address but the loopback's; a listener
  on all of the host's addresses, which the gateway reaches over `egress`,
  is reachable from neither the downloader, the worker, the transcoder nor
  the metadata worker over an internal network;
- the downloader's own credentials: only its two URLs are mounted;
  `migrate` gave its database role a password; it connects as
  `framehall_downloader`, can read `jobs` and cannot read `users`,
  `auth_sessions`, `profiles` or `playback_sessions`; Valkey refused nothing
  the running worker did, and the downloader's user may publish and
  subscribe on `framehall:jobs:wake` and gets `NOPERM` for the event bus,
  other channels, keys, `KEYS`, `CONFIG`, `FLUSHALL` and `ACL`;
- `init-data-root.sh` run again creates and changes nothing, and refuses a
  lone half of a secret pair; with a media folder elsewhere it creates only
  that folder's `Downloads/` (10001, 0750) and no `media/` in the data root,
  and refuses a missing, read-only or linked media folder, a `Downloads/`
  that belongs to root or is a link to a folder of uid 10001, a
  `Downloads/` with mode 0777 (but accepts 1777) and a `downloads/` with
  mode 0770.

```sh
deploy/tests/compose-stack-test.sh                                # build and test
FRAMEHALL_IMAGE=framehall-core:dev deploy/tests/compose-stack-test.sh   # test an existing image
```

It needs root or `sudo`, because the data root belongs to the container
users. CI runs it after the image smoke test on amd64 and arm64, and checks
the Compose files with the settings template in both access modes and the
Caddyfile (formatting and `caddy validate` for both issuers).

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
