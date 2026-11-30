#!/bin/sh
# Smoke checks for a running iHub Compose stack. Runs inside a curl container
# on the stack's network; use compose_smoke.sh to start it.
set -eu

BASE_URL="${BASE_URL:-http://nginx:8080}"
READY_TIMEOUT_SECONDS="${READY_TIMEOUT_SECONDS:-60}"
JAR=/tmp/cookies
failures=0

status_of() {
  # Print only the HTTP status; extra curl options come first.
  curl --silent --output /dev/null --write-out '%{http_code}' --max-time 15 "$@"
}

expect() {
  name="$1"
  expected="$2"
  actual="$3"
  if [ "$actual" = "$expected" ]; then
    echo "ok    $name ($actual)"
  else
    echo "FAIL  $name: expected $expected, got $actual"
    failures=$((failures + 1))
  fi
}

# Readiness can lag the container healthcheck (liveness) by a few seconds.
waited=0
until [ "$(status_of "$BASE_URL/api/v1/healthcheck")" = 200 ] \
  || [ "$waited" -ge "$READY_TIMEOUT_SECONDS" ]; do
  sleep 2
  waited=$((waited + 2))
done

expect "liveness /api/v1/healthcheck/live" 200 \
  "$(status_of "$BASE_URL/api/v1/healthcheck/live")"
expect "readiness /api/v1/healthcheck" 200 \
  "$(status_of "$BASE_URL/api/v1/healthcheck")"

expect "dev login /api/v1/auth/ redirects" 303 \
  "$(status_of --cookie-jar "$JAR" --cookie "$JAR" "$BASE_URL/api/v1/auth/")"
expect "session user /api/v1/auth/user" 200 \
  "$(status_of --cookie "$JAR" "$BASE_URL/api/v1/auth/user")"

expect "hub UI /hub" 200 \
  "$(status_of --location --cookie "$JAR" "$BASE_URL/hub")"
expect "marketplace UI /" 200 "$(status_of --location "$BASE_URL/")"
expect "docs /docs/" 200 "$(status_of "$BASE_URL/docs/")"
expect "JupyterHub /ijupyterhub/hub/health" 200 \
  "$(status_of "$BASE_URL/ijupyterhub/hub/health")"
expect "MCP health /ihub_mcp/health" 200 \
  "$(status_of "$BASE_URL/ihub_mcp/health")"
expect "MCP initialize /ihub_mcp/mcp" 200 "$(status_of \
  --request POST \
  --header 'Content-Type: application/json' \
  --header 'Accept: application/json, text/event-stream' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"compose-smoke","version":"0"}}}' \
  "$BASE_URL/ihub_mcp/mcp")"

if [ "$failures" -gt 0 ]; then
  echo "$failures smoke check(s) failed"
  exit 1
fi
echo "all smoke checks passed"
