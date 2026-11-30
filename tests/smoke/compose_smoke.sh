#!/usr/bin/env bash
# Run the smoke checks against a running docker-compose.ghcr.yml stack.
#
# The checks run in a curl container on the stack's network, so they do not
# depend on host port publishing (which some VPNs break) or a host curl.
#
#   tests/smoke/compose_smoke.sh
#
# NETWORK overrides the Compose network (default: ihub_internal_network).
# NON_ROOT_CONTAINERS lists containers that must not run as root.
set -euo pipefail

SMOKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NETWORK="${NETWORK:-ihub_internal_network}"
CURL_IMAGE="curlimages/curl:8.11.1"
NON_ROOT_CONTAINERS="${NON_ROOT_CONTAINERS:-ihub-server ihub-mcp}"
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
  --volume "$SMOKE_DIR/checks.sh:/checks.sh:ro" \
  --env BASE_URL \
  --env READY_TIMEOUT_SECONDS \
  --entrypoint sh \
  "$CURL_IMAGE" /checks.sh || failures=$((failures + 1))

exit $((failures > 0))
