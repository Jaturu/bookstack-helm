#!/usr/bin/env bash
# Starts the Compose example with a built or published image, signs in and
# checks what nginx serves. Needs: docker with Compose 2.35 or newer, curl.
#
#   tests/compose-test.sh                                 # tests bookstack:local
#   IMAGE=ghcr.io/jaturu/bookstack:v26.12 tests/compose-test.sh
set -euo pipefail

cd "$(dirname "$0")/.."
export BOOKSTACK_IMAGE=${IMAGE:-bookstack:local} PORT=${PORT:-18080}
export APP_URL=http://localhost:$PORT DB_PASSWORD=compose-test
APP_KEY=$(docker run --rm "$BOOKSTACK_IMAGE" php artisan key:generate --show)
export APP_KEY
tmp=$(mktemp -d)
compose() { docker compose -p bookstack-compose-test --env-file /dev/null -f compose/docker-compose.yaml "$@"; }
cleanup() {
  rc=$?
  [ $rc -eq 0 ] || compose logs --no-color --tail 40 || true
  compose down -v --timeout 5 >/dev/null 2>&1 || true
  rm -rf "$tmp"
  [ $rc -eq 0 ] && echo "COMPOSE TEST PASSED" || echo "COMPOSE TEST FAILED"
  exit $rc
}
trap cleanup EXIT

get() { curl -sS -b "$tmp/jar" -c "$tmp/jar" "$@"; }
code() { get -o /dev/null -w '%{http_code}' "$@"; }
expect() { [ "$2" = "$3" ] && echo "PASS $1" || { echo "FAIL $1: got $2, want $3"; return 1; }; }

compose up -d --quiet-pull
for _ in $(seq 60); do [ "$(code "$APP_URL/status" 2>/dev/null)" = 200 ] && break; sleep 1; done

expect "/status reports database, cache and session ok" \
  "$(get "$APP_URL/status" | tr -d ' ')" '{"database":true,"cache":true,"session":true}'
expect "nginx serves compiled assets" "$(code "$APP_URL/dist/app.js")" 200
expect "other .php paths return 404" "$(code "$APP_URL/status.php")" 404
expect "dotfiles are denied" "$(code "$APP_URL/.htaccess")" 403

token=$(get "$APP_URL/login" | sed -n 's/.*name="_token" value="\([^"]*\)".*/\1/p' | head -n1)
get -o /dev/null --data-urlencode "_token=$token" --data-urlencode email=admin@admin.com \
  --data-urlencode password=password "$APP_URL/login"
expect "the default admin can sign in" "$(code "$APP_URL/settings/features")" 200

logs=$(compose logs --no-color bookstack migrate)
if grep -iE 'deprecated|warning|fatal' <<<"$logs"; then
  echo "FAIL PHP logged the lines above"; exit 1
fi
echo "PASS no PHP warnings in the logs"
