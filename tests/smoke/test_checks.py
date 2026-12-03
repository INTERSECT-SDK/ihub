"""Run the smoke checker against a local server using real curl transfers."""

import json
import os
import subprocess
import sys
import time
import unittest
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

RUNNER = Path(__file__).with_name("checks.py")
READINESS = "/api/v1/healthcheck"
MCP = "/ihub_mcp/mcp"
MCP_HEALTH = "/ihub_mcp/health"
HUB_HEALTH = "/hub/health"
MARKETPLACE_HEALTH = "/health"
UI_HEALTH_ROUTES = (HUB_HEALTH, MARKETPLACE_HEALTH)
HEALTH_JSON = b'{ "status": "ok" }'
HEALTH_REDIRECT_TARGET = "/health-redirect-target"
DOCS = "/docs/"
DOCS_SCRIPT = "vendor/docsify/9.8.7/docsify.min.js"
DOCS_THEME = "vendor/docsify/9.8.7/themes/vue.css"
DOCS_SCRIPT_TAG = f'<script src="{DOCS_SCRIPT}"></script>'.encode()
DOCS_THEME_TAG = f'<link rel="stylesheet" href="{DOCS_THEME}">'.encode()
# Published images that predate these routes answer 404.
BUILD_ONLY_ROUTES = (MCP_HEALTH, *UI_HEALTH_ROUTES)


class SmokeRunnerTests(unittest.TestCase):
    def setUp(self):
        self.requests = Counter()
        self.responses = {}
        self.bodies = {}
        self.content_types = {}
        self.missing_routes = set(BUILD_ONLY_ROUTES)
        self.hub_destination = "/hub/project"
        self.hold_response = Event()
        self.mcp_response = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "serverInfo": {"name": "fixture", "version": "1"},
            },
        }
        self.mcp_media_type = "application/json"
        self.mcp_body = None
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body=b"", *, headers=(), length=None):
                self.send_response(status)
                self.send_header(
                    "Content-Length", str(len(body) if length is None else length)
                )
                for name, value in headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                fixture.requests[self.path] += 1
                actions = fixture.responses.get(self.path, [])
                default_status = 404 if self.path in fixture.missing_routes else 200
                action = actions.pop(0) if actions else default_status
                if action == "truncated":
                    self.reply(200, b"short", length=20)
                elif action == "hanging":
                    fixture.hold_response.wait(20)
                elif action == "hanging body":
                    self.reply(200, b"short", length=20)
                    fixture.hold_response.wait(20)
                elif action == "health redirect":
                    self.reply(302, headers=(("Location", HEALTH_REDIRECT_TARGET),))
                elif self.path == "/api/v1/auth/":
                    self.reply(
                        303,
                        headers=(
                            ("Location", "/hub"),
                            ("Set-Cookie", "IHUB_SESSION=fixture; Path=/"),
                        ),
                    )
                elif action != 200:
                    self.reply(action)
                elif self.path in ("/hub", fixture.hub_destination, "/api/v1/auth/user"):
                    if self.headers.get("Cookie") != "IHUB_SESSION=fixture":
                        self.reply(401)
                    elif self.path == "/hub":
                        self.reply(307, headers=(("Location", fixture.hub_destination),))
                    else:
                        self.reply(200)
                else:
                    content_type = fixture.content_types.get(self.path)
                    headers = (("Content-Type", content_type),) if content_type else ()
                    self.reply(200, fixture.bodies.get(self.path, b""), headers=headers)

            def do_POST(self):
                fixture.requests[self.path] += 1
                request = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                if self.path != MCP or request.get("method") != "initialize":
                    self.reply(400)
                    return
                actions = fixture.responses.get(self.path)
                if actions:
                    self.reply(actions.pop(0))
                    return
                body = fixture.mcp_body
                if body is None:
                    body = json.dumps(fixture.mcp_response).encode()
                    if fixture.mcp_media_type == "text/event-stream":
                        body = b"data: " + body + b"\n\n"
                self.reply(
                    200, body, headers=(("Content-Type", fixture.mcp_media_type),)
                )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        thread = Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.hold_response.set)

    def run_smoke(self, timeout=3, *, check_mcp_health=False, check_frontend_build=False):
        env = os.environ | {
            "BASE_URL": f"http://127.0.0.1:{self.server.server_port}",
            "READY_TIMEOUT_SECONDS": str(timeout),
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
        }
        env.pop("CHECK_MCP_HEALTH", None)
        env.pop("CHECK_FRONTEND_BUILD", None)
        if check_mcp_health:
            env["CHECK_MCP_HEALTH"] = "1"
        if check_frontend_build:
            env["CHECK_FRONTEND_BUILD"] = "1"
        return subprocess.run(
            [sys.executable, str(RUNNER)],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def serve_current_frontend_build(self):
        self.missing_routes.difference_update(UI_HEALTH_ROUTES)
        for path in UI_HEALTH_ROUTES:
            self.bodies[path] = HEALTH_JSON
            self.content_types[path] = "application/json; charset=utf-8"
        self.bodies[DOCS] = b"<!doctype html>" + DOCS_THEME_TAG + DOCS_SCRIPT_TAG
        self.content_types[DOCS] = "text/html"
        self.bodies[DOCS + DOCS_SCRIPT] = b"window.Docsify = {};"
        self.bodies[DOCS + DOCS_THEME] = b"body { color: black; }"
        self.content_types[DOCS + DOCS_SCRIPT] = "application/javascript"
        self.content_types[DOCS + DOCS_THEME] = "text/css"

    def assert_passed(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("all smoke checks passed", result.stdout)

    def assert_failed(self, result, *messages):
        self.assertEqual(result.returncode, 1, result.stdout)
        for message in messages:
            self.assertIn(message, result.stderr)

    def test_delayed_services_each_get_their_own_window(self):
        self.serve_current_frontend_build()
        self.responses[READINESS] = [503]
        self.responses["/hub"] = [502]
        self.responses["/ijupyterhub/hub/health"] = [504]
        self.responses[MCP_HEALTH] = [502, 200]
        self.responses[HUB_HEALTH] = [502, 200]
        self.responses[MARKETPLACE_HEALTH] = [503, 200]
        self.responses[MCP] = [503]
        self.assert_passed(self.run_smoke(check_mcp_health=True, check_frontend_build=True))
        for path in (
            READINESS,
            "/hub",
            "/ijupyterhub/hub/health",
            MCP_HEALTH,
            HUB_HEALTH,
            MARKETPLACE_HEALTH,
            MCP,
        ):
            self.assertEqual(self.requests[path], 2)
        self.assertEqual(self.requests["/hub/project"], 1)

    def test_authenticated_session_redirect_to_hub_login_fails(self):
        self.hub_destination = "/hub/login?next=%2Fhub%2Fproject"
        result = self.run_smoke()
        self.assert_failed(result, "/hub: HTTP 200", "/hub/login")
        self.assertNotIn("?next=", result.stderr)
        self.assertEqual(
            self.requests,
            Counter(
                {
                    READINESS: 1,
                    f"{READINESS}/live": 1,
                    "/api/v1/auth/": 1,
                    "/api/v1/auth/user": 1,
                    "/hub": 1,
                    self.hub_destination: 1,
                }
            ),
        )

    def test_hub_project_path_allows_trailing_slash_and_query(self):
        self.hub_destination = "/hub/project/?tab=recent"
        self.assert_passed(self.run_smoke())

    def test_hub_project_on_different_origin_fails(self):
        self.hub_destination = f"http://localhost:{self.server.server_port}/hub/project"
        self.assert_failed(self.run_smoke(), "/hub: HTTP 200", "final path /hub/project")

    def test_persistent_readiness_failure_stops_before_login(self):
        self.responses[READINESS] = [503] * 5
        self.assert_failed(
            self.run_smoke(), READINESS, "deadline", "HTTP 503", "curl exit 0"
        )
        self.assertGreaterEqual(self.requests[READINESS], 2)
        self.assertEqual(set(self.requests), {READINESS})

    def test_truncated_200_fails_without_retry(self):
        self.responses["/docs/"] = ["truncated"]
        self.assert_failed(self.run_smoke(), "/docs/", "HTTP 200", "curl exit 18")
        self.assertEqual(self.requests["/docs/"], 1)

    def test_hanging_readiness_is_bounded_by_configured_deadline(self):
        self.responses[READINESS] = ["hanging"]
        started = time.monotonic()
        result = self.run_smoke(timeout=0.3)
        self.assertLess(time.monotonic() - started, 2)
        self.assert_failed(result, READINESS, "deadline", "HTTP 000", "curl exit 28")
        self.assertEqual(self.requests, {READINESS: 1})

    def test_timeout_after_200_headers_fails_without_retry(self):
        self.responses["/docs/"] = ["hanging body"]
        result = self.run_smoke(timeout=0.3)
        self.assert_failed(result, "/docs/", "HTTP 200", "curl exit 28")
        self.assertNotIn("deadline exceeded", result.stderr)
        self.assertEqual(self.requests["/docs/"], 1)

    def test_default_run_initializes_mcp_without_requesting_missing_health_route(self):
        self.assert_passed(self.run_smoke())
        self.assertEqual(self.requests[MCP], 1)
        self.assertEqual(self.requests[MCP_HEALTH], 0)

    def test_opted_in_run_fails_when_mcp_health_route_is_missing(self):
        self.assert_failed(self.run_smoke(check_mcp_health=True), MCP_HEALTH, "HTTP 404")
        self.assertEqual(self.requests[MCP_HEALTH], 1)

    def test_valid_sse_mcp_result(self):
        self.mcp_media_type = "text/event-stream; charset=utf-8"
        body = json.dumps(self.mcp_response, indent=2)
        data_lines = "\r\n".join(f"data: {line}" for line in body.splitlines())
        self.mcp_body = (
            f": ready\r\n\r\nevent: message\r\n{data_lines}\r\n\r\n".encode()
        )
        self.assert_passed(self.run_smoke())

    def test_http_200_with_mcp_error_fails(self):
        self.mcp_response = {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32603, "message": "Internal error"},
        }
        self.responses[MCP_HEALTH] = [200]
        for check_mcp_health in (False, True):
            with self.subTest(check_mcp_health=check_mcp_health):
                self.assert_failed(
                    self.run_smoke(check_mcp_health=check_mcp_health),
                    MCP,
                    "HTTP 200",
                    "JSON-RPC error",
                )
        self.assertEqual(self.requests[MCP], 2)

    def test_malformed_mcp_result_fails(self):
        cases = (
            (b"not json", "Expecting value"),
            (b'{"jsonrpc":"2.0","id":2,"result":{}}', "response ID"),
            (b'{"jsonrpc":"2.0","id":1,"result":[]}', "result object"),
        )
        for body, message in cases:
            with self.subTest(body=body):
                self.mcp_body = body
                self.assert_failed(self.run_smoke(), MCP, "HTTP 200", message)

    def test_invalid_initialize_fields_fail_for_json_and_sse(self):
        valid = self.mcp_response["result"]
        cases = (
            ({}, "protocolVersion"),
            (valid | {"protocolVersion": 1}, "protocolVersion"),
            (valid | {"protocolVersion": "2024-11-05"}, "protocolVersion"),
            (valid | {"capabilities": []}, "capabilities"),
            (valid | {"serverInfo": []}, "serverInfo"),
            (valid | {"serverInfo": {"version": "1"}}, "serverInfo.name"),
            (valid | {"serverInfo": {"name": "fixture", "version": 1}}, "serverInfo.version"),
        )
        for media_type in ("application/json", "text/event-stream"):
            self.mcp_media_type = media_type
            for result, field in cases:
                with self.subTest(media_type=media_type, result=result):
                    self.mcp_response["result"] = result
                    self.assert_failed(self.run_smoke(), MCP, "HTTP 200", f"result.{field}")

    def test_docs_with_local_vendor_assets_passes(self):
        self.serve_current_frontend_build()
        self.bodies[DOCS] = self.bodies[DOCS].replace(b'"', b"'")
        self.content_types[DOCS + DOCS_SCRIPT] = "Text/JavaScript; charset=utf-8"
        self.content_types[DOCS + DOCS_THEME] = "Text/CSS; charset=utf-8"
        self.assert_passed(self.run_smoke(check_frontend_build=True))
        self.assertEqual(self.requests[DOCS + DOCS_THEME], 1)
        self.assertEqual(self.requests[DOCS + DOCS_SCRIPT], 1)

    def test_docs_html_fallback_fails_for_each_asset(self):
        for asset, expected_type in (
            (DOCS_SCRIPT, "text/javascript or application/javascript"),
            (DOCS_THEME, "text/css"),
        ):
            with self.subTest(asset=asset):
                self.serve_current_frontend_build()
                path = DOCS + asset
                self.bodies[path] = self.bodies[DOCS]
                self.content_types[path] = "text/html"
                self.assert_failed(
                    self.run_smoke(check_frontend_build=True),
                    path,
                    f"expected {expected_type}",
                    "got 'text/html'",
                )

    def test_docs_missing_content_type_fails(self):
        self.serve_current_frontend_build()
        del self.content_types[DOCS + DOCS_THEME]
        self.assert_failed(
            self.run_smoke(check_frontend_build=True),
            DOCS + DOCS_THEME,
            "expected text/css",
            "got no Content-Type",
        )

    def test_docs_requires_each_asset_reference(self):
        self.serve_current_frontend_build()
        for body, missing in (
            (DOCS_THEME_TAG, "docsify.min.js"),
            (DOCS_SCRIPT_TAG, "themes/vue.css"),
            (DOCS_THEME_TAG + b"<!--" + DOCS_SCRIPT_TAG + b"-->", "docsify.min.js"),
            (
                DOCS_SCRIPT_TAG + DOCS_THEME_TAG.replace(b"stylesheet", b"preload"),
                "themes/vue.css",
            ),
        ):
            with self.subTest(body=body):
                self.bodies[DOCS] = body
                self.assert_failed(
                    self.run_smoke(check_frontend_build=True), DOCS, "missing", missing
                )

    def test_docs_external_asset_fails(self):
        self.serve_current_frontend_build()
        for reference in (b"https://cdn.example/app.js", b"//cdn.example/app.js"):
            with self.subTest(reference=reference):
                self.bodies[DOCS] += b"<script src='" + reference + b"'></script>"
                self.assert_failed(
                    self.run_smoke(check_frontend_build=True), DOCS, "external asset"
                )

    def test_docs_missing_vendor_asset_fails(self):
        self.serve_current_frontend_build()
        self.responses[DOCS + DOCS_SCRIPT] = [404]
        self.assert_failed(
            self.run_smoke(check_frontend_build=True), DOCS + DOCS_SCRIPT, "HTTP 404"
        )

    def test_docs_css_import_fails(self):
        self.serve_current_frontend_build()
        self.bodies[DOCS + DOCS_THEME] = b'@import url("https://cdn.example/x.css");'
        self.assert_failed(
            self.run_smoke(check_frontend_build=True), DOCS + DOCS_THEME, "@import"
        )

    def test_default_run_skips_frontend_build_checks_for_published_images(self):
        self.bodies["/docs/"] = b'<script src="https://cdn.example/docsify.js"></script>'
        self.assert_passed(self.run_smoke())
        self.assertEqual(self.requests[HUB_HEALTH], 0)
        self.assertEqual(self.requests[MARKETPLACE_HEALTH], 0)

    def test_opted_in_run_requires_frontend_health_routes(self):
        for path in UI_HEALTH_ROUTES:
            with self.subTest(path=path):
                self.serve_current_frontend_build()
                self.missing_routes = {path}
                self.assert_failed(
                    self.run_smoke(check_frontend_build=True), path, "HTTP 404"
                )

    def test_opted_in_run_passes_with_frontend_health_routes(self):
        self.serve_current_frontend_build()
        self.assert_passed(self.run_smoke(check_frontend_build=True))
        self.assertEqual(self.requests[HUB_HEALTH], 1)
        self.assertEqual(self.requests[MARKETPLACE_HEALTH], 1)

    def test_frontend_health_redirects_are_rejected_without_following(self):
        self.bodies[HEALTH_REDIRECT_TARGET] = HEALTH_JSON
        self.content_types[HEALTH_REDIRECT_TARGET] = "application/json"
        for path in UI_HEALTH_ROUTES:
            with self.subTest(path=path):
                self.serve_current_frontend_build()
                self.responses[path] = ["health redirect"]
                self.assert_failed(
                    self.run_smoke(check_frontend_build=True),
                    f'{path}: expected HTTP 200 with application/json and {{"status":"ok"}}',
                    "HTTP 302",
                )
                self.assertEqual(self.requests[HEALTH_REDIRECT_TARGET], 0)

    def test_frontend_health_rejects_invalid_200_responses(self):
        for path in UI_HEALTH_ROUTES:
            for content_type, body in (
                ("text/html", b"<html>fixture-body</html>"),
                ("application/json", b'{"status":"fixture-body"'),
                ("application/json", b'{"status":"fixture-body"}'),
                ("application/json", b'{"status":"ok","extra":"fixture-body"}'),
            ):
                with self.subTest(path=path, content_type=content_type, body=body):
                    self.serve_current_frontend_build()
                    self.bodies[path] = body
                    self.content_types[path] = content_type
                    result = self.run_smoke(check_frontend_build=True)
                    self.assert_failed(
                        result,
                        f'{path}: expected HTTP 200 with application/json and {{"status":"ok"}}',
                    )
                    self.assertNotIn("fixture-body", result.stderr)
