#!/bin/sh
# Checks that Core serves the Studio built into the image, the way a browser
# reaches it (Security SII-3):
#
#   - / and an app path such as /settings answer 200 with index.html,
#     text/html, no-cache, nosniff and a Content-Security-Policy that allows
#     scripts from the site only (no unsafe-inline or unsafe-eval) and no
#     framing,
#   - a hashed bundle under /assets/ answers 200 as JavaScript, cached
#     immutable,
#   - a missing file under /assets/ is a 404, not index.html,
#   - an unknown API path keeps the API's JSON 404, never HTML.
#
# Usage: deploy/tests/studio-check.sh BASE_URL [curl options...]
# for example studio-check.sh https://framehall.test:8443 --cacert root.crt
# deploy/tests/core-image-smoke.sh and compose-stack-test.sh run it.
set -eu

base=${1:?usage: studio-check.sh BASE_URL [curl options...]}
shift
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

# fetch PATH [curl options...]: sets $status; headers and body go to $work.
fetch() {
    path=$1
    shift
    status=$(curl --silent --show-error --max-time 10 --noproxy '*' "$@" \
        --dump-header "$work/headers" --output "$work/body" --write-out '%{http_code}' \
        "$base$path") || fail "GET $path failed"
}

# header NAME: the value of the last NAME header of the last response.
header() {
    grep -i "^$1:" "$work/headers" | tail -n 1 | cut -d: -f2- | sed 's/^ *//' | tr -d '\r'
}

check_page() {
    page=$1
    shift
    fetch "$page" "$@"
    [ "$status" = 200 ] || fail "GET $page answered $status, not 200"
    [ "$(header Content-Type)" = "text/html; charset=utf-8" ] \
        || fail "GET $page is $(header Content-Type), not text/html; charset=utf-8"
    [ "$(header Cache-Control)" = no-cache ] \
        || fail "GET $page has Cache-Control '$(header Cache-Control)', not no-cache"
    [ "$(header X-Content-Type-Options)" = nosniff ] || fail "GET $page lacks nosniff"
    grep -q '<div id="root"></div>' "$work/body" || fail "GET $page is not Studio's index.html"
    csp=$(header Content-Security-Policy)
    case "; $csp;" in
        *"; frame-ancestors 'none';"*) ;;
        *) fail "GET $page: the CSP does not forbid framing: $csp" ;;
    esac
    case "; $csp;" in
        *"; script-src 'self';"*) ;;
        *) fail "GET $page: the CSP allows scripts from elsewhere than the site: $csp" ;;
    esac
    case $csp in
        *unsafe-inline* | *unsafe-eval*) fail "GET $page: the CSP allows unsafe sources: $csp" ;;
    esac
}

check_page / "$@"
bundle=$(grep -o '/assets/index-[A-Za-z0-9_-]*\.js' "$work/body" | head -n 1)
[ -n "$bundle" ] || fail "index.html names no /assets/index-*.js bundle"
check_page /settings "$@"

fetch "$bundle" "$@"
[ "$status" = 200 ] || fail "GET $bundle answered $status, not 200"
case $(header Content-Type) in
    text/javascript*) ;;
    *) fail "GET $bundle is $(header Content-Type), not text/javascript" ;;
esac
case $(header Cache-Control) in
    *immutable*) ;;
    *) fail "GET $bundle has Cache-Control '$(header Cache-Control)', not immutable" ;;
esac
[ "$(header X-Content-Type-Options)" = nosniff ] || fail "GET $bundle lacks nosniff"

fetch /assets/index-missing0.js "$@"
[ "$status" = 404 ] || fail "a missing asset answered $status, not 404"

fetch /api/v1/no-such-endpoint "$@"
[ "$status" = 404 ] || fail "an unknown API path answered $status, not 404"
case $(header Content-Type) in
    *json*) ;;
    *) fail "an unknown API path answered $(header Content-Type), not JSON" ;;
esac

printf 'Studio: / and /settings serve index.html (CSP %s), %s is cached immutable, unknown asset and API paths answer 404\n' \
    "frame-ancestors 'none', script-src 'self'" "$bundle"
