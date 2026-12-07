"""Exercise the Compose smoke wrapper with a stub Docker executable."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).with_name("compose_smoke.sh")
CI_CONTAINERS = (
    "ihub-server",
    "ihub-mcp",
    "ihub-ui",
    "ihub-marketplace",
    "ihub-docs",
    "ihub-jupyterhub",
)
CI_ENV = {
    "CHECK_MCP_HEALTH": "1",
    "CHECK_FRONTEND_BUILD": "1",
    "CHECK_JUPYTERHUB_DOCKER_API": "1",
    "NON_ROOT_CONTAINERS": " ".join(CI_CONTAINERS),
    "ROOT_OVERRIDE_CONTAINERS": "ihub-jupyterhub",
}


def inspect_calls(root_override=("ihub-jupyterhub",)):
    """Docker calls the wrapper makes to check image and container users."""
    calls = []
    for container in CI_CONTAINERS:
        calls += [
            f"inspect --format {{{{.Image}}}} {container}",
            f"image inspect --format {{{{.Config.User}}}} sha256:{container}",
        ]
        if container not in root_override:
            calls.append(f"inspect --format {{{{.Config.User}}}} {container}")
    return calls


INSPECT_CALLS = inspect_calls()
DOCKER_API_CALL = (
    "exec ihub-jupyterhub python3 -c import docker; docker.from_env(timeout=10).ping()"
)

# Containers resolve to "sha256:<name>" images. Compose runs ihub-jupyterhub
# as root, and SERVER_CONTAINER_USER stands in for a Compose user: override on
# ihub-server; other containers run as their image user.
DOCKER_STUB = """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "$DOCKER_CALL_LOG"
image_user() {
  case "$1" in
    ihub-server) printf '%s\\n' "$SERVER_UID" ;;
    ihub-mcp|ihub-jupyterhub) printf '%s\\n' '1000:100' ;;
    ihub-ui|ihub-marketplace) printf '%s\\n' '1001:1001' ;;
    ihub-docs) printf '%s\\n' '101' ;;
    *) exit 2 ;;
  esac
}
case "$1" in
  inspect)
    case "$3" in
      '{{.Image}}') printf 'sha256:%s\\n' "$4" ;;
      '{{.Config.User}}')
        case "$4" in
          ihub-jupyterhub) printf '%s\\n' '0:0' ;;
          ihub-server) printf '%s\\n' "$SERVER_CONTAINER_USER" ;;
          *) image_user "$4" ;;
        esac
        ;;
      *) exit 2 ;;
    esac
    ;;
  image)
    image_user "${5#sha256:}"
    ;;
  exec)
    [ "$DOCKER_API_REACHABLE" = 1 ]
    ;;
  run)
    printf '%s\\n' "CHECK_MCP_HEALTH=${CHECK_MCP_HEALTH-}" >> "$DOCKER_CALL_LOG"
    printf '%s\\n' "CHECK_FRONTEND_BUILD=${CHECK_FRONTEND_BUILD-}" >> "$DOCKER_CALL_LOG"
    echo 'all smoke checks passed'
    ;;
  *) exit 2 ;;
esac
"""


class ComposeSmokeTests(unittest.TestCase):
    def run_smoke(
        self,
        *,
        ci=False,
        server_uid="1000",
        server_container_user=None,
        docker_api_reachable=True,
        env_overrides=None,
    ):
        with tempfile.TemporaryDirectory() as directory:
            docker = Path(directory) / "docker"
            docker.write_text(DOCKER_STUB, encoding="utf-8")
            docker.chmod(0o755)
            call_log = Path(directory) / "calls"
            env = os.environ.copy()
            for name in CI_ENV:
                env.pop(name, None)
            if ci:
                env.update(CI_ENV)
            env.update(env_overrides or {})
            env.update(
                PATH=f"{directory}{os.pathsep}{env['PATH']}",
                DOCKER_CALL_LOG=str(call_log),
                SERVER_UID=server_uid,
                SERVER_CONTAINER_USER=(
                    server_uid
                    if server_container_user is None
                    else server_container_user
                ),
                DOCKER_API_REACHABLE="1" if docker_api_reachable else "0",
            )
            result = subprocess.run(
                [str(WRAPPER)],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return result, call_log.read_text(encoding="utf-8").splitlines()

    def test_default_run_skips_opt_in_checks(self):
        result, calls = self.run_smoke()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(calls), 3, calls)
        self.assertTrue(calls[0].startswith("run --rm "), calls)
        self.assertEqual(calls[1:], ["CHECK_MCP_HEALTH=", "CHECK_FRONTEND_BUILD="])

    def test_ci_run_inspects_every_image_and_forwards_build_flags(self):
        result, calls = self.run_smoke(ci=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        inspected = len(INSPECT_CALLS)
        self.assertEqual(calls[:inspected], INSPECT_CALLS)
        self.assertEqual(calls[inspected], DOCKER_API_CALL)
        run_call = calls[inspected + 1]
        self.assertTrue(run_call.startswith("run --rm "), calls)
        self.assertIn("--env CHECK_MCP_HEALTH", run_call)
        self.assertIn("--env CHECK_FRONTEND_BUILD", run_call)
        self.assertEqual(
            calls[inspected + 2 :], ["CHECK_MCP_HEALTH=1", "CHECK_FRONTEND_BUILD=1"]
        )
        self.assertIn(
            "ok    ihub-jupyterhub image runs as user 1000:100", result.stdout
        )
        self.assertIn(
            "skip  ihub-jupyterhub container runs as root by design", result.stdout
        )
        self.assertIn("ok    ihub-server container runs as user 1000", result.stdout)

    def test_root_uid_fails_even_when_http_checks_pass(self):
        result, calls = self.run_smoke(ci=True, server_uid="0")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(calls[: len(INSPECT_CALLS)], INSPECT_CALLS)
        self.assertIn(
            "FAIL  ihub-server image user must be a non-zero numeric UID",
            result.stdout,
        )
        self.assertIn("all smoke checks passed", result.stdout)

    def test_unreachable_docker_api_fails_even_when_http_checks_pass(self):
        result, _calls = self.run_smoke(ci=True, docker_api_reachable=False)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            "FAIL  ihub-jupyterhub cannot reach the Docker API", result.stdout
        )
        self.assertIn("all smoke checks passed", result.stdout)

    def test_root_container_override_fails_even_when_image_is_non_root(self):
        result, calls = self.run_smoke(ci=True, server_container_user="0:0")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(calls[: len(INSPECT_CALLS)], INSPECT_CALLS)
        self.assertIn("ok    ihub-server image runs as user 1000", result.stdout)
        self.assertIn(
            "FAIL  ihub-server container must run as a non-zero numeric UID, "
            "got '0:0'",
            result.stdout,
        )

    def test_root_jupyterhub_container_fails_without_override(self):
        result, calls = self.run_smoke(
            ci=True, env_overrides={"ROOT_OVERRIDE_CONTAINERS": ""}
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        expected = inspect_calls(root_override=())
        self.assertEqual(calls[: len(expected)], expected)
        self.assertIn(
            "FAIL  ihub-jupyterhub container must run as a non-zero numeric UID, "
            "got '0:0'",
            result.stdout,
        )
