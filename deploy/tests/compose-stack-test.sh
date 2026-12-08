#!/bin/sh
# End-to-end test of the production Compose project (WP-I3).
#
# Prepares a throwaway data root with scripts/init-data-root.sh, installs the
# Compose project into it the way the installer will, and checks:
#   1. direct mode: migrations run once, Core becomes healthy and ready, every
#      container runs hardened as its own non-root user, PostgreSQL and Valkey
#      are unpublished and Valkey requires its password; the worker and the
#      transcoder take jobs from their queues, have no route out and run
#      FFprobe and FFmpeg; Core, the worker and the transcoder see the media
#      at the same path, read-only; the transcoder writes transcode/, which
#      Core reads but cannot change, and has process and memory limits; the downloader takes the sources queue,
#      is the only service on the egress network, writes downloads/ and
#      sources/ and the import root media/Downloads, which Core reads and
#      cannot change, sees no other media, and has process and memory limits
#      and no proxy or cookie settings; the metadata worker takes the metadata
#      queue, mounts only metadata/ and its own secrets, the TMDB key among
#      them, shares no network with Core, the other workers or the downloader
#      and cannot reach them, has its own way out, limits and the metadata
#      settings Core has;
#   2. data survives `docker compose down` and a new `up`;
#   3. managed Caddy mode: Core is unpublished and ready over HTTPS with a
#      certificate from Caddy's internal CA, by host name and by IP address;
#      plain HTTP redirects to HTTPS; a client cannot spoof its address with
#      X-Forwarded-For; replacing the root as DEPLOYMENT.md describes for a
#      leaked key gives a new root that alone verifies the server;
#   4. init-data-root.sh run again changes nothing and refuses a lone half of
#      a secret pair; with a media directory elsewhere it creates only the
#      import root there, and it refuses a missing, read-only or linked media
#      directory, an import root that belongs to someone else or is a link,
#      and an import root or downloads folder that others may write to.
#
# Usage: deploy/tests/compose-stack-test.sh
# Needs: docker with the compose plugin, curl, openssl, python3, root or sudo (the
# data root is owned by root and the container users; as another user, every
# step inside it and every docker command runs under sudo, so membership in the
# docker group is not needed). Removes everything it created.
set -eu

repo=$(cd "$(dirname "$0")/../.." && pwd)
project="framehall-stacktest-$$"

log() { printf '==> %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

sudo=""
if [ "$(id -u)" -ne 0 ]; then
    sudo="sudo"
fi

free_port() {
    python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'
}

if [ -z "${FRAMEHALL_IMAGE:-}" ]; then
    FRAMEHALL_IMAGE=framehall-core:stack-test
    log "building $FRAMEHALL_IMAGE from core/Dockerfile"
    $sudo docker build --tag "$FRAMEHALL_IMAGE" "$repo/core"
fi

root=$(mktemp -d)
chmod 0755 "$root"
compose_dir="$root/config/compose"

# Like an administrator: run Compose inside the project directory, where it
# reads .env and the COMPOSE_FILE list. config/compose is root's (mode 0750),
# so the change of directory runs under sudo too when the test is not root.
compose() {
    # shellcheck disable=SC2016 # $1 and $@ belong to the inner shell
    $sudo sh -c 'cd "$1" && shift && exec docker compose "$@"' compose \
        "$compose_dir" -p "$project" "$@"
}

cleanup() {
    status=$?
    if [ "$status" -ne 0 ] && [ -d "$compose_dir" ]; then
        log "logs of the failed run"
        compose logs --no-color || true
    fi
    log "removing the test stack and $root"
    if [ -d "$compose_dir" ]; then
        compose down --volumes --remove-orphans >/dev/null 2>&1 || true
    fi
    # The read-only media check mounts a tmpfs inside the data root.
    $sudo umount "$root/elsewhere/read-only" 2>/dev/null || true
    $sudo rm -rf "$root"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

log "preparing the data root"
$sudo "$repo/deploy/scripts/init-data-root.sh" "$root"
secrets_before=$($sudo sh -c "cd '$root/config/secrets' && sha256sum *")
# The downloader's own credentials and the TMDB key: readable only by the
# service that uses them.
for secret in valkey_users.conf:999 downloader_db_password:10001 \
    downloader_database_url:10001 downloader_redis_url:10001 tmdb_api_key:10001; do
    [ "$($sudo stat -c '%u %a' "$root/config/secrets/${secret%%:*}")" = "${secret#*:} 400" ] \
        || fail "config/secrets/${secret%%:*} is not owned by ${secret#*:} with mode 0400"
done
# Empty: no key until the administrator gives one.
[ "$($sudo stat -c %s "$root/config/secrets/tmdb_api_key")" = 0 ] \
    || fail "config/secrets/tmdb_api_key is not empty"

# Install the project the way the installer does: compose files and Caddyfile
# into config/compose, settings into .env.
$sudo cp "$repo/deploy/compose.yaml" "$repo/deploy/compose.direct.yaml" \
    "$repo/deploy/compose.caddy.yaml" "$compose_dir/"
$sudo mkdir -p "$compose_dir/caddy"
$sudo cp "$repo/deploy/caddy/Caddyfile" "$compose_dir/caddy/"

# write_env COMPOSE_FILE [VARIABLE=VALUE...]
write_env() {
    {
        printf 'COMPOSE_FILE=%s\n' "$1"
        printf 'FRAMEHALL_DATA_ROOT=%s\n' "$root"
        printf 'FRAMEHALL_IMAGE=%s\n' "$FRAMEHALL_IMAGE"
        shift
        printf '%s\n' "$@"
    } | $sudo tee "$compose_dir/.env" >/dev/null
}

# check_ready BASE_URL [CURL_OPTION...]
check_ready() {
    url=$1
    shift
    body=$(curl --fail --silent --show-error --max-time 10 --noproxy '*' "$@" "$url/health/ready") \
        || fail "$url/health/ready did not answer with 200"
    printf '%s\n' "$body"
    printf '%s' "$body" | python3 -c '
import json, sys
body = json.load(sys.stdin)
assert body["status"] == "ready" and all(c["status"] == "ok" for c in body["checks"].values()), body
' || fail "not every readiness check is ok"
}

psql() { compose exec -T postgres psql -U framehall -d framehall -tAc "$1"; }

# check_hardening SERVICE UID
check_hardening() {
    container=$(compose ps --quiet "$1")
    hardening=$($sudo docker inspect --format \
        '{{.Config.User}} {{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}} {{.HostConfig.CapAdd}} {{.HostConfig.SecurityOpt}}' \
        "$container")
    printf '%-11s %s\n' "$1:" "$hardening"
    case $hardening in
        "$2:$2 true [ALL] [] [no-new-privileges:true]") ;;
        *) fail "$1 is not hardened as expected" ;;
    esac
    [ "$(compose exec -T "$1" id -u)" = "$2" ] || fail "$1 does not run as uid $2"
}

# check_unpublished SERVICE
check_unpublished() {
    ports=$($sudo docker inspect --format '{{json .NetworkSettings.Ports}}' "$(compose ps --quiet "$1")")
    case $ports in
        *HostPort*) fail "$1 publishes a port: $ports" ;;
    esac
}

# --- 1. direct mode ----------------------------------------------------------
core_port=$(free_port)
write_env "compose.yaml:compose.direct.yaml" \
    FRAMEHALL_CORE_BIND=127.0.0.1 "FRAMEHALL_CORE_PORT=$core_port" \
    FRAMEHALL_METADATA_LANGUAGE=de-DE FRAMEHALL_METADATA_COUNTRY=DE
compose config --quiet

log "direct mode: starting the stack"
compose up --detach --wait --wait-timeout 180

[ "$($sudo docker inspect --format '{{.State.ExitCode}}' "$(compose ps --all --quiet migrate)")" = 0 ] \
    || fail "the migrate service did not exit with 0"
check_ready "http://127.0.0.1:$core_port"

log "checking that PostgreSQL, Valkey and the workers are not published"
check_unpublished postgres
check_unpublished valkey
check_unpublished worker
check_unpublished transcoder
check_unpublished downloader
check_unpublished metadata

log "checking the container hardening (user, read-only, capabilities)"
check_hardening core 10001
check_hardening worker 10001
check_hardening transcoder 10001
check_hardening downloader 10001
check_hardening metadata 10001
check_hardening postgres 999
check_hardening valkey 999

# check_worker SERVICE QUEUES_IN_THE_LOG NETWORK... (all of them, sorted)
check_worker() {
    started=""
    for _ in $(seq 1 30); do
        started=$(compose logs --no-color --no-log-prefix "$1" | grep -F worker_started || true)
        [ -n "$started" ] && break
        sleep 1
    done
    printf '%s\n' "$started"
    case $started in
        *"\"queues\": {$2}"*) ;;
        *) fail "$1 did not start on the queues {$2}" ;;
    esac
    # shellcheck disable=SC2016 # a Go template, not shell
    networks=$($sudo docker inspect \
        --format '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}' \
        "$(compose ps --quiet "$1")")
    printf '%s networks: %s\n' "$1" "$networks"
    service=$1
    shift 2
    expected=""
    for network in "$@"; do
        expected="$expected${project}_$network "
    done
    [ "$networks" = "$expected" ] || fail "$service is on the networks $networks, not $expected"
}

log "checking the worker, the transcoder, the downloader and the metadata worker"
check_worker worker '"default": 2, "media": 1' backend
compose exec -T worker ffprobe -hide_banner -version | sed -n 1p
check_worker transcoder '"transcode": 16' backend
compose exec -T transcoder ffmpeg -hide_banner -version | sed -n 1p
check_worker downloader '"sources": 4' backend egress
check_worker metadata '"metadata": 1' metadata-backend metadata-egress
compose exec -T downloader yt-dlp --version

log "checking the egress network: not internal, and only the downloader on it"
[ "$($sudo docker network inspect --format '{{.Internal}}' "${project}_egress")" = false ] \
    || fail "the egress network is internal"
on_egress=$($sudo docker network inspect --format '{{range .Containers}}{{.Name}} {{end}}' \
    "${project}_egress")
printf 'on egress: %s\n' "$on_egress"
case $on_egress in
    "${project}-downloader-1 ") ;;
    *) fail "other containers than the downloader are on the egress network" ;;
esac

log "checking that the downloader writes downloads/ and sources/"
for dir in downloads sources; do
    compose exec -T downloader sh -c "printf 'x\n' > /srv/framehall/$dir/stack-test && rm /srv/framehall/$dir/stack-test" \
        || fail "the downloader cannot write /srv/framehall/$dir"
done
echo "downloads/ and sources/ writable"

log "checking the import root: the downloader writes it, sees no other media, Core only reads it"
seen=$(compose exec -T downloader ls -A /srv/framehall/media)
[ "$seen" = Downloads ] || fail "the downloader sees more media than the import root: $seen"
compose exec -T downloader sh -c \
    "printf 'imported\n' > /srv/framehall/media/Downloads/stack-test-import.mkv" \
    || fail "the downloader cannot write the import root"
[ "$(compose exec -T core cat /srv/framehall/media/Downloads/stack-test-import.mkv)" = imported ] \
    || fail "Core cannot read what the downloader imported"
if denied=$(compose exec -T core sh -c ': > /srv/framehall/media/Downloads/written-by-core' 2>&1); then
    fail "Core could write into the import root"
fi
printf 'core: %s\n' "$denied"
compose exec -T downloader rm /srv/framehall/media/Downloads/stack-test-import.mkv
for service in core downloader; do
    roots=$(compose exec -T "$service" printenv FRAMEHALL_SOURCES_IMPORT_ROOTS)
    [ "$roots" = /srv/framehall/media/Downloads ] \
        || fail "$service has FRAMEHALL_SOURCES_IMPORT_ROOTS=$roots"
done
[ "$(compose exec -T downloader printenv FRAMEHALL_MEDIA_ROOTS)" = /srv/framehall/media ] \
    || fail "the downloader does not know the media roots"
echo "import root shared at /srv/framehall/media/Downloads"

log "checking the downloader's limits and minimal environment"
limits=$($sudo docker inspect \
    --format '{{.HostConfig.PidsLimit}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' \
    "$(compose ps --quiet downloader)")
printf 'downloader pids, memory and memory+swap limits: %s\n' "$limits"
[ "$limits" = "512 2147483648 2147483648" ] \
    || fail "the downloader is not limited to 512 processes and 2 GiB without swap"
for variable in FRAMEHALL_TRUSTED_PROXIES FRAMEHALL_COOKIE_SECURE; do
    if compose exec -T downloader printenv "$variable" >/dev/null; then
        fail "the downloader has $variable"
    fi
done
echo "no proxy or cookie settings in the downloader"

log "checking the metadata worker's networks: its own way out, PostgreSQL and Valkey only"
# members NETWORK: the containers on a network, sorted.
members() {
    $sudo docker network inspect --format '{{range .Containers}}{{.Name}}{{"\n"}}{{end}}' \
        "${project}_$1" | sed '/^$/d' | sort | tr '\n' ' '
}
[ "$($sudo docker network inspect --format '{{.Internal}}' "${project}_metadata-egress")" = false ] \
    || fail "the metadata-egress network is internal"
[ "$(members metadata-egress)" = "${project}-metadata-1 " ] \
    || fail "other containers than the metadata worker are on metadata-egress: $(members metadata-egress)"
[ "$($sudo docker network inspect --format '{{.Internal}}' "${project}_metadata-backend")" = true ] \
    || fail "the metadata-backend network is not internal"
expected="${project}-metadata-1 ${project}-postgres-1 ${project}-valkey-1 "
[ "$(members metadata-backend)" = "$expected" ] \
    || fail "metadata-backend holds $(members metadata-backend), not $expected"
printf 'on metadata-egress: %s\non metadata-backend: %s\n' \
    "$(members metadata-egress)" "$(members metadata-backend)"

log "checking that the metadata worker reaches neither the downloader nor Core"
# A listener in the downloader for this check; the downloader itself listens
# on nothing. Core's own port is 8080.
compose exec -T --detach downloader /opt/framehall/venv/bin/python -c '
import socket, time
server = socket.create_server(("0.0.0.0", 18080))
server.settimeout(60)
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    try:
        server.accept()[0].close()
    except TimeoutError:
        break
'
# ips SERVICE: the container's addresses on all its networks.
ips() {
    $sudo docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' \
        "$(compose ps --quiet "$1")"
}
# connect_from SERVICE PORT ADDRESS...: "open" or the error, one line per address.
connect_from() {
    service=$1
    port=$2
    shift 2
    python_in "$service" "
import socket, sys
for address in sys.argv[1:]:
    try:
        socket.create_connection((address, $port), timeout=3).close()
        print(address, 'open')
    except OSError as exc:
        print(address, type(exc).__name__)
" "$@"
}
# python_in SERVICE CODE [ARGUMENT...]: Python in the service, as its own user.
python_in() {
    service=$1
    code=$2
    shift 2
    compose exec -T "$service" /opt/framehall/venv/bin/python -c "$code" "$@"
}
sleep 1
# Positive controls: Core reaches the listener, the worker reaches Core.
case $(connect_from core 18080 downloader) in
    "downloader open") ;;
    *) fail "the reachability check does not work: Core cannot reach the downloader's listener" ;;
esac
case $(connect_from worker 8080 core) in
    "core open") ;;
    *) fail "the reachability check does not work: the worker cannot reach Core" ;;
esac
# shellcheck disable=SC2046 # one argument per address
reached=$(connect_from metadata 18080 $(ips downloader))
printf 'metadata to the downloader: %s\n' "$(printf '%s' "$reached" | tr '\n' ',')"
case $reached in
    *open*) fail "the metadata worker reaches the downloader" ;;
esac
# shellcheck disable=SC2046 # one argument per address
reached=$(connect_from metadata 8080 $(ips core))
printf 'metadata to Core: %s\n' "$(printf '%s' "$reached" | tr '\n' ',')"
case $reached in
    *open*) fail "the metadata worker reaches Core" ;;
esac
for name in downloader core worker transcoder; do
    if python_in metadata 'import socket, sys; socket.gethostbyname(sys.argv[1])' "$name" 2>/dev/null; then
        fail "the metadata worker can resolve $name"
    fi
done
echo "the metadata worker resolves and reaches neither the downloader nor Core and the other workers"

log "checking the metadata worker's mounts, secrets, limits and settings"
# shellcheck disable=SC2016 # a Go template, not shell
mounts=$($sudo docker inspect --format '{{range .Mounts}}{{.Destination}}:{{.RW}} {{end}}' \
    "$(compose ps --quiet metadata)" | tr ' ' '\n' | sed '/^$/d' | sort | tr '\n' ' ')
printf 'metadata mounts: %s\n' "$mounts"
[ "$mounts" = "/run/secrets/database_url:false /run/secrets/redis_url:false /run/secrets/tmdb_api_key:false /srv/framehall/metadata:true " ] \
    || fail "the metadata worker mounts more or other than metadata/ and its secrets"
for service in core metadata; do
    compose exec -T "$service" test -r /run/secrets/tmdb_api_key \
        || fail "$service cannot read the TMDB key"
    [ "$(compose exec -T "$service" printenv FRAMEHALL_TMDB_API_KEY_FILE)" = /run/secrets/tmdb_api_key ] \
        || fail "$service does not know where the TMDB key is"
done
for service in worker transcoder downloader; do
    if compose exec -T "$service" test -e /run/secrets/tmdb_api_key; then
        fail "$service has the TMDB key"
    fi
done
compose exec -T metadata sh -c "printf 'poster\n' > /srv/framehall/metadata/stack-test-artwork" \
    || fail "the metadata worker cannot write metadata/"
[ "$(compose exec -T core cat /srv/framehall/metadata/stack-test-artwork)" = poster ] \
    || fail "Core cannot read the artwork the metadata worker stored"
compose exec -T metadata rm /srv/framehall/metadata/stack-test-artwork
# shellcheck disable=SC2016 # a Go template, not shell
limits=$($sudo docker inspect \
    --format '{{.HostConfig.PidsLimit}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}} {{.Config.StopTimeout}} {{range $path, $_ := .HostConfig.Tmpfs}}{{$path}}{{end}}' \
    "$(compose ps --quiet metadata)")
printf 'metadata pids, memory, memory+swap, stop timeout, tmpfs: %s\n' "$limits"
[ "$limits" = "128 536870912 536870912 45 /tmp" ] \
    || fail "the metadata worker is not limited to 128 processes, 512 MiB without swap, 45 s to stop and a /tmp tmpfs"
for variable in HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY http_proxy https_proxy all_proxy no_proxy; do
    if compose exec -T metadata printenv "$variable" >/dev/null; then
        fail "the metadata worker has $variable"
    fi
done
for service in core worker metadata; do
    # shellcheck disable=SC2016 # expanded in the container
    settings=$(compose exec -T "$service" sh -c \
        'printf "%s %s %s" "$FRAMEHALL_METADATA_PROVIDERS" "$FRAMEHALL_METADATA_LANGUAGE" "$FRAMEHALL_METADATA_COUNTRY"')
    printf '%s metadata settings: %s\n' "$service" "$settings"
    [ "$settings" = "tmdb,tvmaze de-DE DE" ] || fail "$service has other metadata settings"
done

log "adding a TMDB key as DEPLOYMENT.md describes, then taking it out again"
key_file="$root/config/secrets/tmdb_api_key"
# A made-up key in TMDB's form (32 hex digits); no request reaches TMDB here.
# shellcheck disable=SC2016 # $1 and $key belong to the inner shell
printf '%s\n' "$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" |
    $sudo sh -c 'read -r key; printf "%s\n" "$key" > "$1"' sh "$key_file"
[ "$($sudo stat -c '%u %a' "$key_file")" = "10001 400" ] || fail "writing the key changed the file's owner or mode"
compose up --detach --wait --wait-timeout 120 --no-deps --force-recreate core metadata
for service in core metadata; do
    [ "$(compose exec -T "$service" sha256sum /run/secrets/tmdb_api_key | cut -d ' ' -f 1)" = \
        "$($sudo sha256sum "$key_file" | cut -d ' ' -f 1)" ] || fail "$service does not see the new key"
done
check_ready "http://127.0.0.1:$core_port"
# shellcheck disable=SC2016 # $1 belongs to the inner shell
$sudo sh -c ': > "$1"' sh "$key_file"
compose up --detach --wait --wait-timeout 120 --no-deps --force-recreate core metadata
[ "$(compose exec -T metadata cat /run/secrets/tmdb_api_key | wc -c)" = 0 ] \
    || fail "the metadata worker still sees a key"
check_ready "http://127.0.0.1:$core_port"

log "checking the transcoder's limits"
limits=$($sudo docker inspect \
    --format '{{.HostConfig.PidsLimit}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' \
    "$(compose ps --quiet transcoder)")
printf 'transcoder pids, memory and memory+swap limits: %s\n' "$limits"
[ "$limits" = "1024 8589934592 8589934592" ] \
    || fail "the transcoder is not limited to 1024 processes and 8 GiB without swap"

log "checking that the transcoder writes transcode/ and Core can only read it"
compose exec -T transcoder sh -c 'printf "segment\n" > /srv/framehall/transcode/stack-test-segment'
[ "$(compose exec -T core cat /srv/framehall/transcode/stack-test-segment)" = segment ] \
    || fail "Core cannot read what the transcoder wrote"
if denied=$(compose exec -T core sh -c ': > /srv/framehall/transcode/written-by-core' 2>&1); then
    fail "Core could write into transcode/"
fi
printf 'core: %s\n' "$denied"
case $denied in
    *"Read-only file system"*) ;;
    *) fail "core: writing into transcode/ failed for another reason" ;;
esac
compose exec -T transcoder rm /srv/framehall/transcode/stack-test-segment

log "checking that Core, the worker and the transcoder see the media read-only at the same path"
$sudo sh -c "printf 'stack test\n' > '$root/media/stack-test-file.txt'"
for service in core worker transcoder; do
    seen=$(compose exec -T "$service" cat /srv/framehall/media/stack-test-file.txt) \
        || fail "$service cannot read /srv/framehall/media"
    [ "$seen" = "stack test" ] || fail "$service sees other media: $seen"
    if denied=$(compose exec -T "$service" sh -c \
        ': > /srv/framehall/media/written-by-container' 2>&1); then
        fail "$service could write into the media folder"
    fi
    printf '%s: %s\n' "$service" "$denied"
    case $denied in
        *"Read-only file system"*) ;;
        *) fail "$service: writing into the media folder failed for another reason" ;;
    esac
    roots=$(compose exec -T "$service" printenv FRAMEHALL_MEDIA_ROOTS)
    [ "$roots" = /srv/framehall/media ] || fail "$service has FRAMEHALL_MEDIA_ROOTS=$roots"
done
$sudo test ! -e "$root/media/written-by-container" || fail "a container wrote into the media folder"
$sudo rm "$root/media/stack-test-file.txt"

log "checking that Valkey requires its password"
reply=$(compose exec -T valkey valkey-cli ping 2>&1 || true)
case $reply in
    *NOAUTH*) printf 'valkey without password: %s\n' "$reply" ;;
    *) fail "Valkey answered without authentication: $reply" ;;
esac

log "checking the downloader's own database role and Valkey user (Security DL-1)"
mounted=$(compose exec -T downloader ls /run/secrets | tr '\n' ' ')
[ "$mounted" = "downloader_database_url downloader_redis_url " ] \
    || fail "the downloader has other secrets: $mounted"
compose logs migrate | grep -q '"event": "database_role_login_set"' \
    || fail "migrate did not give the downloader's database role its password"
# shellcheck disable=SC2016 # Python, not shell
roles=$(compose exec -T downloader /opt/framehall/venv/bin/python -c '
import asyncio, pathlib, asyncpg
url = pathlib.Path("/run/secrets/downloader_database_url").read_text().strip()
async def main():
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    print(await conn.fetchval("SELECT current_user"), end=" ")
    print("jobs:" + str(await conn.fetchval("SELECT count(*) FROM jobs") >= 0), end=" ")
    for table in ("users", "auth_sessions", "profiles", "playback_sessions"):
        try:
            await conn.fetchval("SELECT count(*) FROM " + table)
            print(table + ":readable", end=" ")
        except asyncpg.InsufficientPrivilegeError:
            print(table + ":denied", end=" ")
    await conn.close()
asyncio.run(main())
')
printf 'downloader database role: %s\n' "$roles"
[ "$roles" = "framehall_downloader jobs:True users:denied auth_sessions:denied profiles:denied playback_sessions:denied " ] \
    || fail "the downloader's database role is not limited as expected"
# The worker connected and subscribed without hitting a refusal; then what the
# user may not do. Passwords go through the environment, never the command line.
owner_password=$($sudo sed -n 's/^requirepass //p' "$root/config/secrets/valkey.conf")
downloader_password=$($sudo sed -n 's|^redis://downloader:\(.*\)@valkey:6379/0$|\1|p' \
    "$root/config/secrets/downloader_redis_url")
[ -n "$downloader_password" ] || fail "downloader_redis_url has an unexpected form"
as_owner() { compose exec -T -e REDISCLI_AUTH="$owner_password" valkey valkey-cli "$@"; }
as_downloader() {
    compose exec -T -e REDISCLI_AUTH="$downloader_password" valkey valkey-cli --user downloader "$@"
}
# as_downloader_for SECONDS COMMAND...: for a command that waits.
as_downloader_for() {
    seconds=$1
    shift
    compose exec -T -e REDISCLI_AUTH="$downloader_password" valkey \
        timeout "$seconds" valkey-cli --user downloader "$@"
}
denied=$(as_owner ACL LOG | grep -c downloader || true)
[ "$denied" = 0 ] || { as_owner ACL LOG; fail "Valkey refused something the downloader's worker did"; }
[ "$(as_downloader PING)" = PONG ] || fail "the downloader's Valkey user cannot connect"
reply=$(as_downloader PUBLISH framehall:jobs:wake stack-test 2>&1)
case $reply in
    [0-9]*) printf 'downloader %-40s %s\n' "PUBLISH framehall:jobs:wake:" "$reply" ;;
    *) fail "the downloader may not wake the workers: $reply" ;;
esac
# A subscription waits for messages: give it two seconds.
reply=$(as_downloader_for 2 SUBSCRIBE framehall:jobs:wake 2>&1 || true)
case $reply in
    *subscribe*framehall:jobs:wake*) printf 'downloader %-40s %s\n' "SUBSCRIBE framehall:jobs:wake:" ok ;;
    *) fail "the downloader may not subscribe to the wake-up channel: $reply" ;;
esac
# Not the event bus: its messages name their audience (Security DR-5).
reply=$(as_downloader_for 2 SUBSCRIBE framehall:events:0 2>&1 || true)
case $reply in
    *NOPERM*) printf 'downloader %-40s %s\n' "SUBSCRIBE framehall:events:0:" NOPERM ;;
    *) fail "the downloader may read the event bus: $reply" ;;
esac
set -f # "KEYS *" is a command, not a file pattern
for refused in "PUBLISH framehall:events:0 x" "PUBLISH framehall:other x" "SET stack-test x" \
    "GET stack-test" "KEYS *" \
    "CONFIG GET requirepass" "FLUSHALL" "ACL LIST"; do
    # shellcheck disable=SC2086 # the command's words
    reply=$(as_downloader $refused 2>&1 || true)
    case $reply in
        NOPERM*) printf 'downloader %-40s %s\n' "$refused:" "${reply%% to *}" ;;
        *) fail "the downloader's Valkey user may $refused: $reply" ;;
    esac
done
set +f
unset owner_password downloader_password

# --- 2. persistence --------------------------------------------------------------
log "writing a marker row, then down and up again"
psql "CREATE TABLE stack_test_marker (value text); INSERT INTO stack_test_marker VALUES ('kept');" >/dev/null
compose down
compose up --detach --wait --wait-timeout 180
[ "$(psql 'SELECT value FROM stack_test_marker')" = kept ] || fail "the marker row is gone"
psql "DROP TABLE stack_test_marker" >/dev/null
check_ready "http://127.0.0.1:$core_port"

# --- 3. managed Caddy mode ---------------------------------------------------------
http_port=$(free_port)
https_port=$(free_port)
write_env "compose.yaml:compose.caddy.yaml" \
    "FRAMEHALL_SITE_ADDRESS=framehall.test, 127.0.0.1" \
    FRAMEHALL_TLS_ISSUER=internal FRAMEHALL_TLS_DEFAULT_NAME=127.0.0.1 \
    "FRAMEHALL_HTTP_PORT=$http_port" "FRAMEHALL_HTTPS_PORT=$https_port"
compose config --quiet
log "Caddy mode: switching the access mode"
compose up --detach --wait --wait-timeout 180 --remove-orphans
check_unpublished core
check_hardening caddy 10002

ca="$root/test-root.crt"
$sudo cat "$root/config/caddy/data/caddy/pki/authorities/local/root.crt" | $sudo tee "$ca" >/dev/null
openssl x509 -in "$ca" -noout -subject
log "GET /health/ready over HTTPS by IP address (no server name sent)"
check_ready "https://127.0.0.1:$https_port" --cacert "$ca"
log "GET /health/ready over HTTPS by host name"
check_ready "https://framehall.test:$https_port" --cacert "$ca" \
    --resolve "framehall.test:$https_port:127.0.0.1"

log "GET the internal root certificate that the apps download"
root_ca_url="https://127.0.0.1:$https_port/.well-known/framehall/root-ca.crt"
served=$(curl --fail --silent --show-error --max-time 10 --noproxy '*' --cacert "$ca" "$root_ca_url") \
    || fail "$root_ca_url did not answer with 200"
[ "$served" = "$(cat "$ca")" ] || fail "Caddy serves another certificate than its root"
type=$(curl --silent --max-time 10 --noproxy '*' --cacert "$ca" --output /dev/null \
    --write-out '%{content_type}' "$root_ca_url")
[ "$type" = application/x-pem-file ] || fail "the root certificate is served as $type"
printf '%s\n' "$served" | openssl x509 -noout -fingerprint -sha256

log "checking that nothing else in Caddy's CA directory can be fetched"
for probe in /.well-known/framehall/root.key /.well-known/framehall/../../root.key \
    /.well-known/framehall/root-ca.crt/../root.key /root.key; do
    body=$(curl --silent --max-time 10 --noproxy '*' --cacert "$ca" --path-as-is \
        --write-out '\nHTTP %{http_code}' "https://127.0.0.1:$https_port$probe" || true)
    case $body in
        *"PRIVATE KEY"*) fail "$probe serves the CA's private key" ;;
    esac
    printf '%s: %s\n' "$probe" "${body##*HTTP }"
done
echo "no key behind the root certificate's address"

log "checking that plain HTTP redirects to HTTPS"
redirect=$(curl --silent --show-error --max-time 10 --noproxy '*' --output /dev/null \
    --write-out '%{http_code} %{redirect_url}' \
    --resolve "framehall.test:$http_port:127.0.0.1" "http://framehall.test:$http_port/health/ready")
printf '%s\n' "$redirect"
case $redirect in
    "308 https://framehall.test/health/ready") ;;
    *) fail "plain HTTP did not redirect to HTTPS" ;;
esac

log "checking that X-Forwarded-For from a client is not trusted"
probe="probe-$$-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
curl --fail --silent --show-error --max-time 10 --noproxy '*' --cacert "$ca" --output /dev/null \
    --header 'X-Forwarded-For: 203.0.113.7' "https://127.0.0.1:$https_port/health/live?$probe"
caddy_ip=$($sudo docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' \
    "$(compose ps --quiet caddy)")
access=$(compose logs --no-color --no-log-prefix core | grep -F "$probe" || true)
printf '%s\n' "$access"
[ -n "$access" ] || fail "no access log line for the probe request"
case $access in
    *203.0.113.7*) fail "Core took the client's X-Forwarded-For as its address" ;;
    *"$caddy_ip:"*) fail "Core logged Caddy ($caddy_ip) instead of the client" ;;
esac

# The steps of DEPLOYMENT.md, "If the root's key leaks".
log "replacing the internal root, as after a leaked key"
caddy_data="$root/config/caddy/data/caddy"
compose stop caddy
$sudo rm -r "$caddy_data/pki/authorities/local" "$caddy_data/certificates/local"
compose up --detach --wait --wait-timeout 120 --no-deps caddy
new_ca="$root/test-root-new.crt"
$sudo cat "$caddy_data/pki/authorities/local/root.crt" | $sudo tee "$new_ca" >/dev/null
openssl x509 -in "$new_ca" -noout -subject -enddate -fingerprint -sha256
if cmp -s "$ca" "$new_ca"; then
    fail "Caddy kept the old root"
fi
check_ready "https://127.0.0.1:$https_port" --cacert "$new_ca"
check_ready "https://framehall.test:$https_port" --cacert "$new_ca" \
    --resolve "framehall.test:$https_port:127.0.0.1"
for address in 127.0.0.1 framehall.test; do
    status=0
    curl --silent --max-time 10 --noproxy '*' --cacert "$ca" --output /dev/null \
        --resolve "framehall.test:$https_port:127.0.0.1" "https://$address:$https_port/health/live" \
        || status=$?
    # 60: the server's certificate does not lead to a trusted root.
    [ "$status" -eq 60 ] || fail "with the old root, $address gave curl status $status, not 60"
done
echo "the old root no longer verifies the server, by IP address or host name"
served=$(curl --fail --silent --show-error --max-time 10 --noproxy '*' --cacert "$new_ca" "$root_ca_url") \
    || fail "$root_ca_url did not answer with 200 after the new root"
[ "$served" = "$(cat "$new_ca")" ] || fail "Caddy serves another certificate than its new root"

# --- 4. init-data-root.sh is idempotent ------------------------------------------
log "running init-data-root.sh again"
second=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$root")
printf '%s\n' "$second" | tail -n 1
case $second in
    *"(0 new entries)"*) ;;
    *) fail "the second run created entries" ;;
esac
[ "$($sudo sh -c "cd '$root/config/secrets' && sha256sum *")" = "$secrets_before" ] \
    || fail "the secrets changed"

log "checking that init-data-root.sh refuses a lone half of a secret pair"
partial="$root/partial-root"
$sudo mkdir -p "$partial/config/secrets"
$sudo cp "$root/config/secrets/database_url" "$partial/config/secrets/"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$partial" 2>&1); then
    fail "init-data-root.sh accepted database_url without postgres_password"
fi
printf '%s\n' "$refusal" | tail -n 1
$sudo test ! -e "$partial/config/secrets/postgres_password" \
    || fail "init-data-root.sh wrote a new postgres_password next to an old database_url"

log "checking init-data-root.sh with a media directory elsewhere"
elsewhere="$root/elsewhere"
$sudo mkdir -p "$elsewhere/data" "$elsewhere/nas"
$sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/nas" | tail -n 1
[ "$($sudo stat -c '%u %a' "$elsewhere/nas/Downloads")" = "10001 750" ] \
    || fail "the import root in the media directory is not 10001, mode 0750"
[ "$($sudo ls -A "$elsewhere/nas")" = Downloads ] \
    || fail "init-data-root.sh created more than the import root in the media directory"
$sudo test ! -e "$elsewhere/data/media" || fail "init-data-root.sh created data/media as well"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/gone" 2>&1); then
    fail "init-data-root.sh accepted a missing media directory"
fi
printf '%s\n' "$refusal" | tail -n 1
$sudo mkdir -p "$elsewhere/other/Downloads"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/other" 2>&1); then
    fail "init-data-root.sh accepted an import root that belongs to root"
fi
printf '%s\n' "$refusal" | tail -n 1
# A share user who can write the media directory replaces Downloads/ with a
# link to a folder of the Core user (Security IR-9); and a linked media
# directory.
$sudo mkdir -p "$elsewhere/linked" "$elsewhere/core-only"
$sudo chown 10001:10001 "$elsewhere/core-only"
$sudo ln -s "$elsewhere/core-only" "$elsewhere/linked/Downloads"
$sudo chown -h 10001:10001 "$elsewhere/linked/Downloads"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/linked" 2>&1); then
    fail "init-data-root.sh accepted an import root that is a link"
fi
printf '%s\n' "$refusal" | tail -n 1
$sudo ln -s "$elsewhere/nas" "$elsewhere/media-link"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/media-link" 2>&1); then
    fail "init-data-root.sh accepted a media directory that is a link"
fi
printf '%s\n' "$refusal" | tail -n 1
# Folders that group or others may write to without the sticky bit: the
# downloader refuses them (Security DJ-7), so the script does too.
$sudo mkdir -p "$elsewhere/shared/Downloads"
$sudo chown 10001:10001 "$elsewhere/shared/Downloads"
$sudo chmod 0777 "$elsewhere/shared/Downloads"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/shared" 2>&1); then
    fail "init-data-root.sh accepted an import root that others may write to"
fi
printf '%s\n' "$refusal" | tail -n 1
$sudo chmod 1777 "$elsewhere/shared/Downloads"
$sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/shared" >/dev/null \
    || fail "init-data-root.sh refused an import root with the sticky bit"
$sudo chmod 0770 "$elsewhere/data/downloads"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/nas" 2>&1); then
    fail "init-data-root.sh accepted a downloads folder that the group may write to"
fi
printf '%s\n' "$refusal" | tail -n 1
$sudo chmod 0750 "$elsewhere/data/downloads"
$sudo mkdir -p "$elsewhere/read-only"
$sudo mount -t tmpfs -o ro tmpfs "$elsewhere/read-only"
if refusal=$($sudo "$repo/deploy/scripts/init-data-root.sh" "$elsewhere/data" "$elsewhere/read-only" 2>&1); then
    $sudo umount "$elsewhere/read-only"
    fail "init-data-root.sh accepted a read-only media directory"
fi
$sudo umount "$elsewhere/read-only"
printf '%s\n' "$refusal" | tail -n 1

log "PASS: the production stack works in direct and HTTPS (Caddy) mode and keeps its data"
