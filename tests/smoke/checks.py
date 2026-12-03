"""Check a running iHub Compose stack through Nginx."""

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

MAX_REQUEST_SECONDS = 15
RETRY_INTERVAL_SECONDS = 2
STARTUP_STATUSES = {"502", "503", "504"}
MCP_PATH = "/ihub_mcp/mcp"
MCP_REQUEST = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "compose-smoke", "version": "0"},
    },
}


# Air-gapped clusters cannot reach a CDN, so the docs page must load only
# assets vendored next to it.
DOCS_PATH = "/docs/"
DOCS_EXTERNAL_ASSET = re.compile(r"(?:https?:)?//", re.IGNORECASE)
DOCS_REQUIRED_ASSETS = {
    "script": "docsify.min.js",
    "stylesheet": "themes/vue.css",
}
DOCS_MEDIA_TYPES = {
    "script": ("text/javascript", "application/javascript"),
    "stylesheet": ("text/css",),
}


class DocsAssetParser(HTMLParser):
    """Collect external and vendored src and href references from HTML tags."""

    def __init__(self) -> None:
        super().__init__()
        self.external_count = 0
        self.vendor_assets: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        rel = (attributes.get("rel") or "").lower().split()
        for name in ("src", "href"):
            reference = (attributes.get(name) or "").strip()
            if DOCS_EXTERNAL_ASSET.match(reference):
                self.external_count += 1
                continue
            asset = reference.removeprefix(DOCS_PATH).removeprefix("./")
            if not asset.startswith("vendor/"):
                continue

            kind = ""
            if tag == "script" and name == "src":
                kind = "script"
            elif tag == "link" and name == "href" and "stylesheet" in rel:
                kind = "stylesheet"
            self.vendor_assets.append((asset, kind))


class SmokeCheckFailed(RuntimeError):
    """A smoke check could not get the expected response."""


def origin(url: SplitResult) -> tuple[str, str | None, int | None]:
    port = url.port
    if port is None:
        port = {"http": 80, "https": 443}.get(url.scheme)
    return url.scheme, url.hostname, port


def check(
    base_url: str,
    path: str,
    expected: str = "200",
    *,
    startup_timeout: float | None = None,
    curl_args: tuple[str, ...] = (),
    output: str = os.devnull,
    expected_final_path: str | None = None,
) -> str:
    """Check the completed response and optional final path, returning the content type."""
    deadline = time.monotonic() + (
        MAX_REQUEST_SECONDS if startup_timeout is None else startup_timeout
    )
    retry = ""
    while True:
        remaining = deadline - time.monotonic()
        # curl accepts millisecond precision. A zero value disables its timeout.
        max_time_ms = int(min(MAX_REQUEST_SECONDS, remaining) * 1000)
        if max_time_ms <= 0:
            raise SmokeCheckFailed(f"{path}: deadline exceeded{retry}")

        response = subprocess.run(
            [
                "curl",
                "--silent",
                "--show-error",
                "--output",
                output,
                "--write-out",
                "%{http_code}\n%{content_type}\n%{url_effective}",
                "--max-time",
                f"{max_time_ms / 1000:.3f}",
                *curl_args,
                f"{base_url}{path}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        status, _, metadata = response.stdout.partition("\n")
        content_type, _, effective_url = metadata.partition("\n")
        status = status or "000"
        details = f"HTTP {status}, curl exit {response.returncode}"
        if response.returncode == 0 and status == expected:
            if expected_final_path is not None:
                final_url = urlsplit(effective_url)
                if (
                    final_url.path.removesuffix("/") != expected_final_path
                    or origin(final_url) != origin(urlsplit(base_url))
                ):
                    raise SmokeCheckFailed(
                        f"{path}: HTTP {status}, final path {final_url.path or '/'}"
                        f" (expected {expected_final_path} on the configured origin)"
                    )
            return content_type

        startup_failure = (response.returncode == 0 and status in STARTUP_STATUSES) or (
            response.returncode in (7, 28) and status == "000"
        )
        if startup_timeout is None or not startup_failure:
            error = response.stderr.strip()
            if error:
                details = f"{details}, {error}"
            raise SmokeCheckFailed(f"{path}: expected HTTP {expected}, got {details}")

        retry = f" (last attempt: {details})"
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(RETRY_INTERVAL_SECONDS, remaining))


def sse_payloads(body: str) -> list[str]:
    """Join data lines in each complete SSE event, ignoring keepalives."""
    payloads: list[str] = []
    data: list[str] = []
    lines = body.replace("\r\n", "\n").replace("\r", "\n")
    for line in lines.removesuffix("\n").split("\n"):
        if not line:
            payload = "\n".join(data)
            if payload:
                payloads.append(payload)
            data.clear()
        else:
            field, _, value = line.partition(":")
            if field == "data":
                data.append(value.removeprefix(" "))
    if data:
        raise ValueError("incomplete SSE event")
    return payloads


def reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def check_ui_health(
    base_url: str, path: str, startup_timeout: float, body: Path
) -> None:
    expected = f'{path}: expected HTTP 200 with application/json and {{"status":"ok"}}'
    try:
        content_type = check(
            base_url,
            path,
            startup_timeout=startup_timeout,
            curl_args=("--no-location",),
            output=str(body),
        )
    except SmokeCheckFailed as exc:
        raise SmokeCheckFailed(f"{expected} ({exc})") from exc

    if content_type.partition(";")[0].strip().lower() != "application/json":
        raise SmokeCheckFailed(expected)
    try:
        payload = json.loads(
            body.read_text(encoding="utf-8-sig"), parse_constant=reject_json_constant
        )
    except ValueError as exc:
        raise SmokeCheckFailed(expected) from exc
    if payload != {"status": "ok"}:
        raise SmokeCheckFailed(expected)


def validate_mcp_response(body: Path, content_type: str) -> None:
    try:
        media_type = content_type.partition(";")[0].strip().lower()
        if media_type == "application/json":
            payloads = [body.read_text(encoding="utf-8-sig")]
        elif media_type == "text/event-stream":
            payloads = sse_payloads(body.read_bytes().decode("utf-8-sig"))
        else:
            raise ValueError(f"unexpected content type {content_type!r}")
        if len(payloads) != 1:
            raise ValueError("expected one JSON-RPC initialize response")
        response = json.loads(payloads[0], parse_constant=reject_json_constant)
        if not isinstance(response, dict) or response.get("jsonrpc") != "2.0":
            raise ValueError("expected a JSON-RPC 2.0 response")
        if "error" in response:
            raise ValueError("server returned a JSON-RPC error")
        response_id = response.get("id")
        if type(response_id) is not int or response_id != MCP_REQUEST["id"]:
            raise ValueError("response ID does not match initialize request")
        result = response.get("result")
        if not isinstance(result, dict):
            raise ValueError("missing JSON-RPC result object")
        version = MCP_REQUEST["params"]["protocolVersion"]
        if result.get("protocolVersion") != version:
            raise ValueError(f"result.protocolVersion must match {version}")
        if not isinstance(result.get("capabilities"), dict):
            raise ValueError("result.capabilities must be an object")
        server_info = result.get("serverInfo")
        if not isinstance(server_info, dict):
            raise ValueError("result.serverInfo must be an object")
        for field in ("name", "version"):
            if not isinstance(server_info.get(field), str):
                raise ValueError(f"result.serverInfo.{field} must be a string")
    except ValueError as exc:
        raise SmokeCheckFailed(f"{MCP_PATH}: HTTP 200, {exc}") from exc


def check_docs_assets(base_url: str, directory: Path) -> None:
    """Require the vendored Docsify references and validate their downloads."""
    page_file = directory / "docs-page"
    check(base_url, DOCS_PATH, output=str(page_file))
    parser = DocsAssetParser()
    parser.feed(page_file.read_text(encoding="utf-8", errors="replace"))
    parser.close()
    if parser.external_count:
        raise SmokeCheckFailed(
            f"{DOCS_PATH}: {parser.external_count} external asset reference(s)"
        )

    for kind, filename in DOCS_REQUIRED_ASSETS.items():
        pattern = re.compile(rf"vendor/docsify/[^/]+/{re.escape(filename)}")
        if not any(
            asset_kind == kind and pattern.fullmatch(urlsplit(asset).path)
            for asset, asset_kind in parser.vendor_assets
        ):
            raise SmokeCheckFailed(
                f"{DOCS_PATH}: missing {kind} reference to vendor/docsify/<version>/{filename}"
            )

    for asset, kind in parser.vendor_assets:
        path = f"{DOCS_PATH}{asset}"
        suffix = Path(urlsplit(asset).path).suffix
        asset_file = directory / "docs-asset"
        content_type = check(base_url, path, output=str(asset_file))
        if not kind:
            kind = {".css": "stylesheet", ".js": "script"}.get(suffix, "")
        expected_types = DOCS_MEDIA_TYPES.get(kind)
        media_type = content_type.partition(";")[0].strip().lower()
        if expected_types and media_type not in expected_types:
            received = repr(content_type) if content_type else "no Content-Type"
            raise SmokeCheckFailed(
                f"{path}: expected {' or '.join(expected_types)}, got {received}"
            )
        is_stylesheet = kind == "stylesheet" or suffix == ".css"
        if is_stylesheet and "@import" in asset_file.read_text(
            encoding="utf-8", errors="replace"
        ):
            raise SmokeCheckFailed(f"{path}: CSS uses @import")


def run_checks(
    base_url: str,
    startup_timeout: float,
    directory: Path,
    *,
    check_mcp_health: bool,
    check_frontend_build: bool,
) -> None:
    jar = str(directory / "cookies")
    check(base_url, "/api/v1/healthcheck", startup_timeout=startup_timeout)
    check(base_url, "/api/v1/healthcheck/live")
    check(
        base_url,
        "/api/v1/auth/",
        "303",
        curl_args=("--cookie-jar", jar, "--cookie", jar),
    )
    check(base_url, "/api/v1/auth/user", curl_args=("--cookie", jar))

    check(
        base_url,
        "/hub",
        startup_timeout=startup_timeout,
        curl_args=("--location", "--cookie", jar),
        expected_final_path="/hub/project",
    )
    for path, curl_args in (
        ("/", ("--location",)),
        (DOCS_PATH, ()),
        ("/ijupyterhub/hub/health", ()),
    ):
        check(base_url, path, startup_timeout=startup_timeout, curl_args=curl_args)

    # Published images that predate the UI health routes and vendored docs
    # assets would fail these, so they run only against current builds.
    if check_frontend_build:
        for path in ("/hub/health", "/health"):
            check_ui_health(base_url, path, startup_timeout, directory / "ui-health")
        check_docs_assets(base_url, directory)

    if check_mcp_health:
        check(base_url, "/ihub_mcp/health", startup_timeout=startup_timeout)

    body = directory / "mcp-response"
    content_type = check(
        base_url,
        MCP_PATH,
        startup_timeout=startup_timeout,
        curl_args=(
            "--request",
            "POST",
            "--header",
            "Content-Type: application/json",
            "--header",
            "Accept: application/json, text/event-stream",
            "--data",
            json.dumps(MCP_REQUEST),
        ),
        output=str(body),
    )
    validate_mcp_response(body, content_type)


def main() -> int:
    base_url = os.environ.get("BASE_URL") or "http://nginx:8080"
    try:
        startup_timeout = float(os.environ.get("READY_TIMEOUT_SECONDS") or "60")
        if not math.isfinite(startup_timeout) or startup_timeout <= 0:
            raise ValueError("READY_TIMEOUT_SECONDS must be a positive number")
        with tempfile.TemporaryDirectory() as directory:
            run_checks(
                base_url,
                startup_timeout,
                Path(directory),
                check_mcp_health=os.environ.get("CHECK_MCP_HEALTH") == "1",
                check_frontend_build=os.environ.get("CHECK_FRONTEND_BUILD") == "1",
            )
    except (OSError, SmokeCheckFailed, ValueError) as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1
    print("all smoke checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
