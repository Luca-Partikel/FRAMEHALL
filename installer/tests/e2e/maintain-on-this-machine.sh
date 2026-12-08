#!/bin/sh
# End-to-end test of the maintenance commands on a DISPOSABLE machine (WP-I7).
#
# It installs FRAMEHALL for real, as root, then:
#   1. backup, a change, restore: the change is gone, earlier data is back;
#      a copy holding a file of another user is refused
#   2. update to another image: backup first, new version recorded, the
#      administrator's own .env line kept
#   3. update to an image that does not start: rolls back by itself
#   4. rollback by hand to the version before the first update
#   5. diagnose finds a broken installation, repair fixes it
#   6. uninstall keeping the data, install again on it with --reuse-data
#   7. uninstall deleting the data: media and backups stay; a new
#      installation gets the data back from the before-uninstall backup
# and removes everything at the end.
#
# Usage (as root, on a VM or a CI runner you can throw away):
#   docker build --tag framehall-core:local --file core/Dockerfile .
#   FRAMEHALL_E2E_DISPOSABLE=yes installer/tests/e2e/maintain-on-this-machine.sh
#
# Environment and needs: as install-on-this-machine.sh. It tags the image
# as framehall-core:e2e-next and builds framehall-core:e2e-broken from it
# (no download); both are removed at the end.
set -eu

# shellcheck source=installer/tests/e2e/lib.sh
. "$(dirname "$0")/lib.sh"

next=framehall-core:e2e-next
broken=framehall-core:e2e-broken
https="https://127.0.0.1/health/ready"

remove_images() {
    docker image rm "$broken" "$next" >/dev/null 2>&1 || true
}
e2e_cleanup=remove_images

# maintain COMMAND [ARGS]: a maintenance command with the deployment bundle.
maintain() {
    command=$1
    shift
    framehall_installer "$command" --deploy-dir "$repo/deploy" "$@"
}

# sql STATEMENT: one statement in the FRAMEHALL database; prints the result.
sql() {
    (cd "$data_root/config/compose" &&
        docker compose exec -T postgres psql -U framehall -d framehall -tAc "$1")
}

# table_exists NAME: prints t or f.
table_exists() {
    sql "SELECT to_regclass('public.$1') IS NOT NULL"
}

# backup_named REASON: the newest backup with this reason.
backup_named() {
    find "$data_root/backups" -mindepth 1 -maxdepth 1 -name "framehall-*-$1" | sort | tail -n 1
}

log "0. installation with HTTPS"
installer --yes --data-root "$data_root" --image "$image" --site-address 127.0.0.1 \
    >"$work/install.out"
check_state complete "$image"
check_ready "$https" --cacert "$ca"
sql "CREATE TABLE e2e_kept (x int); INSERT INTO e2e_kept VALUES (7)" >/dev/null

log "1. backup, a change, restore"
maintain backup | tee "$work/backup.out"
grep -q '^The backup is complete\.$' "$work/backup.out" || fail "backup failed"
manual=$(backup_named manual)
[ "$(stat -c %a "$manual")" = 700 ] || fail "$manual is not mode 700"
sql "CREATE TABLE e2e_after_backup (x int)" >/dev/null
echo "added after the backup" >"$data_root/metadata/e2e-added.txt"
chown 10001:10001 "$data_root/metadata/e2e-added.txt"
if maintain restore "$(basename "$manual")" >"$work/restore-ask.out"; then
    fail "restore ran without --yes"
fi
grep -q 'Run again with --yes' "$work/restore-ask.out" || fail "restore did not show its plan"
maintain restore "$(basename "$manual")" --yes | tee "$work/restore.out"
grep -q '^The backup is restored and FRAMEHALL is ready\.$' "$work/restore.out" ||
    fail "restore failed"
[ "$(table_exists e2e_after_backup)" = f ] || fail "the change after the backup is still there"
[ "$(sql 'SELECT x FROM e2e_kept')" = 7 ] || fail "data from before the backup is missing"
[ ! -e "$data_root/metadata/e2e-added.txt" ] || fail "metadata from after the backup is still there"
[ -n "$(backup_named before-restore)" ] || fail "no safety backup"
check_ready "$https" --cacert "$ca"
# A copy with a file of another user is refused before anything stops.
transfer=$data_root/e2e-transfer
cp -r "$manual" "$transfer"
chown 65534:65534 "$transfer/config.tar"
if maintain restore "$transfer" --yes >"$work/restore-foreign.out" 2>&1; then
    fail "a backup holding a file of another user was restored"
fi
grep -qF "config.tar belongs to user 65534, not root" "$work/restore-foreign.out" ||
    fail "the file of another user was not named"
grep -qF "sudo cp -r $transfer $data_root/backups/" "$work/restore-foreign.out" ||
    fail "no hint to copy the backup"
grep -qF "Nothing was changed." "$work/restore-foreign.out" || fail "the refusal changed something"
rm -rf "$transfer"
check_ready "$https" --cacert "$ca"

log "2. update to another image"
docker tag "$image" "$next"
# The administrator's own setting stays; with search lookups off, the
# summary has no search note.
printf 'FRAMEHALL_SEARCH_LOOKUPS=false\n' >>"$data_root/config/compose/.env"
# A profile picture where versions before profiles/ kept them (Security AV-3).
picture=ab/0123456789abcdef0123456789abcdef.jpg
[ ! -e "$data_root/profiles/avatars" ] || fail "profiles/avatars exists before the update"
mkdir -p "$data_root/metadata/avatars/ab"
printf 'e2e picture\n' >"$data_root/metadata/avatars/$picture"
chown -R 10001:10001 "$data_root/metadata/avatars"
maintain update --image "$next" --yes | tee "$work/update.out"
grep -q "^FRAMEHALL is updated to $next and ready\.$" "$work/update.out" || fail "update failed"
check_state complete "$next"
grep -qxF "FRAMEHALL_IMAGE='$next'" "$data_root/config/compose/.env" || fail ".env not updated"
grep -qxF "FRAMEHALL_SEARCH_LOOKUPS=false" "$data_root/config/compose/.env" ||
    fail "the update dropped the administrator's FRAMEHALL_SEARCH_LOOKUPS line"
[ "$(docker exec framehall-core-1 printenv FRAMEHALL_SEARCH_LOOKUPS)" = false ] ||
    fail "Core does not get FRAMEHALL_SEARCH_LOOKUPS=false from .env"
echo "the update kept FRAMEHALL_SEARCH_LOOKUPS=false from .env, and Core has it"
[ "$(stat -c '%u %g %a %h' "$data_root/profiles/avatars/$picture")" = "10001 10001 600 1" ] ||
    fail "the update did not move the profile picture to profiles/avatars"
[ ! -e "$data_root/metadata/avatars/$picture" ] || fail "the picture is still in metadata/avatars"
[ "$(docker exec framehall-core-1 cat "/srv/framehall/profiles/avatars/$picture")" = "e2e picture" ] ||
    fail "Core does not see the moved picture"
echo "the update moved the profile picture to profiles/avatars, where Core reads it"
first_update=$(backup_named before-update)
[ -n "$first_update" ] || fail "no before-update backup"
[ -f "$first_update/profiles.tar" ] || fail "the before-update backup has no profiles.tar"
check_ready "$https" --cacert "$ca"
maintain update --image "$next" | grep -q 'nothing to update' || fail "a second update was not a no-op"

log "3. an update that does not start rolls back"
cat >"$work/broken-entry" <<'SH'
#!/bin/sh
# Migrates, leaves a marker in the database, then refuses to serve.
if [ "$1" = migrate ]; then
    framehall migrate || exit 1
    exec python - <<'PY'
import asyncio, pathlib
import asyncpg
url = pathlib.Path("/run/secrets/database_url").read_text().strip()
url = url.replace("postgresql+asyncpg://", "postgresql://")
async def main():
    connection = await asyncpg.connect(url)
    await connection.execute("CREATE TABLE e2e_broken_version (x int)")
    await connection.close()
asyncio.run(main())
PY
fi
echo "e2e broken version: refusing to serve" >&2
exit 1
SH
cat >"$work/Dockerfile" <<EOF
FROM $next
COPY --chmod=755 broken-entry /usr/local/bin/broken-entry
ENTRYPOINT ["/usr/local/bin/broken-entry"]
EOF
docker build --quiet --tag "$broken" "$work" >/dev/null
if maintain update --image "$broken" --yes >"$work/broken.out" 2>&1; then
    cat "$work/broken.out"
    fail "the broken update reported success"
fi
grep -q "Rolled back: FRAMEHALL runs $next again" "$work/broken.out" ||
    { tail -n 30 "$work/broken.out"; fail "no rollback"; }
grep 'Rolled back' "$work/broken.out"
check_state complete "$next"
[ "$(table_exists e2e_broken_version)" = f ] || fail "the broken version's migration stayed"
[ "$(sql 'SELECT x FROM e2e_kept')" = 7 ] || fail "data lost in the rollback"
[ "$(cat "$data_root/profiles/avatars/$picture")" = "e2e picture" ] ||
    fail "the rolled back update lost the profile picture"
check_ready "$https" --cacert "$ca"

log "4. rollback by hand to the version before the first update"
maintain rollback "$(basename "$first_update")" --yes | tee "$work/rollback.out"
grep -q '^FRAMEHALL runs the version of the backup again, with its data\.$' "$work/rollback.out" ||
    fail "rollback failed"
check_state complete "$image"
# The version before the update: its picture is back in metadata/avatars,
# and profiles/ is as it was then.
[ "$(cat "$data_root/metadata/avatars/$picture")" = "e2e picture" ] ||
    fail "the rollback did not bring the picture back to metadata/avatars"
[ ! -e "$data_root/profiles/avatars" ] || fail "the rollback kept profiles/avatars"
echo "the rollback put the profile picture back where the older version reads it"
check_ready "$https" --cacert "$ca"

log "5. diagnose finds a broken installation, repair fixes it"
(cd "$data_root/config/compose" && docker compose stop core caddy) >/dev/null 2>&1
rm -rf "$data_root/cache"
echo "# changed by hand" >>"$data_root/config/compose/compose.yaml"
if framehall_installer diagnose >"$work/diagnose-broken.out" 2>&1; then
    cat "$work/diagnose-broken.out"
    fail "diagnose found no problem"
fi
grep -q "missing in $data_root: cache" "$work/diagnose-broken.out" || fail "missing cache/ not found"
grep -q 'PROBLEM\] core:' "$work/diagnose-broken.out" || fail "stopped core not found"
maintain repair --yes | tee "$work/repair.out"
grep -q '^FRAMEHALL is repaired and ready\.$' "$work/repair.out" || fail "repair failed"
[ -f "$data_root/config/compose/compose.yaml.previous" ] || fail "the edited file was not kept"
# Repair runs init-data-root.sh while FRAMEHALL is up: it stops the metadata
# worker first (Security MV-1) and moves the picture the rollback brought
# back, through the root-only folder.
grep -q "stopped the metadata worker while profile pictures move to profiles/" "$work/repair.out" ||
    fail "repair did not stop the metadata worker before the move"
[ "$(stat -c '%u %g %a' "$data_root/profiles/avatars/$picture")" = "10001 10001 600" ] ||
    fail "repair did not move the profile picture to profiles/avatars"
[ ! -e "$data_root/.profiles-moving" ] || fail "repair left the root-only folder of the move"
framehall_installer diagnose --output "$work/report.txt" | tee "$work/diagnose.out"
grep -q '^No problems found\.$' "$work/diagnose.out" || fail "diagnose after repair"
[ "$(stat -c %a "$work/report.txt")" = 600 ] || fail "the report is not mode 600"
secrets=$data_root/config/secrets
for secret in "$(cat "$secrets/postgres_password")" \
    "$(sed -n 's/^requirepass //p' "$secrets/valkey.conf")" \
    "$(cat "$secrets/downloader_db_password")" \
    "$(sed -n 's|^redis://downloader:\(.*\)@valkey:6379/0$|\1|p' "$secrets/downloader_redis_url")" \
    "$(cat "$secrets/worker_db_password")" \
    "$(sed -n 's|^redis://worker:\(.*\)@valkey:6379/0$|\1|p' "$secrets/worker_redis_url")" \
    "$(cat "$secrets/subscriptions_db_password")" \
    "$(sed -n 's|^redis://subscriptions:\(.*\)@valkey:6379/0$|\1|p' "$secrets/subscriptions_redis_url")" \
    "$(cat "$secrets/transcoder_db_password")" \
    "$(sed -n 's|^redis://transcoder:\(.*\)@valkey:6379/0$|\1|p' "$secrets/transcoder_redis_url")" \
    "$(cat "$secrets/metadata_db_password")" \
    "$(sed -n 's|^redis://metadata:\(.*\)@valkey:6379/0$|\1|p' "$secrets/metadata_redis_url")"; do
    [ -n "$secret" ] || fail "a secret is empty"
    if grep -qF "$secret" "$work/report.txt"; then fail "the report holds a password"; fi
done
token_file=$data_root/config/core/setup-token
if [ -f "$token_file" ]; then
    token=$(cat "$token_file")
    [ -n "$token" ] || fail "$token_file is empty"
    if grep -qF "$token" "$work/report.txt"; then fail "the report holds the setup token"; fi
    echo "the report holds no password and not the setup token"
else
    echo "the report holds no password (no setup token: Core has no first-run setup yet)"
fi

log "6. uninstall keeping the data, install again on it"
maintain uninstall --yes | tee "$work/uninstall.out"
[ ! -e "$state" ] || fail "the state file is still there"
[ -z "$(docker ps --all --quiet --filter label=com.docker.compose.project=framehall)" ] ||
    fail "containers are left"
[ -d "$data_root/database" ] || fail "uninstall removed the data"
if installer --yes --data-root "$data_root" --image "$image" --site-address 127.0.0.1 \
    >"$work/again.out" 2>&1; then
    fail "an installation over kept data went ahead without --reuse-data"
fi
grep -q -- '--reuse-data' "$work/again.out" || fail "the refusal does not name --reuse-data"
installer --yes --reuse-data --data-root "$data_root" --image "$image" --site-address 127.0.0.1 \
    >"$work/reuse.out"
grep -q "Continuing with the data in $data_root" "$work/reuse.out" || fail "no reuse note"
[ "$(sql 'SELECT x FROM e2e_kept')" = 7 ] || fail "the kept data is gone"
check_ready "$https" --cacert "$ca"

log "7. uninstall deleting the data, then the data back from its backup"
echo film >"$data_root/media/movies/e2e.mkv"
maintain uninstall --remove-data --yes | tee "$work/remove.out"
[ "$(cat "$data_root/media/movies/e2e.mkv")" = film ] || fail "media was deleted"
for gone in config database metadata cache transcode sources logs; do
    [ ! -e "$data_root/$gone" ] || fail "$data_root/$gone is still there"
done
last=$(backup_named before-uninstall)
[ -n "$last" ] || fail "no before-uninstall backup"
installer --yes --reuse-data --data-root "$data_root" --image "$image" --site-address 127.0.0.1 \
    >"$work/fresh.out"
[ "$(table_exists e2e_kept)" = f ] || fail "a fresh installation has old data"
maintain restore "$(basename "$last")" --yes >"$work/recover.out"
grep -q '^The backup is restored and FRAMEHALL is ready\.$' "$work/recover.out" ||
    fail "restore into the new installation failed"
[ "$(sql 'SELECT x FROM e2e_kept')" = 7 ] || fail "the data did not come back"
check_ready "$https" --cacert "$ca"

log "PASS: backup and restore, update, automatic and manual rollback, diagnose and repair, uninstall and reinstall"
