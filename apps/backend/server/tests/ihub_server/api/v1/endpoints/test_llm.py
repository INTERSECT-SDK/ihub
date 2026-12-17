from types import SimpleNamespace
from uuid import uuid4

from ihub_server.api.deps import get_current_user_id, get_llm_service, get_principal
from ihub_server.services.errors import ForbiddenError, NotFoundError
from ihub_server.services.llm_status import LLMStatus

USER = uuid4()


def _principal():
    return SimpleNamespace(subject_id="subject", email="user@example.com")


class FakeLLMService:
    def get_llm_status(self, llm_id, user_id):
        assert user_id == USER
        if llm_id == 404:
            raise NotFoundError("LLM not found.")
        if llm_id == 403:
            raise ForbiddenError("You do not have access to this project.")
        return LLMStatus(status="connected", detail="ok")

    def delete_llm(self, llm_id, user_id):
        raise ForbiddenError("Only the creator can modify a global LLM server.")


def _override(app):
    app.dependency_overrides[get_principal] = _principal
    app.dependency_overrides[get_current_user_id] = lambda: USER
    app.dependency_overrides[get_llm_service] = lambda: FakeLLMService()


def test_providers_endpoint_describes_every_provider(client, app):
    app.dependency_overrides[get_principal] = _principal
    try:
        response = client.get("/api/v1/llm/providers")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert [p["id"] for p in body] == ["ollama", "azure", "openai_compatible"]
    assert body[2]["label"] == "OpenAI Compatible API"


def test_status_endpoint_returns_probe_result(client, app):
    _override(app)
    try:
        response = client.get("/api/v1/llm/1/status")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {"status": "connected", "detail": "ok"}


def test_status_endpoint_maps_service_errors(client, app):
    _override(app)
    try:
        missing = client.get("/api/v1/llm/404/status")
        forbidden = client.get("/api/v1/llm/403/status")
    finally:
        app.dependency_overrides.clear()

    assert missing.status_code == 404
    assert forbidden.status_code == 403


def test_delete_maps_forbidden_to_403(client, app):
    _override(app)
    try:
        response = client.delete("/api/v1/llm/1")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert "creator" in response.json()["detail"]


def test_create_422_does_not_echo_the_api_key(client, app):
    _override(app)
    try:
        response = client.post(
            "/api/v1/llm/",
            json={"url": "u", "provider": "bogus", "model": "m", "api_key": "s3cret"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "s3cret" not in response.text
