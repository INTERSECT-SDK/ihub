#!/usr/bin/env bash
# Check that the JupyterHub image starts as its default non-root user.
#
# Compose runs ihub-jupyterhub as root for DockerSpawner, so the Compose smoke
# test never exercises the image user. This starts the image the way a
# Kubernetes pod with runAsNonRoot and readOnlyRootFilesystem would: the image
# user, a read-only root filesystem, and a writable /tmp. No Docker socket is
# mounted; the hub only needs it to spawn notebook servers.
#
# /data is a named volume mounted with volume-nocopy, so it does not inherit
# the image's ownership, just like a Kubernetes volume. The hub must start when
# /data is prepared the way fsGroup: 100 would (group 100, group-writable,
# setgid), and must fail when /data is left root-owned.
#
#   tests/smoke/jupyterhub_nonroot.sh [image]
#
# The image defaults to ghcr.io/intersect-sdk/ihub-jupyterhub:${IHUB_VERSION:-local}.
# READY_TIMEOUT_SECONDS bounds each wait for the hub (default: 60).
set -euo pipefail

IMAGE="${1:-ghcr.io/intersect-sdk/ihub-jupyterhub:${IHUB_VERSION:-local}}"
READY_TIMEOUT_SECONDS="${READY_TIMEOUT_SECONDS:-60}"
CONTAINER="ihub-jupyterhub-nonroot-$$"
VOLUME="ihub-jupyterhub-nonroot-data-$$"
ROOT_OWNED_CONTAINER="ihub-jupyterhub-nonroot-rootdata-$$"
ROOT_OWNED_VOLUME="ihub-jupyterhub-nonroot-rootdata-$$"
HEALTH_URL="http://127.0.0.1:8000/ijupyterhub/hub/health"

cleanup() {
  docker rm --force "$CONTAINER" "$ROOT_OWNED_CONTAINER" >/dev/null 2>&1 || true
  docker volume rm --force "$VOLUME" "$ROOT_OWNED_VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
  echo "FAIL  $1"
  docker logs "${2:-$CONTAINER}" 2>&1 || true
  exit 1
}

data_mount() {
  echo "type=volume,src=$1,dst=/data,volume-nocopy"
}

# start_hub <container> <volume>
# No --user: the point is to run as the user the image declares.
start_hub() {
  docker run --detach \
    --name "$1" \
    --read-only \
    --tmpfs /tmp \
    --mount "$(data_mount "$2")" \
    --env DOCKER_NOTEBOOK_IMAGE=quay.io/jupyterhub/singleuser:5.4.2 \
    --env DOCKER_NETWORK_NAME=none \
    --env JH_ADMIN_TOKEN=nonroot-smoke-token \
    --env JUPYTERHUB_HUB_CONNECT_URL=http://127.0.0.1:8081 \
    --env AUTH_MODE=dev_bypass \
    --env ENVIRONMENT=development \
    "$IMAGE" >/dev/null
}

is_healthy() {
  docker exec "$1" python3 -c \
    "import urllib.request; urllib.request.urlopen('$HEALTH_URL', timeout=5)" \
    >/dev/null 2>&1
}

is_running() {
  [[ "$(docker inspect --format '{{.State.Running}}' "$1")" == true ]]
}

# Prepare /data the way Kubernetes fsGroup: 100 would.
docker volume create "$VOLUME" >/dev/null
docker run --rm --user 0:0 --entrypoint sh \
  --mount "$(data_mount "$VOLUME")" \
  "$IMAGE" -c 'chown 0:100 /data && chmod 2775 /data'

start_hub "$CONTAINER" "$VOLUME"

uid="$(docker exec "$CONTAINER" id -u)" || fail "could not inspect the hub user"
if [[ "$uid" == 0 ]]; then
  fail "hub runs as root; the image must declare a non-root user"
fi
echo "ok    hub runs as uid $uid"

deadline=$((SECONDS + READY_TIMEOUT_SECONDS))
until is_healthy "$CONTAINER"; do
  if ! is_running "$CONTAINER"; then
    fail "hub exited before becoming healthy"
  fi
  if ((SECONDS >= deadline)); then
    fail "hub was not healthy within ${READY_TIMEOUT_SECONDS}s"
  fi
  sleep 2
done
echo "ok    hub is healthy with an fsGroup-style /data and a read-only root filesystem"

# A root-owned /data (no fsGroup or initContainer) must stop the hub. If it
# starts anyway, this test can no longer tell the two volume setups apart.
docker volume create "$ROOT_OWNED_VOLUME" >/dev/null
start_hub "$ROOT_OWNED_CONTAINER" "$ROOT_OWNED_VOLUME"

deadline=$((SECONDS + READY_TIMEOUT_SECONDS))
while is_running "$ROOT_OWNED_CONTAINER"; do
  if is_healthy "$ROOT_OWNED_CONTAINER"; then
    fail "hub became healthy with a root-owned /data" "$ROOT_OWNED_CONTAINER"
  fi
  if ((SECONDS >= deadline)); then
    fail "hub neither exited nor became healthy with a root-owned /data within ${READY_TIMEOUT_SECONDS}s" "$ROOT_OWNED_CONTAINER"
  fi
  sleep 2
done
echo "ok    hub refuses to start when /data is root-owned"
