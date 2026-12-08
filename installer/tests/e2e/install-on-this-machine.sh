#!/bin/sh
# End-to-end test of the installer on a DISPOSABLE machine (WP-I6).
#
# It installs FRAMEHALL for real, as root, and removes it again at the end:
#   1. unattended installation with HTTPS (Caddy's internal CA), checked with
#      curl against the CA under a host name and the IP address
#   2. a second installation is refused
#   3. an interrupted installation continues with --resume
#   4. tmdb-key stores a TMDB key, Core and the metadata worker get it, and
#      removes it again
#   5. direct mode with plain HTTP and an existing media directory, a
#      server name with $ and # that Compose must pass on literally, a
#      TMDB key from --tmdb-key-file, another gateway subnet and a frontend
#      subnet in netmask form, which .env gets in prefix form
#   6. a data directory that another user owns is refused before any change
# Every run checks the state file, the log file and that the setup token,
# when Core creates one, reaches neither the log nor the unattended output;
# a TMDB key reaches neither of them either.
#
# Usage (as root, on a VM or a CI runner you can throw away):
#   docker build --tag framehall-core:local --file core/Dockerfile .
#   FRAMEHALL_E2E_DISPOSABLE=yes installer/tests/e2e/install-on-this-machine.sh
#
# Environment: FRAMEHALL_IMAGE (default framehall-core:local),
# FRAMEHALL_E2E_KEEP=1 keeps the last installation for inspection.
# Needs: docker with the compose plugin, python3 (3.11 or later), curl.
# The procedure for VMs is in docs/INSTALLATION.md ("Testing the installer").
set -eu

# shellcheck source=installer/tests/e2e/lib.sh
. "$(dirname "$0")/lib.sh"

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

key_file=$data_root/config/secrets/tmdb_api_key
# check_tmdb_key KEY OUTPUT...: the file, Core and the metadata worker hold KEY
# (empty: no key), and neither the log nor the OUTPUT files show it.
check_tmdb_key() {
    expected=$1
    shift
    [ "$(stat -c '%u %a' "$key_file")" = "10001 400" ] ||
        fail "$key_file is not a file of uid 10001 with mode 0400"
    [ "$(cat "$key_file")" = "$expected" ] || fail "$key_file does not hold the expected key"
    for service in core metadata; do
        [ "$(docker exec "framehall-$service-1" cat /run/secrets/tmdb_api_key)" = "$expected" ] ||
            fail "$service does not read the expected key"
    done
    [ -z "$expected" ] && return 0
    for file in "$install_log" "$@"; do
        if grep -qF "$expected" "$file"; then fail "the TMDB key is in $file"; fi
    done
}

# Made up, in the two forms TMDB hands out; Core checks only the form.
tmdb_token=eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJmcmFtZWhhbGwtZTJlIn0.ZTJlLXNpZ25hdHVyZS1vbmx5
tmdb_api_key=0123456789abcdef0123456789abcdef

log "1. unattended installation with HTTPS"
# The metadata language and country come from the locale.
(
    LC_ALL=de_DE.UTF-8
    export LC_ALL
    installer --yes --data-root "$data_root" --image "$image" \
        --site-address framehall.test --site-address 127.0.0.1
) | tee "$work/install.out"
grep -q '^FRAMEHALL is installed and ready\.$' "$work/install.out" || fail "no success message"
check_state complete
check_ready https://framehall.test/health/ready --cacert "$ca" --resolve framehall.test:443:127.0.0.1
check_ready https://127.0.0.1/health/ready --cacert "$ca"
[ "$(curl --silent --noproxy '*' -o /dev/null -w '%{http_code}' http://127.0.0.1/)" = 308 ] ||
    fail "HTTP does not redirect to HTTPS"
check_token_not_shown "$work/install.out"
# The apps download the root and show its fingerprint, a TV the short form (the
# first 16 hex digits in groups of four); the summary prints both.
fingerprint=$(openssl x509 -in "$ca" -noout -fingerprint -sha256 | sed 's/^[^=]*=//')
short=$(printf '%s' "$fingerprint" | tr -d : | cut -c1-16 | sed 's/..../& /g; s/ $//')
root_ca_url=https://framehall.test/.well-known/framehall/root-ca.crt
grep -qF "Its SHA-256 fingerprint is $fingerprint (short form $short). FRAMEHALL's apps download it from $root_ca_url" \
    "$work/install.out" || fail "the summary does not give the root's fingerprints and address"
curl --fail --silent --show-error --noproxy '*' --cacert "$ca" -o "$work/served-root.crt" \
    https://127.0.0.1/.well-known/framehall/root-ca.crt
cmp -s "$work/served-root.crt" "$ca" || fail "Caddy serves another root certificate"
echo "root certificate served and printed, SHA-256 $fingerprint, short form $short"
# The transcoder gets half of this machine's memory, from 2 to 8 GiB, and no swap.
expected_mib=$(awk '/^MemTotal:/ { print int($2 / 2048) }' /proc/meminfo)
if [ "$expected_mib" -lt 2048 ]; then expected_mib=2048; fi
if [ "$expected_mib" -gt 8192 ]; then expected_mib=8192; fi
grep -qx "FRAMEHALL_TRANSCODER_MEMORY_LIMIT='${expected_mib}m'" "$data_root/config/compose/.env" ||
    fail "the .env does not give the transcoder ${expected_mib}m"
limits=$(docker inspect framehall-transcoder-1 --format '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}')
[ "$limits" = "$((expected_mib * 1048576)) $((expected_mib * 1048576))" ] ||
    fail "the transcoder's memory and memory+swap limits are $limits, not ${expected_mib}m"
echo "transcoder memory limit ${expected_mib}m without swap"
# The metadata worker runs with the locale's language and country, and no
# TMDB key yet: the summary says how to add one.
for line in "FRAMEHALL_METADATA_LANGUAGE='de-DE'" "FRAMEHALL_METADATA_COUNTRY='DE'"; do
    grep -qx "$line" "$data_root/config/compose/.env" || fail "the .env does not take the metadata language and country from the locale"
done
docker inspect framehall-metadata-1 --format '{{range .Config.Env}}{{println .}}{{end}}' |
    grep -qx 'FRAMEHALL_METADATA_LANGUAGE=de-DE' || fail "the metadata worker has another language"
[ "$(docker inspect framehall-metadata-1 --format '{{.State.Status}}')" = running ] ||
    fail "the metadata worker is not running"
[ "$(stat -c '%u %a %s' "$data_root/config/secrets/tmdb_api_key")" = "10001 400 0" ] ||
    fail "config/secrets/tmdb_api_key is not an empty file of uid 10001 with mode 0400"
grep -qF 'tmdb-key --yes' "$work/install.out" || fail "the summary does not say how to add a TMDB key"
grep -qF "set FRAMEHALL_SEARCH_LOOKUPS=false in $data_root/config/compose/.env" "$work/install.out" ||
    fail "the summary does not say how to keep searches on this server"
[ "$(docker exec framehall-core-1 printenv FRAMEHALL_SEARCH_LOOKUPS)" = true ] ||
    fail "Core does not have search lookups on by default"
echo "metadata worker running with de-DE and DE, empty TMDB key file"
# The downloader's only way out is the egress gateway, on the default subnet.
[ "$(docker inspect framehall-gateway-1 --format '{{.State.Health.Status}}')" = healthy ] ||
    fail "the egress gateway is not healthy"
[ "$(docker network inspect framehall_downloader-gateway --format '{{.Internal}} {{range .IPAM.Config}}{{.Subnet}}{{end}}')" = "true 10.217.38.0/28" ] ||
    fail "the downloader-gateway network is not internal with the subnet 10.217.38.0/28"
docker exec framehall-downloader-1 printenv FRAMEHALL_SOURCES_EGRESS_GATEWAY | grep -qx 'gateway:3128' ||
    fail "the downloader does not use the egress gateway"
echo "egress gateway healthy on 10.217.38.0/28, used by the downloader"
# Core trusts forwarded headers only from the network it shares with Caddy.
[ "$(docker network inspect framehall_frontend --format '{{.EnableIPv6}} {{range .IPAM.Config}}{{.Subnet}}{{end}}')" = "false 10.217.37.0/28" ] ||
    fail "the frontend network is not IPv4-only with the subnet 10.217.37.0/28"
[ "$(docker exec framehall-core-1 printenv FRAMEHALL_TRUSTED_PROXIES)" = 10.217.37.0/28 ] ||
    fail "Core trusts more than the frontend network"
echo "Core trusts forwarded headers only from the frontend network 10.217.37.0/28"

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

log "4. tmdb-key stores a TMDB key and removes it again"
tmdb_key() {
    framehall_installer tmdb-key --deploy-dir "$repo/deploy" "$@"
}
code=0
tmdb_key </dev/null >"$work/tmdb-show.out" 2>&1 || code=$?
[ "$code" = 3 ] || { cat "$work/tmdb-show.out"; fail "tmdb-key without --yes ended with $code, not 3"; }
grep -qF 'Restart Core and the metadata worker' "$work/tmdb-show.out" ||
    fail "tmdb-key without --yes does not say what it does"
check_tmdb_key ""
core_before=$(docker inspect framehall-core-1 --format '{{.Id}}')
printf '%s\n' "$tmdb_token" | tmdb_key --yes | tee "$work/tmdb-key.out"
check_tmdb_key "$tmdb_token" "$work/tmdb-key.out"
[ "$(docker inspect framehall-core-1 --format '{{.Id}}')" != "$core_before" ] ||
    fail "Core was not recreated"
check_ready https://127.0.0.1/health/ready --cacert "$ca"
(umask 077 && printf '%s\n' "$tmdb_api_key" >"$work/tmdb-api-key")
tmdb_key --yes --file "$work/tmdb-api-key" | tee "$work/tmdb-key-file.out"
check_tmdb_key "$tmdb_api_key" "$work/tmdb-key-file.out"
if printf 'not-a-tmdb-key\n' | tmdb_key --yes >"$work/tmdb-wrong.out" 2>&1; then
    fail "tmdb-key accepted a wrong key"
fi
if grep -qF 'not-a-tmdb-key' "$work/tmdb-wrong.out"; then fail "tmdb-key repeats a wrong key"; fi
check_tmdb_key "$tmdb_api_key"
tmdb_key --yes --remove | tee "$work/tmdb-remove.out"
[ "$(stat -c %s "$key_file")" = 0 ] || fail "--remove did not empty $key_file"
check_tmdb_key ""
check_ready https://127.0.0.1/health/ready --cacert "$ca"
echo "tmdb-key stored a token and an API key for Core and the metadata worker, refused a wrong one, removed it"

log "5. direct mode with plain HTTP, an existing media directory and a TMDB key file"
remove_installation
mkdir -p /srv/framehall-e2e-media/movies
(umask 077 && printf '%s\n' "$tmdb_token" >"$work/tmdb-token")
# shellcheck disable=SC2016 # the $ is meant literally
server_name='Kino $HOME #1'
installer --yes --data-root "$data_root" --image "$image" --access direct --core-port 8080 \
    --allow-plain-http --media-root /srv/framehall-e2e-media --server-name "$server_name" \
    --metadata-language fr --metadata-country fr --tmdb-key-file "$work/tmdb-token" \
    --gateway-subnet 10.217.39.0/28 --frontend-subnet 10.217.40.0/255.255.255.240 |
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
for line in "FRAMEHALL_METADATA_LANGUAGE='fr'" "FRAMEHALL_METADATA_COUNTRY='FR'"; do
    grep -qx "$line" "$data_root/config/compose/.env" || fail "the .env does not have the metadata language and country from the options"
done
echo "metadata language and country from the options: fr, FR"
check_tmdb_key "$tmdb_token" "$work/direct.out"
if grep -qF 'tmdb-key --yes' "$work/direct.out"; then fail "the summary asks for a TMDB key that was given"; fi
echo "TMDB key from --tmdb-key-file stored for Core and the metadata worker, not printed or logged"
grep -qx "FRAMEHALL_GATEWAY_SUBNET='10.217.39.0/28'" "$data_root/config/compose/.env" ||
    fail "the .env does not have the gateway subnet from --gateway-subnet"
[ "$(docker network inspect framehall_downloader-gateway --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}')" = 10.217.39.0/28 ] ||
    fail "the downloader-gateway network does not have the subnet from --gateway-subnet"
[ "$(docker exec framehall-gateway-1 printenv FRAMEHALL_GATEWAY_CLIENTS)" = 10.217.39.0/28 ] ||
    fail "the gateway does not serve the subnet from --gateway-subnet"
[ "$(docker inspect framehall-downloader-1 --format '{{.State.Health.Status}}')" = healthy ] ||
    fail "the downloader is not healthy on the other subnet"
echo "gateway subnet from --gateway-subnet: 10.217.39.0/28"
# A netmask form passes the installer's check; Docker takes only the prefix form.
grep -qx "FRAMEHALL_FRONTEND_SUBNET='10.217.40.0/28'" "$data_root/config/compose/.env" ||
    fail "the .env does not have the frontend subnet from --frontend-subnet in prefix form"
[ "$(docker network inspect framehall_frontend --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}')" = 10.217.40.0/28 ] ||
    fail "the frontend network does not have the subnet from --frontend-subnet"
echo "frontend subnet from --frontend-subnet 10.217.40.0/255.255.255.240: 10.217.40.0/28"

log "6. a data directory that another user owns is refused"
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

log "PASS: installed, refused a second installation, resumed, TMDB key stored and removed, direct mode with a key file, refused a foreign data directory"
