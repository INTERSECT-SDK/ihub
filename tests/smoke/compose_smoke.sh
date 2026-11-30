#!/usr/bin/env bash
# Run the smoke checks against a running docker-compose.ghcr.yml stack.
#
# The checks run in a curl container on the stack's network, so they do not
# depend on host port publishing (which some VPNs break) or a host curl.
#
#   tests/smoke/compose_smoke.sh
#
# NETWORK overrides the Compose network (default: ihub_internal_network).
set -euo pipefail

SMOKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NETWORK="${NETWORK:-ihub_internal_network}"
CURL_IMAGE="curlimages/curl:8.11.1"

docker run --rm \
  --network "$NETWORK" \
  --volume "$SMOKE_DIR/checks.sh:/checks.sh:ro" \
  --env BASE_URL \
  --env READY_TIMEOUT_SECONDS \
  --entrypoint sh \
  "$CURL_IMAGE" /checks.sh
