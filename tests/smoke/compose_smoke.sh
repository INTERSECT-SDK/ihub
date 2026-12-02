#!/usr/bin/env bash
# Run the smoke checks against a running docker-compose.ghcr.yml stack.
#
# The checks run in a Python container with curl on the stack's network.
# They do not depend on host port publishing or host curl.
#
#   tests/smoke/compose_smoke.sh
#
# NETWORK overrides the Compose network (default: ihub_internal_network).
set -euo pipefail

SMOKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NETWORK="${NETWORK:-ihub_internal_network}"
PYTHON_IMAGE="python:3.12-bookworm"

docker run --rm \
  --network "$NETWORK" \
  --volume "$SMOKE_DIR/checks.py:/checks.py:ro" \
  --env BASE_URL \
  --env READY_TIMEOUT_SECONDS \
  "$PYTHON_IMAGE" python /checks.py
