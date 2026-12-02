import pytest
from starlette import status

from ihub_server.api.deps import get_healthcheck_service


class StubHealthcheckService:
    def __init__(self, errors: list[str]) -> None:
        self._errors = errors
        self.checked_redis = None

    async def check(self, redis_client) -> list[str]:
        self.checked_redis = redis_client
        return self._errors


@pytest.fixture
def healthcheck_with(app):
    def _install(errors: list[str]) -> StubHealthcheckService:
        stub = StubHealthcheckService(errors)
        app.dependency_overrides[get_healthcheck_service] = lambda: stub
        return stub

    yield _install
    app.dependency_overrides.pop(get_healthcheck_service, None)


def test_healthcheck_ready(client, app, healthcheck_with):
    stub = healthcheck_with([])

    response = client.get("/api/v1/healthcheck")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {"errors": []}
    assert stub.checked_redis is app.state.redis


@pytest.mark.parametrize("error", ["database unavailable", "redis unavailable"])
def test_healthcheck_not_ready(client, healthcheck_with, error):
    healthcheck_with([error])

    response = client.get("/api/v1/healthcheck")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json() == {"errors": [error]}


def test_healthcheck_live_ok_when_dependencies_ready(client, healthcheck_with):
    healthcheck_with([])

    response = client.get("/api/v1/healthcheck/live")

    assert response.status_code == status.HTTP_200_OK


def test_healthcheck_live_ok_when_dependencies_unavailable(client, healthcheck_with):
    healthcheck_with(["database unavailable", "redis unavailable"])

    response = client.get("/api/v1/healthcheck/live")

    assert response.status_code == status.HTTP_200_OK
