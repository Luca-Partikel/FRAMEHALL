#!/bin/sh
# End-to-end test of the installer on a DISPOSABLE machine (WP-I6).
#
# It installs FRAMEHALL for real, as root, and removes it again at the end:
#   1. unattended installation with HTTPS (Caddy's internal CA), checked with
#      curl against the CA under a host name and the IP address
#   2. a second installation is refused
#   3. an interrupted installation continues with --resume
#   4. direct mode with plain HTTP and an existing media directory, and a
#      server name with $ and # that Compose must pass on literally
#   5. a data directory that another user owns is refused before any change
# Every run checks the state file, the log file and that the setup token,
# when Core creates one, reaches neither the log nor the unattended output.
#
# Usage (as root, on a VM or a CI runner you can throw away):
#   docker build --tag framehall-core:local core/
#   FRAMEHALL_E2E_DISPOSABLE=yes installer/tests/e2e/install-on-this-machine.sh
#
# Environment: FRAMEHALL_IMAGE (default framehall-core:local),
# FRAMEHALL_E2E_KEEP=1 keeps the last installation for inspection.
# Needs: docker with the compose plugin, python3 (3.11 or later), curl.
# The procedure for VMs is in docs/INSTALLATION.md ("Testing the installer").
set -eu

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
ca=$data_root/config/caddy/data/caddy/pki/authorities/local/root.crt
work=$(mktemp -d)

[ ! -e "$state" ] || fail "$state exists: this machine already has an installation"
[ ! -e "$data_root" ] || fail "$data_root exists"
docker image inspect "$image" >/dev/null 2>&1 ||
    fail "image $image is missing; build it: docker build --tag $image core/"

# The installer from this checkout; the unattended mode needs no packages.
installer() {
    PYTHONPATH="$repo/installer/src" PYTHONDONTWRITEBYTECODE=1 \
        python3 -m framehall_installer install --deploy-dir "$repo/deploy" "$@"
}

remove_installation() {
    if [ -f "$data_root/config/compose/compose.yaml" ]; then
        (cd "$data_root/config/compose" && docker compose down --volumes --remove-orphans) \
            >/dev/null 2>&1 || true
    fi
    rm -rf "$data_root" "$(dirname "$state")" "$install_log" /srv/framehall-e2e-media
}

cleanup() {
    status=$?
    if [ "$status" -ne 0 ] && [ -f "$data_root/config/compose/compose.yaml" ]; then
        log "state of the failed run"
        (cd "$data_root/config/compose" && docker compose ps --all && docker compose logs --tail 40) || true
        [ -f "$install_log" ] && tail -n 40 "$install_log"
    fi
    if [ "${FRAMEHALL_E2E_KEEP:-}" != 1 ]; then
        remove_installation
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

check_state() {
    python3 - "$state" "$1" <<'PY' || fail "state file check"
import json, sys
path, expected = sys.argv[1], sys.argv[2]
state = json.load(open(path))
assert state["status"] == expected, state
PY
    [ "$(stat -c %a "$state")" = 600 ] || fail "$state is not mode 600"
    [ "$(stat -c %a "$install_log")" = 600 ] || fail "$install_log is not mode 600"
}

# check_token_not_shown OUTPUT: the token stays in its file (root only).
check_token_not_shown() {
    token_file=$data_root/config/core/setup-token
    if [ ! -f "$token_file" ]; then
        echo "no setup token (Core has no first-run setup yet or setup is done)"
        return 0
    fi
    token=$(cat "$token_file")
    [ -n "$token" ] || fail "$token_file is empty"
    if grep -qF "$token" "$install_log"; then fail "the setup token is in $install_log"; fi
    if grep -qF "$token" "$1"; then fail "the setup token is in the unattended output"; fi
    grep -qF "Setup token: in $token_file" "$1" || fail "the output does not name $token_file"
    echo "setup token kept in $token_file, not printed or logged"
}

log "1. unattended installation with HTTPS"
installer --yes --data-root "$data_root" --image "$image" \
    --site-address framehall.test --site-address 127.0.0.1 | tee "$work/install.out"
grep -q '^FRAMEHALL is installed and ready\.$' "$work/install.out" || fail "no success message"
check_state complete
check_ready https://framehall.test/health/ready --cacert "$ca" --resolve framehall.test:443:127.0.0.1
check_ready https://127.0.0.1/health/ready --cacert "$ca"
[ "$(curl --silent --noproxy '*' -o /dev/null -w '%{http_code}' http://127.0.0.1/)" = 308 ] ||
    fail "HTTP does not redirect to HTTPS"
check_token_not_shown "$work/install.out"

log "2. a second installation is refused"
if installer --yes --data-root "$data_root" --image "$image" >"$work/again.out" 2>&1; then
    fail "a second installation was not refused"
fi
grep -q 'already installed' "$work/again.out" || fail "refusal without a reason"
echo "refused: $(grep 'already installed' "$work/again.out")"

log "3. an interrupted installation continues with --resume"
(cd "$data_root/config/compose" && docker compose stop) >/dev/null 2>&1
python3 - "$state" <<'PY'
import json, sys
path = sys.argv[1]
state = json.load(open(path))
state.update(status="failed", completed_steps=state["completed_steps"][:2],
             message="interrupted by the end-to-end test")
json.dump(state, open(path, "w"))
PY
installer --resume | tee "$work/resume.out"
grep -q "unchanged $data_root/config/compose/compose.yaml" "$work/resume.out" ||
    fail "the project files were not reused"
grep -q '^FRAMEHALL is installed and ready\.$' "$work/resume.out" || fail "resume did not finish"
check_state complete
check_ready https://127.0.0.1/health/ready --cacert "$ca"

log "4. direct mode with plain HTTP and an existing media directory"
remove_installation
mkdir -p /srv/framehall-e2e-media/movies
# shellcheck disable=SC2016 # the $ is meant literally
server_name='Kino $HOME #1'
installer --yes --data-root "$data_root" --image "$image" --access direct --core-port 8080 \
    --allow-plain-http --media-root /srv/framehall-e2e-media --server-name "$server_name" |
    tee "$work/direct.out"
grep -q '^FRAMEHALL is installed and ready\.$' "$work/direct.out" || fail "direct mode failed"
check_state complete
check_ready http://127.0.0.1:8080/health/ready
mounts=$(docker inspect framehall-core-1 --format '{{range .Mounts}}{{.Source}}:{{.RW}} {{end}}')
case " $mounts " in
    *" /srv/framehall-e2e-media:false "*) echo "media mounted read-only: /srv/framehall-e2e-media" ;;
    *) fail "the media directory is not mounted read-only: $mounts" ;;
esac
docker inspect framehall-core-1 --format '{{range .Config.Env}}{{println .}}{{end}}' |
    grep -qxF "FRAMEHALL_SERVER_NAME=$server_name" ||
    fail "Compose changed the server name '$server_name'"
echo "server name passed on literally: $server_name"

log "5. a data directory that another user owns is refused"
remove_installation
mkdir "$data_root"
chown 65534:65534 "$data_root"
if installer --yes --data-root "$data_root" --image "$image" >"$work/foreign.out" 2>&1; then
    fail "a data directory owned by uid 65534 was accepted"
fi
grep -q "Not safe for the installer, which runs as root: $data_root belongs to uid 65534" \
    "$work/foreign.out" || { cat "$work/foreign.out"; fail "refusal without the reason"; }
[ -z "$(ls -A "$data_root")" ] || fail "the installer changed $data_root before refusing"
echo "refused: $data_root belongs to uid 65534"

log "PASS: installed, refused a second installation, resumed, direct mode, refused a foreign data directory"
