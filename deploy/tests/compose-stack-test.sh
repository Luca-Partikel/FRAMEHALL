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
#      is only on internal networks, has no route out and resolves no public
#      name, shares no network with Core and the other workers and cannot
#      reach them, only PostgreSQL and Valkey (Security GW-5), writes
#      downloads/ and sources/ and the import root
#      media/Downloads, which Core reads and cannot change, sees no other
#      media, and has process and memory limits and no proxy or cookie
#      settings, joins no language versions by default and can swap two
#      names in the import root in one step; the egress gateway is alone on the egress network, serves
#      exactly the downloader's fixed subnet, which nothing else joins, has no
#      folders, secrets or database, its limits and a working health check,
#      and refuses the host's bridge addresses, Core, 169.254.169.254 and
#      other ports while it lets a public address through; the metadata worker takes the metadata
#      queue, mounts only metadata/ and its own secrets, the TMDB key among
#      them, shares no network with Core, the other workers or the downloader
#      and cannot reach them, has its own way out, limits and the metadata
#      settings Core has; the worker, the subscription cycle, the transcoder
#      and the metadata worker connect with their own database roles and
#      Valkey users (Security CONT-06), and a scan reaches an event socket
#      through the worker's hints;
#   2. data survives `docker compose down` and a new `up`;
#   3. managed Caddy mode: Core is unpublished and ready over HTTPS with a
#      certificate from Caddy's internal CA, by host name and by IP address;
#      plain HTTP redirects to HTTPS; neither a client nor a worker can spoof
#      its address with X-Forwarded-For, because Core trusts only the
#      IPv4-only network it shares with Caddy alone; replacing the root as DEPLOYMENT.md describes for a
#      leaked key gives a new root that alone verifies the server;
#   4. init-data-root.sh run again changes nothing and refuses a lone half of
#      a secret pair; it moves profile pictures named as Core names them from
#      metadata/avatars to profiles/avatars once, as fresh files, but no link
#      and no other file, finishes an interrupted move and moves nothing into
#      a linked profiles/avatars;
#      with a media directory elsewhere it creates only the import root
#      there, and it refuses a missing, read-only or linked media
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
# The downloader's network and the one between Caddy and Core have fixed
# subnets (compose.yaml); its own keep the test apart from an installation on
# the same machine.
gateway_subnet="10.217.$(($$ % 200 + 40)).16/28"
frontend_subnet="10.217.$(($$ % 200 + 40)).32/28"

log() { printf '==> %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

sudo=""
if [ "$(id -u)" -ne 0 ]; then
    sudo="sudo"
fi

# compose.yaml puts the internal networks in gateway mode "isolated", which
# needs Docker Engine 28.0, FRAMEHALL's minimum.
engine=$($sudo docker version --format '{{.Server.Version}}')
case $engine in
    1[0-9].* | 2[0-7].*) fail "Docker Engine $engine is older than 28.0, FRAMEHALL's minimum" ;;
esac

free_port() {
    python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'
}

if [ -z "${FRAMEHALL_IMAGE:-}" ]; then
    FRAMEHALL_IMAGE=framehall-core:stack-test
    log "building $FRAMEHALL_IMAGE from core/Dockerfile"
    $sudo docker build --tag "$FRAMEHALL_IMAGE" --file "$repo/core/Dockerfile" "$repo"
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
    if [ -n "${host_listener:-}" ]; then
        kill "$host_listener" 2>/dev/null || true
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
# The own credentials of the downloader and the workers, and the TMDB key:
# readable only by the service that uses them.
for secret in valkey_users.conf:999 tmdb_api_key:10001 \
    downloader_db_password:10001 downloader_database_url:10001 downloader_redis_url:10001 \
    worker_db_password:10001 worker_database_url:10001 worker_redis_url:10001 \
    subscriptions_db_password:10001 subscriptions_database_url:10001 subscriptions_redis_url:10001 \
    transcoder_db_password:10001 transcoder_database_url:10001 transcoder_redis_url:10001 \
    metadata_db_password:10001 metadata_database_url:10001 metadata_redis_url:10001; do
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
        printf 'FRAMEHALL_GATEWAY_SUBNET=%s\n' "$gateway_subnet"
        printf 'FRAMEHALL_FRONTEND_SUBNET=%s\n' "$frontend_subnet"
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

# members NETWORK: the containers on a network, sorted.
members() {
    $sudo docker network inspect --format '{{range .Containers}}{{.Name}}{{"\n"}}{{end}}' \
        "${project}_$1" | sed '/^$/d' | sort | tr '\n' ' '
}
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
# networks_of SERVICE: the networks of its container, by name.
networks_of() {
    # shellcheck disable=SC2016 # a Go template, not shell
    $sudo docker inspect \
        --format '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}' \
        "$(compose ps --quiet "$1")"
}

# network_value NETWORK GO_TEMPLATE
network_value() {
    $sudo docker network inspect --format "$2" "${project}_$1"
}
# first_hosts NETWORK...: the first address of each subnet, which is the
# bridge's own address in gateway mode nat.
first_hosts() {
    for network in "$@"; do
        python3 -c 'import ipaddress, sys
print(next(ipaddress.ip_network(sys.argv[1]).hosts()))' \
            "$(network_value "$network" '{{range .IPAM.Config}}{{.Subnet}}{{end}}')"
    done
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
log "direct mode: GET / answers with Studio"
sh "$repo/deploy/tests/studio-check.sh" "http://127.0.0.1:$core_port" \
    || fail "Core does not serve Studio as expected"

# DEPLOYMENT.md tells a reverse proxy on the same host which address to
# trust: Docker forwards the port over frontend (backend is internal).
log "checking the address Core sees for a client on this host"
bridge=$(python3 -c 'import ipaddress, sys
print(next(ipaddress.ip_network(sys.argv[1]).hosts()))' "$frontend_subnet")
probe="probe-$$-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
curl --fail --silent --show-error --max-time 10 --noproxy '*' --output /dev/null \
    "http://127.0.0.1:$core_port/health/live?$probe"
access=$(compose logs --no-color --no-log-prefix core | grep -F "$probe" || true)
printf '%s\n' "$access"
case $access in
    *"$bridge:"*) ;;
    *) fail "Core did not see this host at $bridge, the frontend bridge address" ;;
esac

log "checking that PostgreSQL, Valkey and the workers are not published"
check_unpublished postgres
check_unpublished valkey
check_unpublished worker
check_unpublished transcoder
check_unpublished downloader
check_unpublished metadata
check_unpublished gateway

log "checking the container hardening (user, read-only, capabilities)"
check_hardening core 10001
check_hardening worker 10001
check_hardening transcoder 10001
check_hardening downloader 10001
check_hardening metadata 10001
check_hardening gateway 10001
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
    networks=$(networks_of "$1")
    printf '%s networks: %s\n' "$1" "$networks"
    service=$1
    shift 2
    expected=""
    for network in "$@"; do
        expected="$expected${project}_$network "
    done
    [ "$networks" = "$expected" ] || fail "$service is on the networks $networks, not $expected"
}

log "checking the worker, the subscription cycle, the transcoder, the downloader and the metadata worker"
check_worker worker '"media": 1' backend
compose exec -T worker ffprobe -hide_banner -version | sed -n 1p
check_worker subscriptions '"default": 1' backend
check_worker transcoder '"transcode": 16, "copies": 1' backend
compose exec -T transcoder ffmpeg -hide_banner -version | sed -n 1p
check_worker downloader '"sources": 4' downloader-backend downloader-gateway
check_worker metadata '"metadata": 1' metadata-backend metadata-egress
compose exec -T downloader yt-dlp --version
# Each worker's health check reads the report its loop writes, and fails on
# one that is too old.
for service in worker subscriptions transcoder downloader metadata; do
    [ "$($sudo docker inspect --format '{{json .Config.Healthcheck.Test}}' "$(compose ps --quiet "$service")")" \
        = '["CMD","framehall","worker","--check"]' ] || fail "$service has another health check"
    [ "$($sudo docker inspect --format '{{.State.Health.Status}}' "$(compose ps --quiet "$service")")" = healthy ] \
        || fail "$service is not healthy"
    printf '%s: %s\n' "$service" "$(compose exec -T "$service" framehall worker --check 2>&1)"
    if stale=$(compose exec -T "$service" framehall worker --check --max-age 0.001 2>&1); then
        fail "$service accepted a report older than its limit"
    fi
    case $stale in
        *"has not reported for"*) ;;
        *) fail "$service: unexpected answer to a stale report: $stale" ;;
    esac
done

log "checking the egress gateway's networks (Security DL-2): alone on egress, the downloader's subnet fixed"
[ "$($sudo docker network inspect --format '{{.Internal}}' "${project}_egress")" = false ] \
    || fail "the egress network is internal"
[ "$(members egress)" = "${project}-gateway-1 " ] \
    || fail "other containers than the gateway are on the egress network: $(members egress)"
[ "$($sudo docker network inspect --format '{{.Internal}}' "${project}_downloader-gateway")" = true ] \
    || fail "the downloader-gateway network is not internal"
expected="${project}-downloader-1 ${project}-gateway-1 "
[ "$(members downloader-gateway)" = "$expected" ] \
    || fail "downloader-gateway holds $(members downloader-gateway), not $expected"
[ "$(networks_of gateway)" = "${project}_downloader-gateway ${project}_egress " ] \
    || fail "the gateway is on the networks $(networks_of gateway)"
subnets=$($sudo docker network inspect --format '{{range .IPAM.Config}}{{.Subnet}} {{end}}' \
    "${project}_downloader-gateway")
[ "$subnets" = "$gateway_subnet " ] || fail "the downloader-gateway subnets are $subnets, not $gateway_subnet"
[ "$(compose exec -T gateway printenv FRAMEHALL_GATEWAY_CLIENTS)" = "$gateway_subnet" ] \
    || fail "the gateway does not serve exactly $gateway_subnet"
[ "$($sudo docker network inspect --format '{{.Internal}}' "${project}_downloader-backend")" = true ] \
    || fail "the downloader-backend network is not internal"
expected="${project}-downloader-1 ${project}-postgres-1 ${project}-valkey-1 "
[ "$(members downloader-backend)" = "$expected" ] \
    || fail "downloader-backend holds $(members downloader-backend), not $expected"
printf 'on egress: %s\non downloader-gateway (%s): %s\non downloader-backend: %s\n' \
    "$(members egress)" "$gateway_subnet" "$(members downloader-gateway)" \
    "$(members downloader-backend)"

log "checking the egress gateway: no folders, secrets or database, its limits and health check"
gateway_container=$(compose ps --quiet gateway)
[ "$($sudo docker inspect --format '{{len .Mounts}}' "$gateway_container")" = 0 ] \
    || fail "the gateway mounts something: $($sudo docker inspect --format '{{json .Mounts}}' "$gateway_container")"
if compose exec -T gateway test -e /run/secrets; then fail "the gateway has secrets"; fi
settings=$(compose exec -T gateway env | grep '^FRAMEHALL_' | sort | tr '\n' ' ')
printf 'gateway settings: %s\n' "$settings"
case $settings in
    "FRAMEHALL_ENVIRONMENT=production FRAMEHALL_GATEWAY_CLIENTS=$gateway_subnet FRAMEHALL_GATEWAY_LISTEN=0.0.0.0:3128 FRAMEHALL_LOG_LEVEL=INFO ") ;;
    *) fail "the gateway has other settings than its own" ;;
esac
limits=$($sudo docker inspect \
    --format '{{.HostConfig.PidsLimit}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' \
    "$gateway_container")
printf 'gateway pids, memory and memory+swap limits: %s\n' "$limits"
[ "$limits" = "64 134217728 134217728" ] \
    || fail "the gateway is not limited to 64 processes and 128 MiB without swap"
[ "$($sudo docker inspect --format '{{.State.Health.Status}}' "$gateway_container")" = healthy ] \
    || fail "the gateway is not healthy"
compose exec -T gateway python -m framehall.sources.gateway --check \
    || fail "the gateway's health check fails"
echo "gateway healthy, without mounts, secrets or database settings"

log "checking that the downloader reaches the internet only through the gateway"
[ "$(compose exec -T downloader printenv FRAMEHALL_SOURCES_EGRESS_GATEWAY)" = gateway:3128 ] \
    || fail "the downloader does not use the gateway"
# default_route SERVICE: "yes" if the container has a default route.
default_route() {
    python_in "$1" '
for line in open("/proc/net/route").read().splitlines()[1:]:
    if line.split()[1] == "00000000":
        print("yes")
        break
else:
    print("no")
'
}
[ "$(default_route gateway)" = yes ] || fail "the gateway has no default route (positive control)"
[ "$(default_route downloader)" = no ] || fail "the downloader has a default route"
# A direct connection fails at once: there is no route, not just no answer.
direct=$(python_in downloader '
import errno, socket, sys
for address in sys.argv[1:]:
    try:
        socket.create_connection((address, 443), timeout=5).close()
        print(address, "open")
    except OSError as exc:
        print(address, errno.errorcode.get(exc.errno, type(exc).__name__))
' 1.1.1.1 9.9.9.9 2a00:1450:4001:80b::200e)
printf 'downloader, direct: %s\n' "$(printf '%s' "$direct" | tr '\n' ',')"
# IPv4: no route. IPv6: no route, or no IPv6 in the container at all.
printf '%s\n' "$direct" | while read -r address answer; do
    case "$address $answer" in
        *.*" ENETUNREACH" | *:*" ENETUNREACH" | *:*" EAFNOSUPPORT" | *:*" EADDRNOTAVAIL") ;;
        *) fail "the downloader reaches $address without the gateway: $answer" ;;
    esac
done
# Names: the gateway's resolves, no public one.
resolve_in() {
    python_in "$1" '
import socket, sys
try:
    socket.getaddrinfo(sys.argv[1], 443)
    print("resolved")
except OSError as exc:
    print(type(exc).__name__)
' "$2"
}
[ "$(resolve_in downloader gateway)" = resolved ] \
    || fail "the downloader cannot resolve the gateway (positive control)"
for name in example.org www.themoviedb.org; do
    answer=$(resolve_in downloader "$name")
    printf 'downloader resolves %s: %s\n' "$name" "$answer"
    [ "$answer" != resolved ] || fail "the downloader resolves $name"
done
# Only the downloader's network may use the gateway; Core and the metadata
# worker cannot even reach it.
for service in core metadata; do
    # shellcheck disable=SC2046 # one argument per address
    reached=$(connect_from "$service" 3128 $(ips gateway))
    case $reached in
        *open*) fail "$service reaches the gateway" ;;
    esac
done
# via_gateway TARGET...: the gateway's status and refusal reason for
# CONNECT TARGET, asked from the downloader.
via_gateway() {
    python_in downloader '
import socket, sys
for target in sys.argv[1:]:
    with socket.create_connection(("gateway", 3128), timeout=15) as connection:
        connection.settimeout(15)
        connection.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = connection.recv(4096)
            if not chunk:
                break
            head += chunk
    lines = head.decode("latin-1").split("\r\n")
    status = lines[0].split(" ")[1] if " " in lines[0] else "none"
    reason = next(
        (line.split(":", 1)[1].strip() for line in lines if line.lower().startswith("x-framehall-refusal:")),
        "-",
    )
    print(target, status, reason)
' "$@"
}
# The host's addresses on egress and, in gateway mode nat, downloader-gateway;
# in mode isolated the host has none there (GW-7, checked below).
host_addresses="$(network_value egress '{{range .IPAM.Config}}{{.Gateway}}{{end}}') $(first_hosts downloader-gateway)"
targets=""
for address in $host_addresses $(ips core) 169.254.169.254; do
    targets="$targets $address:443"
done
# shellcheck disable=SC2086 # one argument per target
refused=$(via_gateway $targets 1.1.1.1:22 1.1.1.1:5432)
printf '%s\n' "$refused"
printf '%s\n' "$refused" | while read -r target status reason; do
    case "$status $reason" in
        "403 address_not_allowed" | "403 port_not_allowed") ;;
        *) fail "the gateway did not refuse $target: $status $reason" ;;
    esac
done
[ "$(printf '%s\n' "$refused" | wc -l)" -ge 6 ] || fail "fewer answers than targets: $refused"
# Positive control: a public address on 443 is let through (connected, or
# unreachable where this machine has no internet), not refused.
public=$(via_gateway 1.1.1.1:443)
printf '%s\n' "$public"
case $public in
    "1.1.1.1:443 200 -" | "1.1.1.1:443 502 upstream_unreachable" | "1.1.1.1:443 504 upstream_timeout") ;;
    *) fail "the gateway does not let a public address through: $public" ;;
esac
echo "the downloader has no way out but the gateway, which refuses the host, Core and 169.254.169.254"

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
for service in core subscriptions downloader; do
    roots=$(compose exec -T "$service" printenv FRAMEHALL_SOURCES_IMPORT_ROOTS)
    [ "$roots" = /srv/framehall/media/Downloads ] \
        || fail "$service has FRAMEHALL_SOURCES_IMPORT_ROOTS=$roots"
done
[ "$(compose exec -T downloader printenv FRAMEHALL_MEDIA_ROOTS)" = /srv/framehall/media ] \
    || fail "the downloader does not know the media roots"
echo "import root shared at /srv/framehall/media/Downloads"

log "checking language-version joins: off by default, and the import root swaps two names in one step"
[ "$(compose exec -T downloader printenv FRAMEHALL_SOURCES_JOIN_LANGUAGE_VERSIONS)" = false ] \
    || fail "the downloader joins language versions without the administrator's setting"
# A join publishes its file with renameat2(RENAME_EXCHANGE): the container's
# seccomp profile and the import root's file system must both allow it.
python_in downloader '
import os
import sys
import tempfile

from framehall.sources.downloads.workdir import RENAME_EXCHANGE, renameat2

work = tempfile.mkdtemp(prefix=".stack-test-exchange-", dir="/srv/framehall/media/Downloads")
swapped = []
try:
    for name, text in (("a", "first"), ("b", "second")):
        with open(os.path.join(work, name), "w") as handle:
            handle.write(text)
    fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    try:
        renameat2(fd, "a", fd, "b", RENAME_EXCHANGE)
    finally:
        os.close(fd)
    for name in ("a", "b"):
        with open(os.path.join(work, name)) as handle:
            swapped.append(handle.read())
finally:
    for name in os.listdir(work):
        os.unlink(os.path.join(work, name))
    os.rmdir(work)
sys.exit(0 if swapped == ["second", "first"] else 1)
' || fail "the downloader cannot swap two names in the import root (RENAME_EXCHANGE)"
echo "language-version joins off by default; RENAME_EXCHANGE works in the import root"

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
sleep 1
# Positive controls: the gateway reaches the listener, the worker reaches Core.
case $(connect_from gateway 18080 downloader) in
    "downloader open") ;;
    *) fail "the reachability check does not work: the gateway cannot reach the downloader's listener" ;;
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
for name in downloader core worker subscriptions transcoder; do
    if python_in metadata 'import socket, sys; socket.gethostbyname(sys.argv[1])' "$name" 2>/dev/null; then
        fail "the metadata worker can resolve $name"
    fi
done
echo "the metadata worker resolves and reaches neither the downloader nor Core and the other workers"

log "checking that the downloader reaches PostgreSQL and Valkey but not Core or the other workers (Security GW-5)"
case $(connect_from downloader 5432 postgres) in
    "postgres open") ;;
    *) fail "the downloader cannot reach PostgreSQL (positive control)" ;;
esac
case $(connect_from downloader 6379 valkey) in
    "valkey open") ;;
    *) fail "the downloader cannot reach Valkey (positive control)" ;;
esac
# shellcheck disable=SC2046 # one argument per address
reached=$(connect_from downloader 8080 $(ips core))
printf 'downloader to Core: %s\n' "$(printf '%s' "$reached" | tr '\n' ',')"
case $reached in
    *open*) fail "the downloader reaches Core" ;;
esac
for name in core worker subscriptions transcoder metadata migrate; do
    if python_in downloader 'import socket, sys; socket.gethostbyname(sys.argv[1])' "$name" 2>/dev/null; then
        fail "the downloader can resolve $name"
    fi
done
echo "the downloader reaches PostgreSQL and Valkey, and resolves and reaches neither Core nor the other workers"

# Docker gives the host an address on every bridge and filters only forwarded
# traffic, so without gateway mode "isolated" a container reaches services on
# the host that listen on all addresses (Security GW-7).
log "checking that the internal networks give the host no address (Security GW-7)"
host_port=$(free_port)
python3 -c '
import socket, sys, time
server = socket.create_server(("0.0.0.0", int(sys.argv[1])))
server.settimeout(120)
deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    try:
        server.accept()[0].close()
    except TimeoutError:
        break
' "$host_port" &
host_listener=$!
sleep 1
for network in backend downloader-backend downloader-gateway metadata-backend; do
    # IPv6 off too (Security II-2): a daemon whose default network options
    # turn it on would otherwise give containers link-local addresses on the
    # bridge.
    modes=$(network_value "$network" \
        '{{index .Options "com.docker.network.bridge.gateway_mode_ipv4"}} {{index .Options "com.docker.network.bridge.gateway_mode_ipv6"}} IPv6 {{.EnableIPv6}}')
    [ "$modes" = "isolated isolated IPv6 false" ] || fail "$network has the gateway modes '$modes'"
    bridge="br-$(network_value "$network" '{{.Id}}' | cut -c1-12)"
    address=$(python3 -c '
import fcntl, socket, struct, sys
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
    try:
        reply = fcntl.ioctl(probe.fileno(), 0x8915, struct.pack("256s", sys.argv[1].encode()[:15]))
        print(socket.inet_ntoa(reply[20:24]))
    except OSError:
        print("none")
' "$bridge")
    printf '%s (%s): host address %s\n' "$network" "$bridge" "$address"
    [ "$address" = none ] || fail "the host has the address $address on $network"
done
# Positive control: the gateway reaches the listener over egress (mode nat).
egress_host=$(network_value egress '{{range .IPAM.Config}}{{.Gateway}}{{end}}')
case $(connect_from gateway "$host_port" "$egress_host") in
    "$egress_host open") ;;
    *) fail "the check does not work: the gateway cannot reach the host at $egress_host" ;;
esac
# no_host SERVICE ADDRESS...: the service reaches the host's listener at none.
no_host() {
    service=$1
    shift
    reached=$(connect_from "$service" "$host_port" "$@")
    printf '%s to the host: %s\n' "$service" "$(printf '%s' "$reached" | tr '\n' ',')"
    case $reached in
        *open*) fail "$service reaches a service on the host" ;;
    esac
}
# shellcheck disable=SC2046 # one argument per address
no_host downloader $(first_hosts downloader-backend downloader-gateway) "$egress_host"
# shellcheck disable=SC2046 # one argument per address
no_host worker $(first_hosts backend) "$egress_host"
# shellcheck disable=SC2046 # one argument per address
no_host transcoder $(first_hosts backend) "$egress_host"
# The metadata worker has a way out, metadata-egress, and through it every
# address of the host is reachable (MW-3, below).
# shellcheck disable=SC2046 # one argument per address
no_host metadata $(first_hosts metadata-backend)
# Not internal, so not isolated: the metadata worker's own way out (MW-3).
metadata_host=$(network_value metadata-egress '{{range .IPAM.Config}}{{.Gateway}}{{end}}')
printf 'metadata to the host over metadata-egress (not internal, MW-3): %s\n' \
    "$(connect_from metadata "$host_port" "$metadata_host")"
kill "$host_listener" 2>/dev/null || true
host_listener=""
# Only internal networks, IPv6 off: no IPv6 address but the loopback's.
for service in downloader worker subscriptions transcoder; do
    interfaces=$(compose exec -T "$service" sh -c 'cat /proc/net/if_inet6 2>/dev/null || true' \
        | awk '{ print $6 }' | sort -u | tr '\n' ' ')
    printf '%s IPv6 interfaces: %s\n' "$service" "${interfaces:-none}"
    case $interfaces in
        "" | "lo ") ;;
        *) fail "$service has IPv6 addresses on $interfaces" ;;
    esac
done
echo "no internal network gives the host an address; the downloader and the workers do not reach it"

log "checking that only Core mounts profiles/ (Security AV-3)"
for service in core worker subscriptions transcoder downloader metadata gateway postgres valkey; do
    # shellcheck disable=SC2016 # a Go template, not shell
    profiles=$($sudo docker inspect \
        --format '{{range .Mounts}}{{if eq .Source "'"$root/profiles"'"}}{{.Destination}}:{{.RW}} {{end}}{{end}}' \
        "$(compose ps --quiet "$service")")
    expected=""
    if [ "$service" = core ]; then
        expected="/srv/framehall/profiles:true "
    fi
    [ "$profiles" = "$expected" ] \
        || fail "$service mounts profiles/ as '$profiles', not as '$expected'"
done
compose exec -T core sh -c "printf 'x\n' > /srv/framehall/profiles/stack-test && rm /srv/framehall/profiles/stack-test" \
    || fail "Core cannot write profiles/"
echo "only Core mounts profiles/, and it can write there"

log "checking that only Core is told where Studio is"
for service in core worker subscriptions transcoder downloader metadata gateway; do
    studio=$(compose exec -T "$service" printenv FRAMEHALL_STUDIO_DIR || true)
    expected=""
    if [ "$service" = core ]; then
        expected=/opt/framehall/studio
    fi
    [ "$studio" = "$expected" ] \
        || fail "$service has FRAMEHALL_STUDIO_DIR='$studio', not '$expected'"
done
compose exec -T core test -f /opt/framehall/studio/index.html \
    || fail "the image holds no built Studio"
echo "Core alone has FRAMEHALL_STUDIO_DIR, and the image holds the built Studio"

log "checking the metadata worker's mounts, secrets, limits and settings"
# shellcheck disable=SC2016 # a Go template, not shell
mounts=$($sudo docker inspect --format '{{range .Mounts}}{{.Destination}}:{{.RW}} {{end}}' \
    "$(compose ps --quiet metadata)" | tr ' ' '\n' | sed '/^$/d' | sort | tr '\n' ' ')
printf 'metadata mounts: %s\n' "$mounts"
[ "$mounts" = "/run/secrets/metadata_database_url:false /run/secrets/metadata_redis_url:false /run/secrets/tmdb_api_key:false /srv/framehall/metadata:true " ] \
    || fail "the metadata worker mounts more or other than metadata/ and its secrets"
for service in core metadata; do
    compose exec -T "$service" test -r /run/secrets/tmdb_api_key \
        || fail "$service cannot read the TMDB key"
    [ "$(compose exec -T "$service" printenv FRAMEHALL_TMDB_API_KEY_FILE)" = /run/secrets/tmdb_api_key ] \
        || fail "$service does not know where the TMDB key is"
done
for service in worker subscriptions transcoder downloader; do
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
unset downloader_password

log "checking that the workers use their own database roles and Valkey users (Security CONT-06)"
connected=$(psql "SELECT string_agg(DISTINCT usename, ' ' ORDER BY usename) FROM pg_stat_activity WHERE usename LIKE 'framehall\_%'")
printf 'database roles connected: %s\n' "$connected"
for service in worker subscriptions transcoder metadata; do
    expected="${service}_database_url ${service}_redis_url "
    if [ "$service" = metadata ]; then
        expected="$expected""tmdb_api_key "
    fi
    mounted=$(compose exec -T "$service" ls /run/secrets | tr '\n' ' ')
    [ "$mounted" = "$expected" ] || fail "$service has other secrets: $mounted"
    case " $connected " in
        *" framehall_$service "*) ;;
        *) fail "no connection of $service's role framehall_$service" ;;
    esac
    # shellcheck disable=SC2016 # Python, not shell
    role=$(compose exec -T -e SERVICE="$service" "$service" /opt/framehall/venv/bin/python -c '
import asyncio, os, pathlib, asyncpg
url = pathlib.Path("/run/secrets/" + os.environ["SERVICE"] + "_database_url").read_text().strip()
async def main():
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    row = await conn.fetchrow(
        "SELECT current_user AS name, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication"
        " FROM pg_roles WHERE rolname = current_user")
    print(row["name"], end=" ")
    print("powers:" + str(any(row[k] for k in ("rolsuper", "rolcreaterole", "rolcreatedb", "rolbypassrls", "rolreplication"))), end=" ")
    # Some roles may read a few columns of these tables (the stale-session
    # sweep of the transcoder, the account checks of the subscription
    # cycle, the time of its own audit entries), never password or token
    # hashes or what the audit log records.
    for name, query in (
        ("passwords", "SELECT password_hash FROM users LIMIT 1"),
        ("tokens", "SELECT refresh_token_hash FROM auth_sessions LIMIT 1"),
        ("audit", "SELECT details FROM audit_events LIMIT 1"),
    ):
        try:
            await conn.fetchval(query)
            print(name + ":readable", end=" ")
        except asyncpg.InsufficientPrivilegeError:
            print(name + ":denied", end=" ")
    try:
        await conn.execute("COPY (SELECT 1) TO PROGRAM '"'"'true'"'"'")
        print("program:allowed", end=" ")
    except asyncpg.InsufficientPrivilegeError:
        print("program:denied", end=" ")
    await conn.close()
asyncio.run(main())
')
    printf '%s database role: %s\n' "$service" "$role"
    [ "$role" = "framehall_$service powers:False passwords:denied tokens:denied audit:denied program:denied " ] \
        || fail "$service's database role is not limited as expected"

    password=$($sudo sed -n "s|^redis://$service:\(.*\)@valkey:6379/0\$|\1|p" \
        "$root/config/secrets/${service}_redis_url")
    [ -n "$password" ] || fail "${service}_redis_url has an unexpected form"
    denied=$(as_owner ACL LOG | grep -cx "$service" || true)
    [ "$denied" = 0 ] || { as_owner ACL LOG; fail "Valkey refused something $service did"; }
    as_service() {
        compose exec -T -e REDISCLI_AUTH="$password" valkey valkey-cli --user "$service" "$@"
    }
    [ "$(as_service PING)" = PONG ] || fail "$service's Valkey user cannot connect"
    # Its own hint channels and the wake channel only (CONT-06).
    case $service in
        worker) own=media other=default ;;
        subscriptions) own=default other=media ;;
        transcoder) own="transcode copies" other=metadata ;;
        metadata) own=metadata other=default ;;
    esac
    for channel in framehall:jobs:wake $(for queue in $own; do printf 'framehall:hints:%s:0 ' "$queue"; done); do
        reply=$(as_service PUBLISH "$channel" '{}' 2>&1 || true)
        case $reply in
            [0-9]*) printf '%-10s %-40s allowed\n' "$service" "PUBLISH $channel:" ;;
            *) fail "$service's Valkey user may not publish on $channel: $reply" ;;
        esac
    done
    # Not the event bus: its messages name their audience (Security DR-5).
    set -f
    for refused in "PUBLISH framehall:events:0 x" "PUBLISH framehall:hints:$other:0 x" "GET framehall:jobs:wake" \
        "CONFIG GET requirepass" "FLUSHALL" "ACL LIST"; do
        # shellcheck disable=SC2086 # the command's words
        reply=$(as_service $refused 2>&1 || true)
        case $reply in
            NOPERM*) printf '%-10s %-40s %s\n' "$service" "$refused:" "${reply%% to *}" ;;
            *) fail "$service's Valkey user may $refused: $reply" ;;
        esac
    done
    set +f
done

log "checking that a scan on the media queue reaches an event socket through the hints (CONT-06)"
# The worker may not publish events; it publishes ids on its hint channel, and
# Core reads the rows and sends the events. The end of a scan and its job
# finishing come only from the worker (its start may fold into the end: Core
# collects hints for a moment and reports what the rows say then).
# The refusals above came from this test's own probes; start the log afresh.
as_owner ACL LOG RESET >/dev/null
token=$($sudo cat "$root/config/core/setup-token")
access=$(curl --silent --show-error --noproxy '*' --max-time 20 -H 'Content-Type: application/json' \
    -d "{\"setup_token\": \"$token\", \"username\": \"stacktest\", \"password\": \"Stack-Test-Hall-Konto-2026\", \"device_name\": \"stack test\", \"platform\": \"other\"}" \
    "http://127.0.0.1:$core_port/api/v1/setup" \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["access_token"])') \
    || fail "the setup did not give an access token"
unset token
$sudo mkdir "$root/media/stack-test-library"
# shellcheck disable=SC2016 # Python, not shell
events=$(compose exec -T -e FH_ACCESS="$access" core /opt/framehall/venv/bin/python -c '
import asyncio, json, os, urllib.request
import websockets
access = os.environ["FH_ACCESS"]
async def main():
    seen = []
    async with websockets.connect("ws://127.0.0.1:8080/api/v1/events") as socket:
        await socket.send(json.dumps({"type": "auth", "token": access}))
        first = json.loads(await asyncio.wait_for(socket.recv(), 10))
        if first["type"] != "auth.ok":
            raise SystemExit("no auth.ok: " + first["type"])
        request = urllib.request.Request(
            "http://127.0.0.1:8080/api/v1/libraries",
            data=json.dumps({"name": "Stack test", "kind": "movies",
                             "roots": ["/srv/framehall/media/stack-test-library"]}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + access})
        with urllib.request.urlopen(request, timeout=20) as response:
            library = json.load(response)["id"]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 120
        finished = succeeded = False
        while not (finished and succeeded) and loop.time() < deadline:
            try:
                message = json.loads(await asyncio.wait_for(socket.recv(), deadline - loop.time()))
            except TimeoutError:
                break
            data = message.get("data") or {}
            if message["type"] == "library.updated" and data.get("library_id") == library:
                seen.append("library.updated:" + data["change"])
                finished = finished or data["change"] == "scan_finished"
            elif message["type"] == "jobs.changed":
                for job in data["jobs"]:
                    seen.append("jobs.changed:" + job["queue"] + ":" + job["state"])
                    succeeded = succeeded or (job["queue"] == "media" and job["state"] == "succeeded")
    print(" ".join(seen))
asyncio.run(main())
') || fail "the event socket check failed: $events"
unset access
printf 'events: %s\n' "$events"
case " $events " in
    *" library.updated:scan_finished "*) ;;
    *) fail "no scan_finished from the worker reached the socket" ;;
esac
case " $events " in
    *" jobs.changed:media:succeeded "*) ;;
    *) fail "the finished media job did not reach the socket" ;;
esac
$sudo rmdir "$root/media/stack-test-library"
for service in worker subscriptions transcoder metadata; do
    if compose logs --no-color "$service" | grep -E 'hint_publishing_not_permitted|event_publishing_not_permitted'; then
        fail "Valkey refused $service a hint or an event"
    fi
done
denied=$(as_owner ACL LOG | grep -cxE 'worker|subscriptions|transcoder|metadata' || true)
[ "$denied" = 0 ] || { as_owner ACL LOG; fail "Valkey refused a worker something during the scan"; }
echo "the end of the scan and its finished job reached the socket; Valkey refused no worker anything"
unset owner_password password own other

log "checking that the subscription cycle mounts nothing but its secrets and is limited"
# shellcheck disable=SC2016 # a Go template, not shell
mounts=$($sudo docker inspect --format '{{range .Mounts}}{{.Destination}}:{{.RW}} {{end}}' \
    "$(compose ps --quiet subscriptions)" | tr ' ' '\n' | sed '/^$/d' | sort | tr '\n' ' ')
printf 'subscriptions mounts: %s\n' "$mounts"
[ "$mounts" = "/run/secrets/subscriptions_database_url:false /run/secrets/subscriptions_redis_url:false " ] \
    || fail "the subscription cycle mounts more than its secrets"
# shellcheck disable=SC2016 # a Go template, not shell
limits=$($sudo docker inspect \
    --format '{{.HostConfig.PidsLimit}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}} {{.Config.StopTimeout}} {{range $path, $_ := .HostConfig.Tmpfs}}{{$path}}{{end}}' \
    "$(compose ps --quiet subscriptions)")
printf 'subscriptions pids, memory, memory+swap, stop timeout, tmpfs: %s\n' "$limits"
[ "$limits" = "128 536870912 536870912 45 /tmp" ] \
    || fail "the subscription cycle is not limited to 128 processes, 512 MiB without swap, 45 s to stop and a /tmp tmpfs"
[ "$(compose exec -T subscriptions printenv FRAMEHALL_SOURCES_IMPORT_ROOTS)" = /srv/framehall/media/Downloads ] \
    || fail "the subscription cycle has another import root"
if compose exec -T worker printenv FRAMEHALL_SOURCES_IMPORT_ROOTS >/dev/null; then
    fail "the worker still has the import root setting"
fi
echo "the subscription cycle mounts only its secrets, has its limits and the import root setting; the worker has not"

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
log "GET / over HTTPS by host name: Studio through Caddy"
sh "$repo/deploy/tests/studio-check.sh" "https://framehall.test:$https_port" --cacert "$ca" \
    --resolve "framehall.test:$https_port:127.0.0.1" \
    || fail "Studio is not served as expected through Caddy"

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

# Core trusts forwarded headers only from the network it shares with Caddy
# alone: the workers share the backend network with Core and must not be able
# to pick the address Core logs and rate-limits (Security API-06).
log "checking that Core trusts forwarded headers only from Caddy's network"
frontend=$($sudo docker network inspect \
    --format '{{.EnableIPv6}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' "${project}_frontend")
printf 'frontend: %s members: %s\n' "$frontend" "$(members frontend)"
[ "$frontend" = "false $frontend_subnet " ] \
    || fail "the frontend network is '$frontend', not IPv4-only $frontend_subnet"
[ "$(members frontend)" = "${project}-caddy-1 ${project}-core-1 " ] \
    || fail "the frontend network holds more than Caddy and Core: $(members frontend)"
[ "$caddy_ip" = "$(ips caddy | tr -d ' ')" ] || fail "Caddy is on more than one network"
python3 -c 'import ipaddress, sys
sys.exit(ipaddress.ip_address(sys.argv[1]) not in ipaddress.ip_network(sys.argv[2]))' \
    "$caddy_ip" "$frontend_subnet" || fail "Caddy's address $caddy_ip is not in $frontend_subnet"
trusted=$(compose exec -T core printenv FRAMEHALL_TRUSTED_PROXIES)
[ "$trusted" = "$frontend_subnet" ] || fail "Core trusts '$trusted', not $frontend_subnet alone"
probe="probe-$$-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
status=$(python_in worker '
import http.client, sys
connection = http.client.HTTPConnection("core", 8080, timeout=10)
connection.request("GET", "/health/live?" + sys.argv[1], headers={"X-Forwarded-For": "203.0.113.7"})
print(connection.getresponse().status)
' "$probe")
[ "$status" = 200 ] || fail "the worker's probe got $status from Core"
worker_ip=$(ips worker | tr -d ' ')
access=$(compose logs --no-color --no-log-prefix core | grep -F "$probe" || true)
printf '%s\n' "$access"
[ -n "$access" ] || fail "no access log line for the worker's probe"
case $access in
    *203.0.113.7*) fail "Core took a worker's X-Forwarded-For as its address" ;;
    *"$worker_ip:"*) ;;
    *) fail "Core did not log the worker's own address $worker_ip" ;;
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

log "checking that init-data-root.sh moves profile pictures to profiles/ once (Security AV-3)"
init_root() {
    $sudo "$repo/deploy/scripts/init-data-root.sh" "$@"
}
moving="$root/avatars-root"
$sudo mkdir -p "$moving"
init_root "$moving" >/dev/null
[ "$($sudo stat -c '%u %a' "$moving/profiles")" = "10001 750" ] \
    || fail "profiles/ is not 10001, mode 0750"
picture=0123456789abcdef0123456789abcdef.jpg
other=fedcba9876543210fedcba9876543210.jpg
old="$moving/metadata/avatars"
new="$moving/profiles/avatars"
$sudo mkdir -p "$old/ab" "$old/cd" "$old/zz"
printf 'jpeg\n' | $sudo tee "$old/ab/$picture" "$old/cd/$picture" "$old/zz/$picture" \
    "$old/ab/not-a-picture.jpg" >/dev/null
# A link, a second name of a file (two links) and a folder Core never names.
$sudo ln -s /etc/hostname "$old/ab/$other"
$sudo ln "$old/zz/$picture" "$old/cd/$other"
$sudo chown -R 10001:10001 "$old"
$sudo chmod 0644 "$old/ab/$picture"
moved=$(init_root "$moving" | grep '^moved' || true)
printf '%s\n' "$moved"
[ "$moved" = "moved    2 profile pictures from $old to $new" ] \
    || fail "init-data-root.sh did not move exactly the two profile pictures"
for name in "ab/$picture" "cd/$picture"; do
    [ "$($sudo stat -c '%u %g %a %h' "$new/$name")" = "10001 10001 600 1" ] \
        || fail "the moved picture $name is not 10001's alone with mode 0600"
    [ "$($sudo cat "$new/$name")" = jpeg ] || fail "the moved picture $name changed"
    $sudo test ! -e "$old/$name" || fail "metadata/avatars/$name is still there"
done
[ "$($sudo stat -c '%u %a' "$new" "$new/ab" "$new/cd" | sort -u)" = "10001 750" ] \
    || fail "the folders in profiles/avatars are not 10001's with mode 0750"
for kept in "ab/$other" ab/not-a-picture.jpg "zz/$picture" "cd/$other"; do
    $sudo test -e "$old/$kept" || $sudo test -L "$old/$kept" \
        || fail "init-data-root.sh moved or removed metadata/avatars/$kept"
    $sudo test ! -e "$new/$kept" || fail "init-data-root.sh moved metadata/avatars/$kept"
done
$sudo test ! -e "$moving/.profiles-moving" || fail "the root-only folder of the move is left"
# Once: profiles/avatars exists, so a picture that turns up later stays.
$sudo mkdir -p "$old/ef"
printf 'later\n' | $sudo tee "$old/ef/$picture" >/dev/null
[ -z "$(init_root "$moving" | grep '^moved' || true)" ] || fail "a second run moved pictures"
$sudo test -f "$old/ef/$picture" || fail "a second run moved metadata/avatars/ef/$picture"
# An interrupted move goes on: the root-only folder holds a picture already.
$sudo rm -rf "$new"
$sudo mkdir -m 0700 "$moving/.profiles-moving"
$sudo mkdir -p "$moving/.profiles-moving/in/12"
printf 'staged\n' | $sudo tee "$moving/.profiles-moving/in/12/$other" >/dev/null
moved=$(init_root "$moving" | grep '^moved' || true)
printf '%s\n' "$moved"
[ "$moved" = "moved    2 profile pictures from $old to $new" ] \
    || fail "init-data-root.sh did not finish the interrupted move"
[ "$($sudo cat "$new/12/$other")" = staged ] && [ "$($sudo cat "$new/ef/$picture")" = later ] \
    || fail "the interrupted move lost a picture"
$sudo test ! -e "$moving/.profiles-moving" || fail "the finished move left its folder"
# profiles/avatars as a link (Core can make one): nothing moves through it.
$sudo rm -rf "$new"
$sudo ln -s "$root/elsewhere-avatars" "$new"
$sudo mkdir -p "$root/elsewhere-avatars" "$old/34"
printf 'jpeg\n' | $sudo tee "$old/34/$picture" >/dev/null
[ -z "$(init_root "$moving" | grep '^moved' || true)" ] || fail "pictures moved into a link"
[ -z "$($sudo ls -A "$root/elsewhere-avatars")" ] || fail "a picture went where the link points"
# A leftover root-only folder next to an existing profiles/avatars is named.
$sudo mkdir -m 0700 "$moving/.profiles-moving"
warned=$(init_root "$moving" 2>&1 >/dev/null || true)
case $warned in
    *"$moving/.profiles-moving holds profile pictures from an interrupted move"*) ;;
    *) fail "init-data-root.sh did not name the folder of an interrupted move: $warned" ;;
esac
echo "two pictures moved once, fresh files 10001's alone with mode 0600; links, second names, foreign names stay; an interrupted move goes on"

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
