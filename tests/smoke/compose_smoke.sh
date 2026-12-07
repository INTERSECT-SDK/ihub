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
# Set NON_ROOT_CONTAINERS to a space-separated list of containers whose images
# must have non-zero numeric UIDs (for example, 'ihub-server ihub-mcp').
# Each listed container must also run as that kind of user, unless it is in
# ROOT_OVERRIDE_CONTAINERS, a space-separated list of containers that Compose
# runs as root on purpose (for example, 'ihub-jupyterhub').
# Set CHECK_JUPYTERHUB_DOCKER_API=1 to require that ihub-jupyterhub can reach
# the Docker API that DockerSpawner uses to start notebook servers.
set -euo pipefail

SMOKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NETWORK="${NETWORK:-ihub_internal_network}"
PYTHON_IMAGE="python:3.12-bookworm"
NON_ROOT_CONTAINERS="${NON_ROOT_CONTAINERS:-}"
ROOT_OVERRIDE_CONTAINERS="${ROOT_OVERRIDE_CONTAINERS:-}"
CHECK_JUPYTERHUB_DOCKER_API="${CHECK_JUPYTERHUB_DOCKER_API:-}"
failures=0

NON_ROOT_USER='^[1-9][0-9]*(:[0-9]+)?$'

# Kubernetes runAsNonRoot accepts only a numeric, non-zero image user, so check
# the image user. Then check the running container, which reflects any Compose
# user: override; ROOT_OVERRIDE_CONTAINERS lists the intentional root ones.
for container in $NON_ROOT_CONTAINERS; do
  image="$(docker inspect --format '{{.Image}}' "$container")"
  user="$(docker image inspect --format '{{.Config.User}}' "$image")"
  if [[ "$user" =~ $NON_ROOT_USER ]]; then
    echo "ok    $container image runs as user $user"
  else
    echo "FAIL  $container image user must be a non-zero numeric UID, got '${user:-root}'"
    failures=$((failures + 1))
  fi

  if [[ " $ROOT_OVERRIDE_CONTAINERS " == *" $container "* ]]; then
    echo "skip  $container container runs as root by design"
    continue
  fi
  user="$(docker inspect --format '{{.Config.User}}' "$container")"
  if [[ "$user" =~ $NON_ROOT_USER ]]; then
    echo "ok    $container container runs as user $user"
  else
    echo "FAIL  $container container must run as a non-zero numeric UID, got '${user:-root}'"
    failures=$((failures + 1))
  fi
done

# DockerSpawner needs the host Docker socket to start notebook servers. The
# client timeout bounds a stalled daemon without relying on a host timeout(1).
if [[ "$CHECK_JUPYTERHUB_DOCKER_API" == 1 ]]; then
  if docker exec ihub-jupyterhub python3 -c 'import docker; docker.from_env(timeout=10).ping()'; then
    echo "ok    ihub-jupyterhub can reach the Docker API"
  else
    echo "FAIL  ihub-jupyterhub cannot reach the Docker API"
    failures=$((failures + 1))
  fi
fi

docker run --rm \
  --network "$NETWORK" \
  --volume "$SMOKE_DIR/checks.py:/checks.py:ro" \
  --env BASE_URL \
  --env READY_TIMEOUT_SECONDS \
  --env CHECK_MCP_HEALTH \
  --env CHECK_FRONTEND_BUILD \
  "$PYTHON_IMAGE" python /checks.py || failures=$((failures + 1))

exit $((failures > 0))
