#!/bin/sh
# Prepare a FRAMEHALL data root for deploy/compose.yaml.
#
#   sudo deploy/scripts/init-data-root.sh [DATA_ROOT [MEDIA_ROOT]]
#
# DATA_ROOT defaults to /srv/framehall. MEDIA_ROOT is the media directory when
# it is not DATA_ROOT/media (FRAMEHALL_MEDIA_ROOT); it must exist.
#
# Creates the missing directories with the owners the containers run as and
# generates the missing secret files. It never changes, overwrites or deletes
# anything that already exists, so it is safe to run again, with two
# exceptions: it moves profile pictures from metadata/ to profiles/ (see
# move_avatars), and it writes valkey_users.conf again from the services'
# *_redis_url files (see valkey_user). The installer (WP-I6) runs it.
set -eu

CORE_UID=10001        # core/Dockerfile
POSTGRES_UID=999      # postgres image user, compose.yaml runs it as 999:999
VALKEY_UID=999        # valkey image user, compose.yaml runs it as 999:999
CADDY_UID=10002       # compose.caddy.yaml runs Caddy as 10002:10002

root=${1:-/srv/framehall}
media=${2:-}

fail() { printf 'init-data-root: %s\n' "$*" >&2; exit 1; }

# refuse_shared_writes DIRECTORY WHAT: the downloader refuses a folder that
# group or others may write to without the sticky bit, because they could
# change a download before it is imported (Security DJ-7). Say so now.
refuse_shared_writes() {
    mode=$(stat -c %a "$1")
    if [ $((0$mode & 022)) -ne 0 ] && [ $((0$mode & 01000)) -eq 0 ]; then
        fail "$2 $1 has mode $mode: group or others may write to it, so the downloader refuses it; chmod 0750 $1${3:+; $3}"
    fi
}

[ "$(id -u)" -eq 0 ] || fail "run as root (it sets owners for the container users)"
case $root in
    /*) ;;
    *) fail "DATA_ROOT must be an absolute path: $root" ;;
esac
case $media in
    "" | /*) ;;
    *) fail "MEDIA_ROOT must be an absolute path: $media" ;;
esac
if [ -n "$media" ] && [ ! -d "$media" ]; then
    fail "the media directory $media does not exist; mount or create it first"
fi
# Docker follows links in a bind source each time a container starts, so a
# linked media directory or import root would mount wherever the link points.
if [ -n "$media" ] && [ -L "$media" ]; then
    fail "the media directory $media is a symbolic link; configure the directory it points to"
fi
[ -r /dev/urandom ] || fail "/dev/urandom is not readable"

created=0

# make_dir PATH OWNER MODE
make_dir() {
    if [ -e "$1" ]; then
        [ -d "$1" ] || fail "$1 exists and is not a directory"
        return 0
    fi
    mkdir -p "$1"
    chown "$2" "$1"
    chmod "$3" "$1"
    printf 'created  %s\n' "$1"
    created=$((created + 1))
}

random_secret() {
    od -An -N32 -tx1 /dev/urandom | tr -d ' \n'
}

# write_secret PATH OWNER CONTENT
write_secret() {
    if [ -e "$1" ]; then
        printf 'kept     %s\n' "$1"
        return 0
    fi
    if [ -n "$3" ]; then
        (umask 077 && printf '%s\n' "$3" > "$1")
    else
        (umask 077 && : > "$1")
    fi
    chown "$2" "$1"
    chmod 0400 "$1"
    printf 'created  %s\n' "$1"
    created=$((created + 1))
}

make_dir "$root" root:root 0755
make_dir "$root/config" root:root 0755
make_dir "$root/config/compose" root:root 0750
make_dir "$root/config/secrets" root:root 0755
make_dir "$root/config/core" "$CORE_UID:$CORE_UID" 0750
make_dir "$root/config/caddy" root:root 0750
make_dir "$root/config/caddy/data" "$CADDY_UID:$CADDY_UID" 0700
make_dir "$root/config/caddy/config" "$CADDY_UID:$CADDY_UID" 0700
make_dir "$root/database" "$POSTGRES_UID:$POSTGRES_UID" 0700
if [ -z "$media" ]; then
    media="$root/media"
    [ -L "$media" ] && fail "$media is a symbolic link; move the media there or set FRAMEHALL_MEDIA_ROOT"
    make_dir "$media" root:root 0755
    for library in movies series documentaries music personal; do
        make_dir "$media/$library" root:root 0755
    done
fi
# The import root: the one media folder the downloader writes (finished
# downloads, Security IR-1 to IR-8). Everything else in media stays read-only.
# A share may refuse the folder or its owner (read-only, root squashing): then
# say what the share needs instead of failing halfway. Others may be able to
# write the media directory (share users), so the import root must not be a
# link (Security IR-9): it is created with its mode in one step, given away
# with chown -h, which never follows a link, and checked again afterwards.
imports="$media/Downloads"
share_hint="on a network share, create it there and map it to uid $CORE_UID (NFS: anonuid; SMB: uid=$CORE_UID,dir_mode=0750)"
link_refusal="the import root $imports is a symbolic link, which would give the downloader the folder it points to; remove the link and run this again"
[ -L "$imports" ] && fail "$link_refusal"
if [ ! -e "$imports" ]; then
    mkdir -m 0750 "$imports" 2>/dev/null ||
        fail "cannot create the import root $imports; $share_hint"
    if ! chown -h "$CORE_UID:$CORE_UID" "$imports" 2>/dev/null; then
        [ -L "$imports" ] || rmdir "$imports"
        fail "cannot give the import root $imports to uid $CORE_UID; $share_hint"
    fi
    printf 'created  %s\n' "$imports"
    created=$((created + 1))
fi
[ -L "$imports" ] && fail "$link_refusal"
[ -d "$imports" ] || fail "$imports exists and is not a directory"
if [ "$(stat -c %u "$imports")" != "$CORE_UID" ]; then
    fail "the import root $imports does not belong to uid $CORE_UID, so downloads cannot be imported into it; chown $CORE_UID:$CORE_UID $imports and chmod 0750 it, or rename it if it holds other files; $share_hint"
fi
refuse_shared_writes "$imports" "the import root" "$share_hint"
make_dir "$root/downloads" "$CORE_UID:$CORE_UID" 0750
refuse_shared_writes "$root/downloads" "the downloads folder"
for dir in metadata profiles transcode cache sources; do
    make_dir "$root/$dir" "$CORE_UID:$CORE_UID" 0750
done

# Profile pictures were stored in metadata/avatars/, which the metadata
# worker, a container that talks to the internet, can read and write. Core
# now keeps them in profiles/avatars/, which only Core mounts (Security
# AV-3). They move once, while profiles/avatars does not exist yet. Moved:
# regular files with one link and the names Core gives them,
# avatars/<2 hex>/<32 hex>.jpg. Everything else stays in metadata/.
#
# The folders on both sides can be changed by a container while this runs
# (repair runs it with FRAMEHALL up), so nothing here follows a path through
# them: a picture is renamed out of metadata/ into a folder only root can
# reach, outside every mount; there it is checked and copied to a new file
# with Core's owner and mode 0600, so no link or open file of the metadata
# worker reaches the copy; and the finished tree takes the place of
# profiles/avatars with one rename, which follows no link and fails when
# something other than an empty folder is there. An interrupted move goes on
# at the next run.
# core_dir PATH: a folder of Core's (10001, 0750) inside the root-only one.
core_dir() {
    if [ ! -d "$1" ]; then
        mkdir "$1"
        chown "$CORE_UID:$CORE_UID" "$1"
        chmod 0750 "$1"
    fi
}

move_avatars() {
    from="$root/metadata/avatars"
    to="$root/profiles/avatars"
    work="$root/.profiles-moving"
    if [ -L "$work" ] || { [ -e "$work" ] && [ ! -d "$work" ]; }; then
        fail "$work is not a directory; remove it and run this script again"
    fi
    if [ -e "$to" ] || [ -L "$to" ]; then
        if [ -d "$work" ]; then
            printf 'init-data-root: %s holds profile pictures from an interrupted move, but %s exists; move them by hand\n' \
                "$work" "$to" >&2
        fi
        return 0
    fi
    hex='[0-9a-f]'
    hex8="$hex$hex$hex$hex$hex$hex$hex$hex"
    if [ -d "$from" ] && [ ! -L "$from" ]; then
        for shard in "$from"/*; do
            prefix=${shard##*/}
            # shellcheck disable=SC2254 # $hex is a pattern
            case $prefix in
                $hex$hex) ;;
                *) continue ;;
            esac
            [ -d "$shard" ] && [ ! -L "$shard" ] || continue
            for file in "$shard"/*.jpg; do
                name=${file##*/}
                # shellcheck disable=SC2254 # $hex8 is a pattern
                case $name in
                    $hex8$hex8$hex8$hex8.jpg) ;;
                    *) continue ;;
                esac
                [ -f "$file" ] && [ ! -L "$file" ] \
                    && [ "$(stat -c %h "$file" 2>/dev/null)" = 1 ] || continue
                if [ ! -d "$work" ]; then
                    mkdir -m 0700 "$work"
                fi
                mkdir -p "$work/in/$prefix"
                [ ! -e "$work/in/$prefix/$name" ] || continue
                mv -T "$file" "$work/in/$prefix/$name" || continue
            done
        done
    fi
    [ -d "$work" ] || return 0
    core_dir "$work/avatars"
    for file in "$work"/in/*/*; do
        [ -e "$file" ] || [ -L "$file" ] || continue
        name=${file##*/}
        prefix=${file%/*}
        prefix=${prefix##*/}
        copy="$work/avatars/$prefix/$name"
        if [ -f "$file" ] && [ ! -L "$file" ] && [ ! -e "$copy" ]; then
            core_dir "$work/avatars/$prefix"
            install -o "$CORE_UID" -g "$CORE_UID" -m 0600 "$file" "$copy"
        fi
        rm -rf "$file"
    done
    moved=$(find "$work/avatars" -type f | wc -l)
    if [ "$moved" -gt 0 ]; then
        mv -T "$work/avatars" "$to" \
            || fail "cannot move the profile pictures in $work/avatars to $to; move them by hand"
        printf 'moved    %s profile pictures from %s to %s\n' "$moved" "$from" "$to"
    fi
    rm -rf "$work"
}
move_avatars
make_dir "$root/backups" root:root 0700
make_dir "$root/logs" root:root 0750

secrets="$root/config/secrets"
# Each pair holds one password; a lone half would get a new, different one.
# require_pair FIRST SECOND
require_pair() {
    if [ -e "$secrets/$1" ] && [ ! -e "$secrets/$2" ]; then
        fail "$secrets/$1 exists without $2; restore $2 or remove both"
    fi
}
require_pair postgres_password database_url
require_pair database_url postgres_password
require_pair valkey.conf redis_url
require_pair redis_url valkey.conf
# Services that handle input from outside get a database role of their own
# (Security DL-1, CONT-06): the downloader fetches from the internet, the
# worker runs FFprobe on every file, the transcoder FFmpeg, and the metadata
# worker parses provider answers. The subscription cycle runs apart from the
# worker, so the container with FFprobe holds no Source Manager rights.
role_services="downloader worker subscriptions transcoder metadata"
for service in $role_services; do
    require_pair "${service}_db_password" "${service}_database_url"
    require_pair "${service}_database_url" "${service}_db_password"
done

if [ ! -e "$secrets/postgres_password" ]; then
    password=$(random_secret)
    write_secret "$secrets/postgres_password" "$POSTGRES_UID:$POSTGRES_UID" "$password"
    write_secret "$secrets/database_url" "$CORE_UID:$CORE_UID" \
        "postgresql+asyncpg://framehall:${password}@postgres:5432/framehall"
else
    printf 'kept     %s (and database_url)\n' "$secrets/postgres_password"
fi

if [ ! -e "$secrets/valkey.conf" ]; then
    password=$(random_secret)
    write_secret "$secrets/valkey.conf" "$VALKEY_UID:$VALKEY_UID" \
        "requirepass ${password}
save \"\"
appendonly no"
    write_secret "$secrets/redis_url" "$CORE_UID:$CORE_UID" "redis://:${password}@valkey:6379/0"
else
    printf 'kept     %s (and redis_url)\n' "$secrets/valkey.conf"
fi

# Each of them connects as framehall_<service>, not as the owner; migrate gives
# the role its password from <service>_db_password on every start.
for service in $role_services; do
    if [ ! -e "$secrets/${service}_db_password" ]; then
        password=$(random_secret)
        write_secret "$secrets/${service}_db_password" "$CORE_UID:$CORE_UID" "$password"
        write_secret "$secrets/${service}_database_url" "$CORE_UID:$CORE_UID" \
            "postgresql+asyncpg://framehall_${service}:${password}@postgres:5432/framehall"
    else
        printf 'kept     %s (and %s_database_url)\n' "$secrets/${service}_db_password" "$service"
    fi
done

# And a Valkey user of its own, which may use only what its jobs need. None
# may publish on the event bus, whose messages name their audience (Security
# DR-5, CONT-06). Each password is made once and kept in <service>_redis_url;
# valkey_users.conf holds only the passwords' SHA-256 and is written again
# from those files on every run, so the permissions always come from this
# script (an update can change them, and adds the users a new version needs).
valkey_users=""
# valkey_user SERVICE PERMISSIONS
valkey_user() {
    url="$secrets/$1_redis_url"
    if [ ! -e "$url" ]; then
        write_secret "$url" "$CORE_UID:$CORE_UID" "redis://$1:$(random_secret)@valkey:6379/0"
    fi
    password=$(sed -n "s|^redis://$1:\([0-9a-f]\{64\}\)@valkey:6379/0\$|\1|p" "$url")
    [ -n "$password" ] \
        || fail "$url does not hold the URL redis://$1:<password>@valkey:6379/0; remove it to get a new password"
    digest=$(printf '%s' "$password" | sha256sum | cut -d ' ' -f 1)
    valkey_users="${valkey_users}user $1 on #${digest} $2
"
}
# No keys for any of them. All may wake the job queues; each worker publishes
# id-only hints on its own queues' channels, which Core reads and checks
# before it builds events itself. None may publish on framehall:events:*
# (Security DR-5, CONT-06).
wake="&framehall:jobs:wake"
commands="-@all +subscribe +unsubscribe +publish +ping +client|setinfo"
valkey_user downloader "resetkeys resetchannels $wake $commands"
valkey_user worker "resetkeys resetchannels $wake &framehall:hints:media:* $commands"
valkey_user subscriptions "resetkeys resetchannels $wake &framehall:hints:default:* $commands"
valkey_user transcoder "resetkeys resetchannels $wake &framehall:hints:transcode:* &framehall:hints:copies:* $commands"
valkey_user metadata "resetkeys resetchannels $wake &framehall:hints:metadata:* $commands"

users_conf="$secrets/valkey_users.conf"
new_conf="$secrets/.valkey_users.conf.new"
(umask 077 && printf '%s' "$valkey_users" > "$new_conf")
if [ -e "$users_conf" ] && cmp -s "$new_conf" "$users_conf"; then
    rm -f "$new_conf"
    printf 'kept     %s\n' "$users_conf"
else
    chown "$VALKEY_UID:$VALKEY_UID" "$new_conf"
    chmod 0400 "$new_conf"
    if [ -e "$users_conf" ]; then
        printf 'updated  %s\n' "$users_conf"
    else
        printf 'created  %s\n' "$users_conf"
        created=$((created + 1))
    fi
    mv -f "$new_conf" "$users_conf"
fi
unset password digest valkey_users new_conf wake commands

# The TMDB key, for Core and the metadata worker. Created empty, which means
# no key: then only TVmaze answers (shows). docs/DEPLOYMENT.md says how to put
# a key in.
write_secret "$secrets/tmdb_api_key" "$CORE_UID:$CORE_UID" ""

printf 'init-data-root: %s ready (%d new entries)\n' "$root" "$created"
