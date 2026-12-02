"""Exercise the Compose smoke wrapper with a stub Docker executable."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).with_name("compose_smoke.sh")
CI_ENV = {
    "CHECK_MCP_HEALTH": "1",
    "NON_ROOT_CONTAINERS": "ihub-server ihub-mcp",
}
INSPECT_CALLS = [
    "inspect --format {{.Config.User}} ihub-server",
    "inspect --format {{.Config.User}} ihub-mcp",
]

DOCKER_STUB = """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "$DOCKER_CALL_LOG"
case "$1" in
  inspect)
    case "$4" in
      ihub-server) printf '%s\\n' "$SERVER_UID" ;;
      ihub-mcp) printf '%s\\n' '1001:1001' ;;
      *) exit 2 ;;
    esac
    ;;
  run)
    printf '%s\\n' "CHECK_MCP_HEALTH=${CHECK_MCP_HEALTH-}" >> "$DOCKER_CALL_LOG"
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
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(calls[0].startswith("run --rm "), calls)
        self.assertEqual(calls[1], "CHECK_MCP_HEALTH=")

    def test_ci_run_inspects_both_containers_and_forwards_mcp_health_flag(self):
        result, calls = self.run_smoke(ci=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(calls[:2], INSPECT_CALLS)
        self.assertTrue(calls[2].startswith("run --rm "), calls)
        self.assertIn("--env CHECK_MCP_HEALTH", calls[2])
        self.assertEqual(calls[3:], ["CHECK_MCP_HEALTH=1"])

    def test_root_uid_fails_even_when_http_checks_pass(self):
        result, calls = self.run_smoke(ci=True, server_uid="0")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(calls[:2], INSPECT_CALLS)
        self.assertIn(
            "FAIL  ihub-server user must be a non-zero numeric UID", result.stdout
        )
        self.assertIn("all smoke checks passed", result.stdout)
