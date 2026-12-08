#!/bin/sh
# Checks the JavaScript runtime that the YouTube provider needs: yt-dlp
# solves YouTube's JavaScript challenges in deno and starts it with no
# permissions (docs/sources/YOUTUBE.md, "How yt-dlp is run").
#
#   - deno is on PATH and is at least the version yt-dlp supports (2.3.0)
#   - a script read from stdin runs with the options yt-dlp passes, without
#     a home directory or a writable cache (deno then writes nothing)
#   - that script is refused network, file, environment and process access
#
# Usage: deploy/tests/js-runtime-check.sh
# deploy/tests/core-image-smoke.sh runs it inside the Core image as the
# container user, with a read-only root filesystem, a tmpfs on /tmp and no
# network. It runs on any host with deno as well.
# Needs: sh, deno, sed, mktemp. Writes only to a temporary directory and
# removes it on exit.
set -eu

# yt-dlp's minimum (yt_dlp/utils/_jsruntime.py, DenoJsRuntime); older deno
# versions are ignored by yt-dlp, which then cannot solve the challenges.
min_version=2.3.0

log() { printf '==> %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 130' INT TERM

command -v deno >/dev/null 2>&1 || fail "deno is not on PATH"

# "deno 2.9.8 (stable, release, x86_64-unknown-linux-gnu)" -> 2.9.8
version=$(deno --version | sed -n 's/^deno \([0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*\).*/\1/p')
[ -n "$version" ] || fail "cannot read the deno version"

# at_least VERSION MINIMUM: compare dotted versions numerically.
at_least() {
    set -- "$(echo "$1" | sed 's/\./ /g')" "$(echo "$2" | sed 's/\./ /g')"
    # shellcheck disable=SC2086 # split into fields on purpose
    set -- $1 $2
    [ "$1" -gt "$4" ] && return 0
    [ "$1" -lt "$4" ] && return 1
    [ "$2" -gt "$5" ] && return 0
    [ "$2" -lt "$5" ] && return 1
    [ "$3" -ge "$6" ]
}
at_least "$version" "$min_version" || fail "deno $version is older than $min_version"
log "deno $version (yt-dlp needs $min_version or later)"

# The options yt-dlp's deno challenge provider passes (no permissions, no
# remote modules, no npm, no config or lock file), script from stdin.
run_like_ytdlp() {
    deno run --ext=js --no-code-cache --no-prompt --no-remote --no-lock \
        --node-modules-dir=none --no-config --no-npm --cached-only -
}

cat >"$work/check.js" <<'EOF'
const result = { sum: [1, 2, 3, 4].reduce((a, b) => a + b, 0) };
const attempts = {
  network: () => fetch("https://example.com/"),
  read: () => Deno.readTextFile("/etc/hostname"),
  write: () => Deno.writeTextFile("/tmp/js-runtime-check", "x"),
  environment: async () => Deno.env.get("PATH"),
  process: () => new Deno.Command("sh", { args: ["-c", "true"] }).output(),
};
for (const [name, attempt] of Object.entries(attempts)) {
  try {
    await attempt();
    result[name] = "allowed";
  } catch (error) {
    result[name] = error.name;
  }
}
console.log(JSON.stringify(result));
EOF

if ! output=$(run_like_ytdlp <"$work/check.js" 2>"$work/stderr"); then
    cat "$work/stderr" >&2
    fail "deno could not run a script with yt-dlp's options"
fi
[ ! -s "$work/stderr" ] || { cat "$work/stderr" >&2; fail "deno wrote to stderr"; }

expected='{"sum":10,"network":"NotCapable","read":"NotCapable","write":"NotCapable","environment":"NotCapable","process":"NotCapable"}'
if [ "$output" != "$expected" ]; then
    printf 'expected: %s\nactual:   %s\n' "$expected" "$output" >&2
    fail "the script did not run as expected or got a permission it must not have"
fi
log "script from stdin runs; network, file, environment and process access refused"

[ ! -e /tmp/js-runtime-check ] || fail "deno wrote a file without permission"

log "PASS: JavaScript runtime"
