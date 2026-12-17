"""Reachability probes for configured LLM servers.

A probe makes one lightweight, read-only request to the server's model-listing
endpoint, so it costs no tokens. It checks that the URL is reachable, that the
credentials are accepted and, where the server lists models, that the
configured model exists. Error details are fixed strings; they never include
the API key or raw exception text.
"""

from __future__ import annotations

import hashlib
import threading
import time
from typing import TYPE_CHECKING, Any, Literal

import httpx
from pydantic import BaseModel

from ihub_server.models.llm_providers import (
    PROVIDER_FIELD_NAMES,
    LLMProvider,
    get_provider,
    sanitize_setting,
)

if TYPE_CHECKING:
    from ihub_server.models import LLM

PROBE_TIMEOUT_SECONDS = 5.0
CACHE_SECONDS = 30.0
_MAX_CACHE_ENTRIES = 512

_cache: dict[tuple[int | None, str], tuple[float, LLMStatus]] = {}
_cache_lock = threading.Lock()


class LLMStatus(BaseModel):
    """Outcome of probing an LLM server.

    ``connected`` is healthy, ``warning`` means the server answered but the
    configuration looks wrong, and ``failed`` means it cannot be used.
    """

    status: Literal["connected", "warning", "failed"]
    detail: str


def _failed(detail: str) -> LLMStatus:
    return LLMStatus(status="failed", detail=detail)


def _http_error(response: httpx.Response, models_path: str) -> LLMStatus:
    code = response.status_code
    if code in (401, 403):
        return _failed("The server rejected the API key.")
    if code == 404:
        return _failed(
            f"{models_path} was not found. Check that the URL is the full base URL, "
            "including any version path such as /v1."
        )
    return _failed(f"The server answered with HTTP {code}.")


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _probe_ollama(client: httpx.Client, settings: dict[str, str]) -> LLMStatus:
    response = client.get(f"{settings['url'].rstrip('/')}/api/tags")
    if not response.is_success:
        return _http_error(response, "/api/tags")

    body = _json(response)
    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        return LLMStatus(
            status="warning",
            detail="Server reachable, but it did not return a model list to verify against.",
        )
    names = {str(m.get("name", "")) for m in models if isinstance(m, dict)}
    wanted = settings["model"]
    if wanted in names or f"{wanted}:latest" in names:
        return LLMStatus(status="connected", detail="Server reachable and model installed.")
    return LLMStatus(
        status="warning", detail=f"Server reachable, but model '{wanted}' is not installed."
    )


def _probe_openai_compatible(client: httpx.Client, settings: dict[str, str]) -> LLMStatus:
    headers = {"Authorization": f"Bearer {settings['api_key']}"} if settings["api_key"] else {}
    response = client.get(f"{settings['url'].rstrip('/')}/models", headers=headers)
    if not response.is_success:
        return _http_error(response, "/models")

    body = _json(response)
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        return LLMStatus(
            status="warning",
            detail="Server reachable, but it did not return a model list to verify against.",
        )
    ids = {str(m.get("id", "")) for m in data if isinstance(m, dict)}
    if settings["model"] in ids:
        return LLMStatus(status="connected", detail="Server reachable and model listed.")
    return LLMStatus(
        status="warning",
        detail=f"Server reachable, but model '{settings['model']}' is not in its model list.",
    )


def _probe_azure(client: httpx.Client, settings: dict[str, str]) -> LLMStatus:
    response = client.get(
        f"{settings['url'].rstrip('/')}/openai/models",
        params={"api-version": settings["api_version"]},
        headers={"api-key": settings["api_key"]},
    )
    if not response.is_success:
        return _http_error(response, "/openai/models")
    return LLMStatus(
        status="connected",
        detail="Endpoint reachable and API key accepted. The deployment name is not verified.",
    )


_PROBES = {
    LLMProvider.OLLAMA: _probe_ollama,
    LLMProvider.AZURE: _probe_azure,
    LLMProvider.OPENAI_COMPATIBLE: _probe_openai_compatible,
}


def probe_llm(llm: LLM, transport: httpx.BaseTransport | None = None) -> LLMStatus:
    """Probe the server described by a stored LLM row.

    Never raises for an unreachable or misconfigured server; the outcome is
    reported in the returned status. Redirects are not followed so credentials
    are only ever sent to the configured URL.
    """
    try:
        spec = get_provider(llm.provider)
    except ValueError:
        return _failed(f"Unknown provider '{llm.provider}'.")

    settings = {name: sanitize_setting(getattr(llm, name)) for name in PROVIDER_FIELD_NAMES}
    missing = spec.missing_required(settings)
    if missing:
        return _failed("Missing settings: " + ", ".join(field.label for field in missing) + ".")

    try:
        with httpx.Client(
            timeout=PROBE_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            return _PROBES[spec.id](client, settings)
    except httpx.TimeoutException:
        return _failed(f"The server did not answer within {int(PROBE_TIMEOUT_SECONDS)} seconds.")
    except httpx.InvalidURL:
        return _failed("The URL is not valid.")
    except httpx.UnsupportedProtocol:
        return _failed("The URL must start with http:// or https://.")
    except httpx.HTTPError:
        return _failed("Could not connect to the server.")


def probe_llm_cached(llm: LLM) -> LLMStatus:
    """Probe ``llm``, reusing a result younger than ``CACHE_SECONDS``.

    Several browsers polling the same server then cause one outbound request.
    The key includes a hash of the settings, so editing a server re-probes.
    """
    fingerprint = hashlib.sha256(
        "\x00".join(
            [llm.provider, *(sanitize_setting(getattr(llm, n)) for n in PROVIDER_FIELD_NAMES)]
        ).encode()
    ).hexdigest()
    key = (llm.id, fingerprint)
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]

    status = probe_llm(llm)

    with _cache_lock:
        if len(_cache) >= _MAX_CACHE_ENTRIES:
            _cache.clear()
        _cache[key] = (time.monotonic(), status)
    return status
