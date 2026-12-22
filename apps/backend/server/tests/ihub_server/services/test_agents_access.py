"""Behavior tests for per-user agent access, run against an in-memory database."""

from uuid import UUID, uuid4

import pytest
from sqlmodel import Session, SQLModel, create_engine

from ihub_server.models import (
    AccessLevel,
    Agent,
    AgentCreate,
    AgentUpdate,
    LLM,
    MCPServer,
    Project,
    ProjectPermission,
    ProjectVisibility,
)
from ihub_server.models.agent import AgentVisibility
from ihub_server.services.agents import AgentService
from ihub_server.services.errors import ForbiddenError, NotFoundError

OWNER = uuid4()
MEMBER = uuid4()
OUTSIDER = uuid4()
_REQUIRED = {"system_prompt": "s", "graph_type": "graph", "memory_type": "memory"}


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(
        engine,
        tables=[
            Project.__table__,
            ProjectPermission.__table__,
            Agent.__table__,
            LLM.__table__,
            MCPServer.__table__,
        ],
    )
    with Session(engine) as db_session:
        yield db_session


def _project(session: Session, visibility=ProjectVisibility.PRIVATE) -> UUID:
    project = Project(name="p", owner_id=OWNER, visibility=visibility)
    session.add(project)
    session.commit()
    session.add(
        ProjectPermission(project_id=project.id, user_id=MEMBER, access_level=AccessLevel.VIEW)
    )
    session.commit()
    return project.id


def _agent(
    session, *, project_id=None, owner_id=OWNER, visibility=AgentVisibility.SHARED, name="a"
):
    agent = Agent(
        system_prompt="s",
        graph_type="graph",
        memory_type="memory",
        name=name,
        owner_id=owner_id,
        project_id=project_id,
        visibility=visibility,
    )
    session.add(agent)
    session.commit()
    return agent


def _names(agents) -> set[str]:
    return {agent.name for agent in agents}


def test_list_scoped_to_requested_project(session):
    mine, other = _project(session), _project(session)
    _agent(session, project_id=mine, name="in-project")
    _agent(session, project_id=other, name="other-project")
    _agent(session, name="global", owner_id=uuid4())

    result = AgentService(session).list_agents_for_user(MEMBER, 0, 100, mine)

    assert _names(result) == {"in-project"}


def test_list_without_project_only_returns_accessible_projects(session):
    mine, hidden = _project(session), _project(session)
    session.exec(ProjectPermission.__table__.delete().where(ProjectPermission.project_id == hidden))
    _agent(session, project_id=mine, name="visible")
    _agent(session, project_id=hidden, name="hidden")
    _agent(session, name="global", owner_id=uuid4())

    result = AgentService(session).list_agents_for_user(OUTSIDER, 0, 100)
    assert _names(result) == set()

    result = AgentService(session).list_agents_for_user(OWNER, 0, 100)
    assert "global" not in _names(result)
    assert {"visible", "hidden"} <= _names(result)


def test_list_rejects_inaccessible_project(session):
    project = _project(session)

    with pytest.raises(ForbiddenError):
        AgentService(session).list_agents_for_user(OUTSIDER, 0, 100, project)


def test_public_project_is_listable_by_anyone(session):
    project = _project(session, ProjectVisibility.PUBLIC)
    _agent(session, project_id=project, name="public-agent")

    result = AgentService(session).list_agents_for_user(OUTSIDER, 0, 100, project)

    assert _names(result) == {"public-agent"}


def test_private_agent_hidden_from_other_project_members(session):
    project = _project(session)
    _agent(
        session,
        project_id=project,
        owner_id=OWNER,
        visibility=AgentVisibility.PRIVATE,
        name="secret",
    )
    service = AgentService(session)

    assert _names(service.list_agents_for_user(MEMBER, 0, 100, project)) == set()
    assert _names(service.list_agents_for_user(OWNER, 0, 100, project)) == {"secret"}


def test_get_hides_agents_the_user_cannot_see(session):
    project = _project(session)
    agent = _agent(session, project_id=project)
    service = AgentService(session)

    assert service.get_agent_for_user(agent.id, MEMBER).id == agent.id
    with pytest.raises(NotFoundError):
        service.get_agent_for_user(agent.id, OUTSIDER)


def test_viewer_cannot_update_or_delete(session):
    project = _project(session)
    agent = _agent(session, project_id=project)
    service = AgentService(session)

    with pytest.raises(ForbiddenError):
        service.update_agent_for_user(agent.id, AgentUpdate(name="x"), MEMBER)
    with pytest.raises(ForbiddenError):
        service.delete_agent_for_user(agent.id, MEMBER)


def test_create_sets_owner_from_caller_and_requires_project_edit(session):
    project = _project(session)
    service = AgentService(session)

    created = service.create_agent_for_user(
        AgentCreate(**_REQUIRED, name="new", owner_id=uuid4(), project_id=project), OWNER
    )
    assert created.owner_id == OWNER

    with pytest.raises(ForbiddenError):
        service.create_agent_for_user(
            AgentCreate(**_REQUIRED, name="nope", project_id=project), MEMBER
        )


def test_update_cannot_reassign_owner(session):
    agent = _agent(session)
    service = AgentService(session)

    updated = service.update_agent_for_user(
        agent.id, AgentUpdate(name="renamed", owner_id=OUTSIDER), OWNER
    )

    assert updated.name == "renamed"
    assert updated.owner_id == OWNER


def test_owner_loses_access_when_project_access_is_revoked(session):
    project = _project(session)
    agent = _agent(session, project_id=project, owner_id=OUTSIDER, name="orphaned")
    service = AgentService(session)

    assert service.list_agents_for_user(OUTSIDER, 0, 100) == []
    with pytest.raises(NotFoundError):
        service.get_agent_for_user(agent.id, OUTSIDER)


def test_owner_sees_own_projectless_agent_but_others_do_not(session):
    agent = _agent(session, name="mine")
    service = AgentService(session)

    assert _names(service.list_agents_for_user(OWNER, 0, 100)) == {"mine"}
    assert service.list_agents_for_user(MEMBER, 0, 100) == []
    with pytest.raises(NotFoundError):
        service.get_agent_for_user(agent.id, MEMBER)


def test_update_cannot_move_agent_into_inaccessible_project(session):
    mine = _project(session)
    other_project = Project(name="other", owner_id=OUTSIDER)
    session.add(other_project)
    session.commit()
    agent = _agent(session, project_id=mine)

    with pytest.raises(ForbiddenError):
        AgentService(session).update_agent_for_user(
            agent.id, AgentUpdate(project_id=other_project.id), OWNER
        )


def test_only_owner_can_detach_agent_from_project(session):
    project = _project(session)
    session.add(
        ProjectPermission(project_id=project, user_id=OUTSIDER, access_level=AccessLevel.EDIT)
    )
    session.commit()
    agent = _agent(session, project_id=project)
    service = AgentService(session)

    with pytest.raises(ForbiddenError):
        service.update_agent_for_user(agent.id, AgentUpdate(project_id=None), OUTSIDER)

    assert (
        service.update_agent_for_user(agent.id, AgentUpdate(project_id=None), OWNER).project_id
        is None
    )


def test_supervisor_config_cannot_reference_invisible_agents(session):
    project = _project(session)
    secret = _agent(session, owner_id=OUTSIDER, name="secret")
    service = AgentService(session)
    config = {"supervisor_agent_id": str(secret.id)}

    with pytest.raises(NotFoundError):
        service.create_agent_for_user(
            AgentCreate(**_REQUIRED, name="sup", project_id=project, runtime_config=config), OWNER
        )


def _foreign_project(session) -> UUID:
    project = Project(name="foreign", owner_id=OUTSIDER)
    session.add(project)
    session.commit()
    return project.id


def _llm(session, project_id=None) -> int:
    llm = LLM(label="m", model="gpt", provider="openai", url="http://llm", project_id=project_id)
    session.add(llm)
    session.commit()
    return llm.id


def test_agent_cannot_use_an_llm_its_author_cannot_see(session):
    project = _project(session)
    hidden = _llm(session, _foreign_project(session))
    visible = _llm(session)
    service = AgentService(session)
    base = {**_REQUIRED, "name": "a", "project_id": project}

    with pytest.raises(NotFoundError):
        service.create_agent_for_user(AgentCreate(**base, model_id=hidden), OWNER)
    assert (
        service.create_agent_for_user(AgentCreate(**base, model_id=visible), OWNER).model_id
        == visible
    )


def test_agent_cannot_use_mcp_tools_its_author_cannot_see(session):
    project = _project(session)
    foreign = MCPServer(label="f", url="http://m", token="t", project_id=_foreign_project(session))
    session.add(foreign)
    session.commit()
    service = AgentService(session)
    base = {**_REQUIRED, "name": "a", "project_id": project}

    with pytest.raises(NotFoundError):
        service.create_agent_for_user(AgentCreate(**base, tool_ids=[f"mcp:{foreign.id}:t"]), OWNER)
    created = service.create_agent_for_user(AgentCreate(**base, tool_ids=["builtin_tool"]), OWNER)
    with pytest.raises(NotFoundError):
        service.update_agent_for_user(
            created.id, AgentUpdate(tool_ids=[f"mcp:{foreign.id}:t"]), OWNER
        )


def test_update_does_not_revalidate_untouched_resources(session):
    project = _project(session)
    agent = _agent(session, project_id=project)
    agent.model_id = _llm(session, _foreign_project(session))
    session.add(agent)
    session.commit()

    updated = AgentService(session).update_agent_for_user(agent.id, AgentUpdate(name="x"), OWNER)

    assert updated.name == "x"


def test_public_global_agent_is_visible_everywhere(session):
    project = _project(session)
    agent = _agent(session, visibility=AgentVisibility.PUBLIC, name="global-public")
    service = AgentService(session)

    assert _names(service.list_agents_for_user(OUTSIDER, 0, 100)) == {"global-public"}
    assert _names(service.list_agents_for_user(MEMBER, 0, 100, project)) == {"global-public"}
    assert service.get_agent_for_user(agent.id, OUTSIDER).id == agent.id


def test_non_public_global_agent_stays_owner_only(session):
    _agent(session, visibility=AgentVisibility.SHARED, name="shared-global")
    _agent(session, visibility=AgentVisibility.PRIVATE, name="private-global")
    service = AgentService(session)

    assert service.list_agents_for_user(OUTSIDER, 0, 100) == []
    assert _names(service.list_agents_for_user(OWNER, 0, 100)) == {
        "shared-global",
        "private-global",
    }


def test_owners_private_global_agent_is_not_listed_inside_projects(session):
    project = _project(session)
    _agent(session, visibility=AgentVisibility.PRIVATE, name="private-global")

    assert AgentService(session).list_agents_for_user(OWNER, 0, 100, project) == []


def test_only_owner_can_modify_a_public_global_agent(session):
    agent = _agent(session, visibility=AgentVisibility.PUBLIC)
    service = AgentService(session)

    with pytest.raises(ForbiddenError):
        service.update_agent_for_user(agent.id, AgentUpdate(name="x"), OUTSIDER)
    with pytest.raises(ForbiddenError):
        service.delete_agent_for_user(agent.id, OUTSIDER)
    assert service.update_agent_for_user(agent.id, AgentUpdate(name="y"), OWNER).name == "y"
