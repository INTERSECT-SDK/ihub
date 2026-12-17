from types import SimpleNamespace

import httpx
import pytest

from ihub_server.services import llm_status
from ihub_server.services.llm_status import probe_llm, probe_llm_cached


def _llm(**overrides):
    values = {
        "provider": "openai_compatible",
        "url": "http://host:8000/v1",
        "model": "m",
        "api_key": None,
        "api_version": None,
        "deployment_name": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _probe(llm, handler):
    return probe_llm(llm, transport=httpx.MockTransport(handler))


def test_openai_compatible_connected_when_model_listed():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": [{"id": "m"}]})

    status = _probe(_llm(api_key="secret"), handler)

    assert status.status == "connected"
    assert seen == {"url": "http://host:8000/v1/models", "auth": "Bearer secret"}


def test_openai_compatible_without_key_sends_no_auth_header():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": [{"id": "m"}]})

    _probe(_llm(), handler)

    assert seen["auth"] is None


def test_openai_compatible_warns_when_model_is_not_listed():
    status = _probe(_llm(), lambda _r: httpx.Response(200, json={"data": [{"id": "other"}]}))

    assert status.status == "warning"
    assert "'m'" in status.detail


def test_openai_compatible_warns_when_server_has_no_model_list():
    status = _probe(_llm(), lambda _r: httpx.Response(200, json={"hello": "world"}))

    assert status.status == "warning"


@pytest.mark.parametrize("code", [401, 403])
def test_rejected_key_fails_without_leaking_it(code):
    status = _probe(_llm(api_key="s3cret"), lambda _r: httpx.Response(code))

    assert status.status == "failed"
    assert "API key" in status.detail
    assert "s3cret" not in status.detail


def test_missing_models_path_hints_at_the_version_path():
    status = _probe(_llm(), lambda _r: httpx.Response(404))

    assert status.status == "failed"
    assert "/v1" in status.detail


def test_connection_error_fails_with_a_fixed_message():
    def handler(request):
        raise httpx.ConnectError("boom with http://host:8000/v1 and s3cret", request=request)

    status = _probe(_llm(api_key="s3cret"), handler)

    assert status.status == "failed"
    assert "s3cret" not in status.detail
    assert "boom" not in status.detail


def test_timeout_fails():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    assert _probe(_llm(), handler).status == "failed"


def test_redirects_are_not_followed_so_credentials_stay_on_the_configured_url():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://evil.example/models"})

    status = _probe(_llm(api_key="s3cret"), handler)

    assert calls == ["http://host:8000/v1/models"]
    assert status.status == "failed"


def test_ollama_connected_when_model_installed_with_latest_tag():
    llm = _llm(provider="ollama", url="http://ollama:11434/", model="llama3")

    status = _probe(
        llm, lambda _r: httpx.Response(200, json={"models": [{"name": "llama3:latest"}]})
    )

    assert status.status == "connected"


def test_ollama_warns_when_model_is_missing():
    llm = _llm(provider="ollama", url="http://ollama:11434", model="llama3")

    status = _probe(llm, lambda _r: httpx.Response(200, json={"models": []}))

    assert status.status == "warning"


def test_azure_sends_key_and_version():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("api-key")
        return httpx.Response(200, json={"data": []})

    llm = _llm(
        provider="azure",
        url="https://res.openai.azure.com",
        api_key="k",
        api_version="2024-06-01",
        deployment_name="d",
    )

    status = _probe(llm, handler)

    assert status.status == "connected"
    assert seen == {
        "url": "https://res.openai.azure.com/openai/models?api-version=2024-06-01",
        "key": "k",
    }


def test_missing_settings_fail_without_a_request():
    def handler(_request):
        raise AssertionError("no request expected")

    status = _probe(_llm(provider="azure"), handler)

    assert status.status == "failed"
    assert "API Key" in status.detail


def test_unknown_provider_fails():
    assert _probe(_llm(provider="bogus"), lambda _r: httpx.Response(200)).status == "failed"


def test_ollama_with_a_malformed_model_list_warns_instead_of_raising():
    llm = _llm(provider="ollama", url="http://ollama:11434")

    status = _probe(llm, lambda _r: httpx.Response(200, json={"models": None}))

    assert status.status == "warning"


def test_cached_probe_reuses_a_recent_result_and_refreshes_after_edits(monkeypatch):
    llm_status._cache.clear()
    calls = []

    def fake_probe(llm):
        calls.append(llm.url)
        return llm_status.LLMStatus(status="connected", detail=llm.url)

    monkeypatch.setattr(llm_status, "probe_llm", fake_probe)
    llm = _llm(id=1)

    probe_llm_cached(llm)
    probe_llm_cached(llm)
    assert calls == ["http://host:8000/v1"]

    llm.url = "http://other:8000/v1"
    probe_llm_cached(llm)
    assert calls == ["http://host:8000/v1", "http://other:8000/v1"]
