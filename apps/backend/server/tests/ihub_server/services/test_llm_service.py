from types import SimpleNamespace
from uuid import uuid4

import pytest

from ihub_server.models import LLMCreate, LLMUpdate
from ihub_server.services import llm as llm_module
from ihub_server.services.errors import BadRequestError, ForbiddenError, NotFoundError
from ihub_server.services.llm import LLMService

USER = uuid4()
OTHER = uuid4()
PROJECT = uuid4()


class FakeProjects:
    """Stands in for ProjectService: access is granted per project id."""

    def __init__(self, viewable=(), editable=()):
        self.viewable = set(viewable)
        self.editable = set(editable)

    def list_projects(self, _user_id):
        return [SimpleNamespace(id=pid) for pid in self.viewable]

    def get_project(self, project_id, _user_id):
        if project_id not in self.viewable:
            raise ForbiddenError("no access")

    def require_edit_access(self, project_id, _user_id):
        if project_id not in self.editable:
            raise ForbiddenError("no edit access")


def _service(monkeypatch, *, existing=None, projects=None):
    service = LLMService(session=None)
    service._projects = projects or FakeProjects()
    monkeypatch.setattr(llm_module.llm_repository, "get_llm", lambda *_a: existing)
    return service


def _row(**overrides):
    values = {
        "provider": "azure",
        "url": "https://x",
        "model": "m",
        "api_key": "k",
        "api_version": "v",
        "deployment_name": "d",
        "project_id": None,
        "owner_id": USER,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _create(**overrides):
    values = {"url": "http://llm:8080", "provider": "ollama", "model": "model"}
    values.update(overrides)
    return LLMCreate(**values)


def test_get_llm_missing(monkeypatch):
    service = _service(monkeypatch)

    with pytest.raises(NotFoundError):
        service.get_llm(1)


# --- listing ---


def test_list_llms_without_project_skips_project_check(monkeypatch):
    service = _service(monkeypatch)
    monkeypatch.setattr(llm_module.llm_repository, "list_llms", lambda *_a: ["llm"])

    assert service.list_llms(0, 10, USER) == ["llm"]


def test_list_llms_requires_access_to_the_project(monkeypatch):
    service = _service(monkeypatch)
    monkeypatch.setattr(llm_module.llm_repository, "list_llms", lambda *_a: ["llm"])

    with pytest.raises(ForbiddenError):
        service.list_llms(0, 10, USER, PROJECT)

    service._projects = FakeProjects(viewable=[PROJECT])
    assert service.list_llms(0, 10, USER, PROJECT) == ["llm"]


def test_list_llms_without_project_includes_every_viewable_project(monkeypatch):
    service = _service(monkeypatch, projects=FakeProjects(viewable=[PROJECT]))
    captured = {}

    def fake_list(_session, offset, limit, project_id=None, visible=()):
        captured.update(project_id=project_id, visible=list(visible))
        return []

    monkeypatch.setattr(llm_module.llm_repository, "list_llms", fake_list)

    service.list_llms(0, 10, USER)

    assert captured == {"project_id": None, "visible": [PROJECT]}


# --- create ---


def test_create_llm_records_the_creator(monkeypatch):
    service = _service(monkeypatch)
    captured = {}

    def fake_create(_session, llm, owner_id=None):
        captured["llm"], captured["owner_id"] = llm, owner_id
        return "created"

    monkeypatch.setattr(llm_module.llm_repository, "create_llm", fake_create)

    assert service.create_llm(_create(), USER) == "created"
    assert captured["owner_id"] == USER


def test_create_llm_in_project_requires_edit_access(monkeypatch):
    service = _service(monkeypatch, projects=FakeProjects(viewable=[PROJECT]))
    monkeypatch.setattr(llm_module.llm_repository, "create_llm", lambda *_a, **_k: "created")

    with pytest.raises(ForbiddenError):
        service.create_llm(_create(project_id=PROJECT), USER)

    service._projects = FakeProjects(editable=[PROJECT])
    assert service.create_llm(_create(project_id=PROJECT), USER) == "created"


def test_create_llm_clears_fields_the_provider_does_not_use(monkeypatch):
    service = _service(monkeypatch)
    captured = {}
    monkeypatch.setattr(
        llm_module.llm_repository,
        "create_llm",
        lambda _session, llm, **_k: captured.setdefault("llm", llm),
    )

    service.create_llm(_create(api_key="stale", api_version="stale", deployment_name="stale"), USER)

    created = captured["llm"]
    assert created.api_key is None
    assert created.api_version is None
    assert created.deployment_name is None


def test_create_llm_requires_provider_fields_without_echoing_secrets(monkeypatch):
    service = _service(monkeypatch)

    with pytest.raises(BadRequestError) as excinfo:
        service.create_llm(_create(provider="azure", api_key="s3cret"), USER)

    assert "API Version" in str(excinfo.value)
    assert "s3cret" not in str(excinfo.value)


def test_create_llm_rejects_non_http_url(monkeypatch):
    service = _service(monkeypatch)

    with pytest.raises(BadRequestError, match="http"):
        service.create_llm(_create(url="file:///etc/passwd"), USER)


# --- update ---


def test_update_llm_missing(monkeypatch):
    service = _service(monkeypatch)

    with pytest.raises(NotFoundError):
        service.update_llm(1, LLMUpdate(), USER)


def test_update_global_llm_only_by_its_creator(monkeypatch):
    service = _service(monkeypatch, existing=_row(owner_id=OTHER))

    with pytest.raises(ForbiddenError, match="creator"):
        service.update_llm(1, LLMUpdate(model="x"), USER)


def test_update_ownerless_global_llm_is_forbidden(monkeypatch):
    service = _service(monkeypatch, existing=_row(owner_id=None))

    with pytest.raises(ForbiddenError):
        service.update_llm(1, LLMUpdate(model="x"), USER)


def test_update_project_llm_requires_project_edit_access(monkeypatch):
    service = _service(monkeypatch, existing=_row(project_id=PROJECT, owner_id=OTHER))

    with pytest.raises(ForbiddenError, match="edit access"):
        service.update_llm(1, LLMUpdate(model="x"), USER)

    service._projects = FakeProjects(editable=[PROJECT])
    monkeypatch.setattr(llm_module.llm_repository, "update_llm", lambda *_a: "updated")
    assert service.update_llm(1, LLMUpdate(model="x"), USER) == "updated"


def test_update_cannot_move_llm_into_a_project_without_edit_access(monkeypatch):
    service = _service(monkeypatch, existing=_row())

    with pytest.raises(ForbiddenError):
        service.update_llm(1, LLMUpdate(project_id=PROJECT), USER)


def test_only_the_creator_can_make_a_project_llm_global(monkeypatch):
    service = _service(
        monkeypatch,
        existing=_row(project_id=PROJECT, owner_id=OTHER),
        projects=FakeProjects(editable=[PROJECT]),
    )

    with pytest.raises(ForbiddenError, match="creator"):
        service.update_llm(1, LLMUpdate(project_id=None), USER)


def test_creator_can_make_a_project_llm_global(monkeypatch):
    service = _service(
        monkeypatch,
        existing=_row(project_id=PROJECT),
        projects=FakeProjects(editable=[PROJECT]),
    )
    monkeypatch.setattr(llm_module.llm_repository, "update_llm", lambda *_a: "made-global")

    assert service.update_llm(1, LLMUpdate(project_id=None), USER) == "made-global"


def test_update_url_requires_the_api_key_again(monkeypatch):
    service = _service(monkeypatch, existing=_row())

    with pytest.raises(BadRequestError, match="API key again"):
        service.update_llm(1, LLMUpdate(url="http://attacker.example"), USER)


def test_update_url_with_a_new_key_is_allowed(monkeypatch):
    service = _service(monkeypatch, existing=_row())
    monkeypatch.setattr(llm_module.llm_repository, "update_llm", lambda *_a: "updated")

    updates = LLMUpdate(url="https://other.example", api_key="new")

    assert service.update_llm(1, updates, USER) == "updated"


def test_update_url_to_the_same_value_keeps_the_stored_key(monkeypatch):
    service = _service(monkeypatch, existing=_row())
    monkeypatch.setattr(llm_module.llm_repository, "update_llm", lambda *_a: "updated")

    assert service.update_llm(1, LLMUpdate(url="https://x "), USER) == "updated"


def test_update_provider_switch_between_key_providers_requires_the_key_again(monkeypatch):
    service = _service(monkeypatch, existing=_row(provider="azure"))

    with pytest.raises(BadRequestError, match="API key again"):
        service.update_llm(1, LLMUpdate(provider="openai_compatible"), USER)


def test_update_rejects_non_http_url(monkeypatch):
    service = _service(monkeypatch, existing=_row())

    with pytest.raises(BadRequestError, match="http"):
        service.update_llm(1, LLMUpdate(url="ftp://x", api_key="k"), USER)


def test_update_moving_between_projects_needs_edit_on_both(monkeypatch):
    other = uuid4()
    service = _service(
        monkeypatch,
        existing=_row(project_id=PROJECT),
        projects=FakeProjects(editable=[PROJECT]),
    )

    with pytest.raises(ForbiddenError):
        service.update_llm(1, LLMUpdate(project_id=other), USER)

    service._projects = FakeProjects(editable=[PROJECT, other])
    monkeypatch.setattr(llm_module.llm_repository, "update_llm", lambda *_a: "moved")
    assert service.update_llm(1, LLMUpdate(project_id=other), USER) == "moved"


def test_update_llm_provider_switch_clears_unused_fields(monkeypatch):
    service = _service(monkeypatch, existing=_row())
    captured = {}
    monkeypatch.setattr(
        llm_module.llm_repository,
        "update_llm",
        lambda _session, _llm, updates: captured.setdefault("updates", updates),
    )

    service.update_llm(1, LLMUpdate(provider="openai_compatible", api_key="k"), USER)

    assert captured["updates"].model_dump(exclude_unset=True) == {
        "provider": "openai_compatible",
        "api_key": "k",
        "api_version": None,
        "deployment_name": None,
    }


def test_update_llm_same_provider_keeps_fields(monkeypatch):
    service = _service(monkeypatch, existing=_row())
    captured = {}
    monkeypatch.setattr(
        llm_module.llm_repository,
        "update_llm",
        lambda _session, _llm, updates: captured.setdefault("updates", updates),
    )

    service.update_llm(1, LLMUpdate(provider="azure", model="gpt"), USER)

    assert captured["updates"].model_dump(exclude_unset=True) == {
        "provider": "azure",
        "model": "gpt",
    }


def test_update_llm_rejects_blank_required_field(monkeypatch):
    service = _service(monkeypatch, existing=_row(provider="ollama"))

    with pytest.raises(BadRequestError, match="Model"):
        service.update_llm(1, LLMUpdate(model=" "), USER)


def test_update_llm_provider_switch_requires_new_provider_fields(monkeypatch):
    service = _service(monkeypatch, existing=_row(provider="ollama", api_key=None))

    with pytest.raises(BadRequestError, match="API Key"):
        service.update_llm(1, LLMUpdate(provider="azure"), USER)


# --- delete ---


def test_delete_llm_missing(monkeypatch):
    service = _service(monkeypatch)

    with pytest.raises(NotFoundError):
        service.delete_llm(1, USER)


def test_delete_llm_only_by_creator(monkeypatch):
    service = _service(monkeypatch, existing=_row(owner_id=OTHER))

    with pytest.raises(ForbiddenError):
        service.delete_llm(1, USER)


def test_delete_ownerless_global_llm_is_forbidden(monkeypatch):
    service = _service(monkeypatch, existing=_row(owner_id=None))

    with pytest.raises(ForbiddenError):
        service.delete_llm(1, USER)


def test_delete_llm_success(monkeypatch):
    existing = _row()
    service = _service(monkeypatch, existing=existing)
    called = {}
    monkeypatch.setattr(
        llm_module.llm_repository, "delete_llm", lambda _s, llm: called.setdefault("llm", llm)
    )

    service.delete_llm(1, USER)

    assert called["llm"] is existing


# --- status ---


def test_status_requires_view_access_to_project_llms(monkeypatch):
    service = _service(monkeypatch, existing=_row(project_id=PROJECT))
    monkeypatch.setattr(llm_module, "probe_llm_cached", lambda llm: "probed")

    with pytest.raises(ForbiddenError):
        service.get_llm_status(1, USER)

    service._projects = FakeProjects(viewable=[PROJECT])
    assert service.get_llm_status(1, USER) == "probed"


def test_status_of_global_llm_is_visible_to_everyone(monkeypatch):
    service = _service(monkeypatch, existing=_row(owner_id=OTHER))
    monkeypatch.setattr(llm_module, "probe_llm_cached", lambda llm: "probed")

    assert service.get_llm_status(1, USER) == "probed"
