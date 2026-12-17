from types import SimpleNamespace
from uuid import uuid4

import pytest

from ihub_server.services import agents as agents_module
from ihub_server.services.agents import AgentService
from ihub_server.services.errors import NotFoundError


def test_get_agent_missing(monkeypatch):
    service = AgentService(session=None)
    monkeypatch.setattr(agents_module.agent_repository, "get_agent", lambda *_args: None)

    with pytest.raises(NotFoundError):
        service.get_agent(uuid4())


def test_get_agent_success(monkeypatch):
    service = AgentService(session=None)
    expected = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(agents_module.agent_repository, "get_agent", lambda *_args: expected)

    assert service.get_agent(expected.id) == expected
