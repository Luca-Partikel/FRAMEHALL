# Media Engine tests against the media tools of a built Core image. CI only
# (Deploy workflow); never published.
#
# Adds the locked test dependencies and core/tests to the image in a separate
# virtual environment and runs tests/media as the image user. The tests then
# use the FFmpeg, FFprobe and fonts that production uses, which can differ
# from the FFmpeg on the CI runner (Debian 13 ships FFmpeg 7.1, Ubuntu 24.04
# ships 6.1). Build with core/ as the context:
#
#   docker build -f deploy/tests/media-tests.Dockerfile \
#       --build-arg CORE_IMAGE=framehall-core:smoke-test \
#       --tag framehall-media-tests core/
#   docker run --rm --network none --read-only --tmpfs /tmp:rw,exec framehall-media-tests
#
# The tmpfs needs exec because some tests run fake tools they write to /tmp
# (Docker mounts a tmpfs noexec by default). Arguments after the image name
# replace the test selection (tests/media without tests/media/streaming).
#
# tests/media/streaming plays real sessions through the API and the transcode
# worker, so it needs PostgreSQL and Redis; the container has no network. Those
# tests run in the Core workflow, against the runner's FFmpeg.

ARG CORE_IMAGE=framehall-core:smoke-test
ARG UV_IMAGE=docker.io/astral/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af

FROM ${UV_IMAGE} AS uv

FROM ${CORE_IMAGE}

USER root
COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.13 \
    UV_PROJECT_ENVIRONMENT=/opt/framehall-tests/venv

WORKDIR /opt/framehall-tests/src
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY migrations ./migrations
COPY tests ./tests
RUN uv sync --locked --no-cache

# Media tools are required (a missing tool fails instead of skipping), and
# generated test media goes to the tmpfs because the root filesystem is
# read-only.
ENV FRAMEHALL_TEST_REQUIRE_MEDIA_TOOLS=1 \
    FRAMEHALL_TEST_MEDIA_DIR=/tmp/framehall-test-media

USER 10001:10001
HEALTHCHECK NONE
ENTRYPOINT ["/opt/framehall-tests/venv/bin/python", "-m", "pytest", "-p", "no:cacheprovider"]
CMD ["tests/media", "--ignore=tests/media/streaming"]
