# FRAMEHALL Core container image.
#
# One image for both process types (ADR-0003):
#   framehall serve    API server (default command)
#   framehall migrate  apply database migrations, then exit
#   framehall worker   job worker (the worker service in deploy/compose.yaml)
#
# Build from the repository root:
#   docker build -t framehall-core:dev core/
#
# Design and run options: docs/DEPLOYMENT.md ("Core image"). Base images are
# pinned by digest; update tag and digest together.

ARG PYTHON_IMAGE=docker.io/library/python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ARG UV_IMAGE=docker.io/astral/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af
# Deno's official image that holds only the deno binary (linux/amd64 and arm64).
ARG DENO_IMAGE=docker.io/denoland/deno:bin-2.9.8@sha256:b507583d3c68ba69f3ed2ce5969ae5b8b70f43421c781279c7aea06435263543

FROM ${UV_IMAGE} AS uv
FROM ${DENO_IMAGE} AS deno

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
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --locked --no-dev --no-editable --no-install-project

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY migrations ./migrations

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
