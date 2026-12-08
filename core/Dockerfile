# FRAMEHALL Core container image.
#
# One image for both process types (ADR-0003):
#   framehall serve    API server and the Studio web interface (default command)
#   framehall migrate  apply database migrations, then exit
#   framehall worker   job worker (the worker service in deploy/compose.yaml)
#
# Build from the repository root, which holds core/ and studio/:
#   docker build --file core/Dockerfile --tag framehall-core:dev .
# core/Dockerfile.dockerignore lets only what the image needs into the build.
#
# Design and run options: docs/DEPLOYMENT.md ("Core image"). Base images are
# pinned by digest; update tag and digest together.

ARG PYTHON_IMAGE=docker.io/library/python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ARG UV_IMAGE=docker.io/astral/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af
# Deno's official image that holds only the deno binary (linux/amd64 and arm64).
ARG DENO_IMAGE=docker.io/denoland/deno:bin-2.9.8@sha256:b507583d3c68ba69f3ed2ce5969ae5b8b70f43421c781279c7aea06435263543
# Node 22 (studio/package.json: node >= 22.12, as in CI), only to build Studio.
ARG NODE_IMAGE=docker.io/library/node:22-trixie-slim@sha256:f0960f8dc047f358e3fb428f36ccba21732194fa5f0cac849f401e63e62fb9e6

FROM ${UV_IMAGE} AS uv
FROM ${DENO_IMAGE} AS deno

# --- studio: build the web interface into static files ------------------------
# Node is needed only here; the image holds the files it builds. They are the
# same on every architecture, so this stage runs on the build machine's own
# platform. Type checks and tests run in Studio's CI, not here.
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS studio

ENV npm_config_audit=false \
    npm_config_fund=false \
    npm_config_update_notifier=false

WORKDIR /src

# Dependencies first, exactly as locked, without their install scripts.
RUN --mount=type=cache,target=/root/.npm \
    --mount=type=bind,source=studio/package.json,target=package.json \
    --mount=type=bind,source=studio/package-lock.json,target=package-lock.json \
    npm ci --ignore-scripts

COPY studio/ ./
RUN ./node_modules/.bin/vite build

# --- build: resolve the locked dependencies into a virtual environment -------
FROM ${PYTHON_IMAGE} AS build

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.13 \
    UV_PROJECT_ENVIRONMENT=/opt/framehall/venv

WORKDIR /src

# Dependencies first, so this layer is reused while only application code changes.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=core/pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=core/uv.lock,target=uv.lock \
    uv sync --locked --no-dev --no-editable --no-install-project

COPY core/pyproject.toml core/uv.lock core/README.md ./
COPY core/src ./src
COPY core/migrations ./migrations

# Non-editable install: the package (with its migrations) is copied into the
# virtual environment, so the runtime stage needs no source tree.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# --- runtime ------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

ARG VERSION=dev
ARG REVISION=unknown

LABEL org.opencontainers.image.title="FRAMEHALL Core" \
      org.opencontainers.image.description="FRAMEHALL server and worker. Your Personal Cinema." \
      org.opencontainers.image.url="https://framehall.de" \
      org.opencontainers.image.source="https://github.com/Luca-Partikel/FRAMEHALL" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"

# Fixed, unprivileged ids. Deployments may run the container with another
# --user (for example the owner of /srv/framehall on the host); the image
# does not depend on a passwd entry.
RUN groupadd --system --gid 10001 framehall \
    && useradd --system --uid 10001 --gid framehall --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin framehall \
    && install -d -o framehall -g framehall -m 0750 /srv/framehall

# Media tools: the Media Engine runs ffprobe and ffmpeg from PATH. Debian's
# FFmpeg (7.1 in trixie) brings x264, x265, libvpx, SVT-AV1, Opus, LAME, zimg
# (tone mapping), libass (subtitle burn-in) and Chromaprint (audio
# fingerprints for intro and credits detection); DejaVu is the font libass
# finds through fontconfig. The font cache is built here, because the
# container user cannot write one at run time (read-only root filesystem, no
# home directory). Package versions follow the base image's Debian release
# and its security updates at build time, so they are not pinned one by one.
# deploy/tests/media-tools-check.sh checks all of this in the built image.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        ffmpeg \
        fontconfig \
        fonts-dejavu-core \
    && fc-cache --force --system-only \
    && rm -rf /var/lib/apt/lists/*

# JavaScript runtime for the YouTube provider: yt-dlp solves YouTube's
# JavaScript challenges in deno, which it starts without network, file,
# environment or process permissions. deno needs no home directory or cache
# for that, and writes nothing. deploy/tests/js-runtime-check.sh checks it.
COPY --from=deno /deno /usr/local/bin/deno

COPY --from=build /opt/framehall/venv /opt/framehall/venv

# Studio: root's files, only read by the container user. Core serves them from
# / when FRAMEHALL_STUDIO_DIR names this folder; Compose sets it for the core
# service alone, so the workers and the egress gateway do not get it.
COPY --from=studio /src/dist /opt/framehall/studio

# Health check without extra packages (no curl in the slim base). Proxies from
# the environment are ignored: the check always talks to the local process.
COPY --chmod=0755 <<'EOF' /usr/local/bin/framehall-healthcheck
#!/usr/local/bin/python3
"""Exit 0 when FRAMEHALL answers its readiness endpoint with 200, else 1."""
import os
import sys
import urllib.error
import urllib.request

url = os.environ.get("FRAMEHALL_HEALTHCHECK_URL", "http://127.0.0.1:8080/health/ready")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(url, timeout=4) as response:
        sys.exit(0 if response.status == 200 else 1)
except (urllib.error.URLError, OSError) as exc:
    print(f"healthcheck failed: {exc}", file=sys.stderr)
    sys.exit(1)
EOF

ENV PATH=/opt/framehall/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DENO_NO_UPDATE_CHECK=1 \
    FRAMEHALL_ENVIRONMENT=production

WORKDIR /opt/framehall
USER 10001:10001
EXPOSE 8080

# Readiness (PostgreSQL, Redis, schema version). Worker containers override
# this check in Compose because they serve no HTTP.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s --retries=3 \
    CMD ["framehall-healthcheck"]

ENTRYPOINT ["framehall"]
CMD ["serve"]
