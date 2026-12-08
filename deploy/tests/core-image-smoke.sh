#!/bin/sh
# Smoke test for the FRAMEHALL Core image (WP-I2).
#
# Builds core/Dockerfile (or uses FRAMEHALL_IMAGE), starts PostgreSQL and
# Valkey with deploy/tests/compose.core-image.yaml, applies the migrations
# with the image, starts Core with production hardening and checks:
#   - the container health check reports healthy,
#   - GET /health/ready returns 200 with every check "ok",
#   - GET /health/live and GET /api/v1/system/info answer,
#   - Core runs as uid 10001 with a read-only root filesystem,
#   - the media tools work as the container user with a read-only root
#     filesystem (deploy/tests/media-tools-check.sh: FFmpeg and FFprobe,
#     encoders, tone mapping, subtitle burn-in with a font, HLS),
#   - deno runs scripts the way yt-dlp starts it, without permissions
#     (deploy/tests/js-runtime-check.sh),
#   - the built Studio is in /opt/framehall/studio, root's and only readable
#     by the container user, and Core serves it from / with its security
#     headers (deploy/tests/studio-check.sh).
#
# Usage: deploy/tests/core-image-smoke.sh
# Needs: docker with the compose plugin, curl, python3. Leaves nothing
# behind: containers, network and volumes are removed on exit.
set -eu

repo=$(cd "$(dirname "$0")/../.." && pwd)
compose_file="$repo/deploy/tests/compose.core-image.yaml"
project="framehall-image-test-$$"

log() { printf '==> %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

compose() { docker compose -p "$project" -f "$compose_file" "$@"; }

if [ -z "${FRAMEHALL_IMAGE:-}" ]; then
    FRAMEHALL_IMAGE=framehall-core:smoke-test
    log "building $FRAMEHALL_IMAGE from core/Dockerfile"
    docker build --tag "$FRAMEHALL_IMAGE" --file "$repo/core/Dockerfile" \
        --build-arg REVISION="$(git -C "$repo" rev-parse HEAD 2>/dev/null || echo unknown)" \
        "$repo"
fi
export FRAMEHALL_IMAGE

# A fresh random password for every run; never a fixed default. The database
# URL reaches Core as a secret file (FRAMEHALL_DATABASE_URL_FILE). The file
# must be readable by the container user; its directory is private to us.
secrets_dir=$(mktemp -d)
FRAMEHALL_TEST_DB_PASSWORD=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
FRAMEHALL_TEST_DATABASE_URL_FILE="$secrets_dir/database_url"
printf 'postgresql+asyncpg://framehall:%s@postgres:5432/framehall\n' \
    "$FRAMEHALL_TEST_DB_PASSWORD" > "$FRAMEHALL_TEST_DATABASE_URL_FILE"
chmod 0644 "$FRAMEHALL_TEST_DATABASE_URL_FILE"
export FRAMEHALL_TEST_DB_PASSWORD FRAMEHALL_TEST_DATABASE_URL_FILE

cleanup() {
    status=$?
    if [ "$status" -ne 0 ]; then
        log "logs of the failed run"
        compose logs --no-color || true
    fi
    log "removing the test stack"
    compose down --volumes --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$secrets_dir"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

compose config --quiet

log "image: $FRAMEHALL_IMAGE ($(docker image inspect --format '{{.Size}}' "$FRAMEHALL_IMAGE") bytes)"

# run_check SCRIPT: a check script from deploy/tests inside the image, as the
# container user, with no network and a read-only root filesystem.
run_check() {
    docker run --rm --network none --read-only --tmpfs /tmp \
        --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges:true \
        --volume "$repo/deploy/tests/$1:/opt/checks/$1:ro" \
        --entrypoint sh "$FRAMEHALL_IMAGE" "/opt/checks/$1"
}

log "checking the media tools as the container user (no network, read-only root)"
run_check media-tools-check.sh

log "checking the JavaScript runtime as the container user"
run_check js-runtime-check.sh

log "checking the built Studio in /opt/framehall/studio"
# shellcheck disable=SC2016 # expanded inside the container
docker run --rm --network none --read-only --user 10001:10001 --cap-drop ALL \
    --entrypoint sh "$FRAMEHALL_IMAGE" -c '
set -eu
dir=/opt/framehall/studio
grep -q "<div id=\"root\"></div>" "$dir/index.html"
ls "$dir"/assets/index-*.js "$dir"/assets/index-*.css >/dev/null
[ -z "$(find "$dir" ! -user 0 -o -perm /022 -o -type l)" ] \
    || { echo "files in $dir that are not root'"'"'s, writable by others or links"; exit 1; }
echo "Studio: $(find "$dir" -type f | wc -l) files in $dir, root'"'"'s, read-only"
' || fail "the image does not hold the built Studio as expected"

log "starting PostgreSQL and Valkey"
compose up --detach --wait --wait-timeout 120 postgres valkey

log "applying migrations with the image"
compose run --rm migrate

log "starting Core and waiting for the container health check"
compose up --detach --wait --wait-timeout 120 core

health=$(docker inspect --format '{{.State.Health.Status}}' "$(compose ps --quiet core)")
[ "$health" = healthy ] || fail "container health is '$health', expected 'healthy'"

port=$(compose port core 8080 | sed 's/.*://')
base="http://127.0.0.1:${port}"

log "GET /health/ready"
ready=$(curl --fail --silent --show-error --max-time 10 "$base/health/ready")
printf '%s\n' "$ready"
printf '%s' "$ready" | python3 -c '
import json, sys
body = json.load(sys.stdin)
assert body["status"] == "ready", body
assert body["checks"] and all(c["status"] == "ok" for c in body["checks"].values()), body
' || fail "/health/ready did not report every check ok"

log "GET /health/live"
curl --fail --silent --show-error --max-time 10 "$base/health/live"
printf '\n'

log "GET /api/v1/system/info"
curl --fail --silent --show-error --max-time 10 "$base/api/v1/system/info"
printf '\n'

log "GET / and the Studio files (deploy/tests/studio-check.sh)"
sh "$repo/deploy/tests/studio-check.sh" "$base" || fail "Core does not serve Studio as expected"

log "checking the runtime user and the read-only root filesystem"
uid=$(compose exec -T core id -u)
[ "$uid" = 10001 ] || fail "Core runs as uid $uid, expected 10001"
if compose exec -T core sh -c 'touch /opt/framehall/write-test' 2>/dev/null; then
    fail "the root filesystem is writable"
fi

log "PASS: the Core image is healthy and ready"
