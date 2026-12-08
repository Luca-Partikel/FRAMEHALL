# Shared by the end-to-end scripts in this directory; sourced, not run.
# They install FRAMEHALL for real, as root, on a DISPOSABLE machine.
# shellcheck shell=sh

log() { printf '\n==> %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

[ "${FRAMEHALL_E2E_DISPOSABLE:-}" = yes ] ||
    fail "this test installs and removes FRAMEHALL; set FRAMEHALL_E2E_DISPOSABLE=yes on a disposable machine"
[ "$(id -u)" -eq 0 ] || fail "run as root"

repo=$(cd "$(dirname "$0")/../../.." && pwd)
image=${FRAMEHALL_IMAGE:-framehall-core:local}
data_root=/srv/framehall-e2e
state=/var/lib/framehall-installer/state.json
install_log=/var/log/framehall-installer.log
# shellcheck disable=SC2034 # used by the scripts that source this file
ca=$data_root/config/caddy/data/caddy/pki/authorities/local/root.crt
work=$(mktemp -d)

[ ! -e "$state" ] || fail "$state exists: this machine already has an installation"
[ ! -e "$data_root" ] || fail "$data_root exists"
docker image inspect "$image" >/dev/null 2>&1 ||
    fail "image $image is missing; build it: docker build --tag $image --file core/Dockerfile ."

# The installer from this checkout; the unattended mode needs no packages.
framehall_installer() {
    PYTHONPATH="$repo/installer/src" PYTHONDONTWRITEBYTECODE=1 \
        python3 -m framehall_installer "$@"
}

installer() {
    framehall_installer install --deploy-dir "$repo/deploy" "$@"
}

remove_installation() {
    if [ -f "$data_root/config/compose/compose.yaml" ]; then
        (cd "$data_root/config/compose" && docker compose down --volumes --remove-orphans) \
            >/dev/null 2>&1 || true
    fi
    rm -rf "$data_root" "$(dirname "$state")" "$install_log" /srv/framehall-e2e-media
}

# Extra cleanup for a script: set e2e_cleanup to a function name.
e2e_cleanup=
cleanup() {
    status=$?
    if [ "$status" -ne 0 ] && [ -f "$data_root/config/compose/compose.yaml" ]; then
        log "state of the failed run"
        (cd "$data_root/config/compose" && docker compose ps --all && docker compose logs --tail 40) || true
        [ -f "$install_log" ] && tail -n 40 "$install_log"
    fi
    if [ "${FRAMEHALL_E2E_KEEP:-}" != 1 ]; then
        remove_installation
        [ -z "$e2e_cleanup" ] || "$e2e_cleanup"
    fi
    rm -rf "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# check_ready URL [curl options]: GET /health/ready must report "ready".
check_ready() {
    url=$1
    shift
    body=$(curl --fail --silent --show-error --max-time 10 --noproxy '*' "$@" "$url") ||
        fail "GET $url failed"
    printf '%s' "$body" | python3 -c '
import json, sys
body = json.load(sys.stdin)
assert body["status"] == "ready", body
' || fail "GET $url is not ready: $body"
    printf 'ready: %s\n' "$url"
}

# check_state STATUS [CORE_IMAGE]
check_state() {
    python3 - "$state" "$1" "${2:-}" <<'PY' || fail "state file check"
import json, sys
path, expected, image = sys.argv[1], sys.argv[2], sys.argv[3]
state = json.load(open(path))
assert state["status"] == expected, state
assert not image or state["settings"]["core_image"] == image, state
PY
    [ "$(stat -c %a "$state")" = 600 ] || fail "$state is not mode 600"
    [ "$(stat -c %a "$install_log")" = 600 ] || fail "$install_log is not mode 600"
}
