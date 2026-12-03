"""Exercise the Compose smoke wrapper with a stub Docker executable."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).with_name("compose_smoke.sh")
CI_CONTAINERS = ("ihub-server", "ihub-mcp", "ihub-ui", "ihub-marketplace", "ihub-docs")
CI_ENV = {
    "CHECK_MCP_HEALTH": "1",
    "CHECK_FRONTEND_BUILD": "1",
    "NON_ROOT_CONTAINERS": " ".join(CI_CONTAINERS),
}
INSPECT_CALLS = [
    f"inspect --format {{{{.Config.User}}}} {container}" for container in CI_CONTAINERS
]

DOCKER_STUB = """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "$DOCKER_CALL_LOG"
case "$1" in
  inspect)
    case "$4" in
      ihub-server) printf '%s\\n' "$SERVER_UID" ;;
      ihub-mcp|ihub-ui|ihub-marketplace) printf '%s\\n' '1001:1001' ;;
      ihub-docs) printf '%s\\n' '101' ;;
      *) exit 2 ;;
    esac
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
    def run_smoke(self, *, ci=False, server_uid="1000"):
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
            env.update(
                PATH=f"{directory}{os.pathsep}{env['PATH']}",
                DOCKER_CALL_LOG=str(call_log),
                SERVER_UID=server_uid,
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

    def test_default_run_skips_uid_checks(self):
        result, calls = self.run_smoke()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(calls), 3, calls)
        self.assertTrue(calls[0].startswith("run --rm "), calls)
        self.assertEqual(calls[1:], ["CHECK_MCP_HEALTH=", "CHECK_FRONTEND_BUILD="])

    def test_ci_run_inspects_every_container_and_forwards_build_flags(self):
        result, calls = self.run_smoke(ci=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        inspected = len(INSPECT_CALLS)
        self.assertEqual(calls[:inspected], INSPECT_CALLS)
        run_call = calls[inspected]
        self.assertTrue(run_call.startswith("run --rm "), calls)
        self.assertIn("--env CHECK_MCP_HEALTH", run_call)
        self.assertIn("--env CHECK_FRONTEND_BUILD", run_call)
        self.assertEqual(
            calls[inspected + 1 :], ["CHECK_MCP_HEALTH=1", "CHECK_FRONTEND_BUILD=1"]
        )

    def test_root_uid_fails_even_when_http_checks_pass(self):
        result, calls = self.run_smoke(ci=True, server_uid="0")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(calls[: len(INSPECT_CALLS)], INSPECT_CALLS)
        self.assertIn(
            "FAIL  ihub-server user must be a non-zero numeric UID", result.stdout
        )
        self.assertIn("all smoke checks passed", result.stdout)
