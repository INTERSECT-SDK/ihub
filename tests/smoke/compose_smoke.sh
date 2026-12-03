#!/usr/bin/env bash
# Run the smoke checks against a running docker-compose.ghcr.yml stack.
#
# The checks run in a Python container with curl on the stack's network.
# They do not depend on host port publishing or host curl.
#
#   tests/smoke/compose_smoke.sh
#
# NETWORK overrides the Compose network (default: ihub_internal_network).
# Set CHECK_MCP_HEALTH=1 to require the MCP /health endpoint.
# Set CHECK_FRONTEND_BUILD=1 to require the UI health endpoints and a docs
# page that loads only vendored assets (current builds, not older releases).
# Set NON_ROOT_CONTAINERS to a space-separated list of containers that must
# have non-zero numeric UIDs (for example, 'ihub-server ihub-mcp').
set -euo pipefail

SMOKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NETWORK="${NETWORK:-ihub_internal_network}"
PYTHON_IMAGE="python:3.12-bookworm"
NON_ROOT_CONTAINERS="${NON_ROOT_CONTAINERS:-}"
failures=0

# Kubernetes runAsNonRoot accepts only a numeric, non-zero image user.
for container in $NON_ROOT_CONTAINERS; do
  user="$(docker inspect --format '{{.Config.User}}' "$container")"
  if [[ "$user" =~ ^[1-9][0-9]*(:[0-9]+)?$ ]]; then
    echo "ok    $container runs as user $user"
  else
    echo "FAIL  $container user must be a non-zero numeric UID, got '${user:-root}'"
    failures=$((failures + 1))
  fi
done

docker run --rm \
  --network "$NETWORK" \
  --volume "$SMOKE_DIR/checks.py:/checks.py:ro" \
  --env BASE_URL \
  --env READY_TIMEOUT_SECONDS \
  --env CHECK_MCP_HEALTH \
  --env CHECK_FRONTEND_BUILD \
  "$PYTHON_IMAGE" python /checks.py || failures=$((failures + 1))

exit $((failures > 0))
