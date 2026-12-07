#!/usr/bin/env bash
# Check that the JupyterHub image starts as its default non-root user.
#
# Compose runs ihub-jupyterhub as root for DockerSpawner, so the Compose smoke
# test never exercises the image user. This starts the image the way a
# Kubernetes pod with runAsNonRoot and readOnlyRootFilesystem would: the image
# user, a read-only root filesystem, a writable /tmp, and a fresh /data volume.
# No Docker socket is mounted; the hub only needs it to spawn notebook servers.
#
#   tests/smoke/jupyterhub_nonroot.sh [image]
#
# The image defaults to ghcr.io/intersect-sdk/ihub-jupyterhub:${IHUB_VERSION:-local}.
# READY_TIMEOUT_SECONDS bounds the wait for /hub/health (default: 60).
set -euo pipefail

IMAGE="${1:-ghcr.io/intersect-sdk/ihub-jupyterhub:${IHUB_VERSION:-local}}"
READY_TIMEOUT_SECONDS="${READY_TIMEOUT_SECONDS:-60}"
CONTAINER="ihub-jupyterhub-nonroot-$$"
HEALTH_URL="http://127.0.0.1:8000/ijupyterhub/hub/health"

cleanup() {
  docker rm --force --volumes "$CONTAINER" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
  echo "FAIL  $1"
  docker logs "$CONTAINER" 2>&1 || true
  exit 1
}

# No --user: the point is to run as the user the image declares.
docker run --detach \
  --name "$CONTAINER" \
  --read-only \
  --tmpfs /tmp \
  --volume /data \
  --env DOCKER_NOTEBOOK_IMAGE=quay.io/jupyterhub/singleuser:5.4.2 \
  --env DOCKER_NETWORK_NAME=none \
  --env JH_ADMIN_TOKEN=nonroot-smoke-token \
  --env JUPYTERHUB_HUB_CONNECT_URL=http://127.0.0.1:8081 \
  --env AUTH_MODE=dev_bypass \
  --env ENVIRONMENT=development \
  "$IMAGE" >/dev/null

uid="$(docker exec "$CONTAINER" id -u)" || fail "could not inspect the hub user"
if [[ "$uid" == 0 ]]; then
  fail "hub runs as root; the image must declare a non-root user"
fi
echo "ok    hub runs as uid $uid"

deadline=$((SECONDS + READY_TIMEOUT_SECONDS))
until docker exec "$CONTAINER" python3 -c \
  "import urllib.request; urllib.request.urlopen('$HEALTH_URL', timeout=5)" \
  >/dev/null 2>&1; do
  if [[ "$(docker inspect --format '{{.State.Running}}' "$CONTAINER")" != true ]]; then
    fail "hub exited before becoming healthy"
  fi
  if ((SECONDS >= deadline)); then
    fail "hub was not healthy within ${READY_TIMEOUT_SECONDS}s"
  fi
  sleep 2
done
echo "ok    hub is healthy as a non-root user with a read-only root filesystem"
