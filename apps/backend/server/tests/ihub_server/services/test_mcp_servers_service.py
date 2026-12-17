"""Behavior tests for MCP server access control, run against an in-memory database."""

from uuid import UUID, uuid4

import pytest
from sqlmodel import Session, SQLModel, create_engine

from ihub_server.models import (
    AccessLevel,
    MCPServer,
    MCPServerCreate,
    MCPServerUpdate,
    Project,
    ProjectPermission,
    ProjectVisibility,
)
from ihub_server.services.errors import BadRequestError, ForbiddenError, NotFoundError
from ihub_server.services.mcp_servers import MCPServerService

OWNER = uuid4()
VIEWER = uuid4()
EDITOR = uuid4()
OUTSIDER = uuid4()


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(
        engine,
        tables=[Project.__table__, ProjectPermission.__table__, MCPServer.__table__],
    )
    with Session(engine) as db_session:
        yield db_session


def _project(session: Session, visibility=ProjectVisibility.PRIVATE) -> UUID:
    project = Project(name="p", owner_id=OWNER, visibility=visibility)
    session.add(project)
    session.commit()
    session.add(
        ProjectPermission(project_id=project.id, user_id=VIEWER, access_level=AccessLevel.VIEW)
    )
    session.add(
        ProjectPermission(project_id=project.id, user_id=EDITOR, access_level=AccessLevel.EDIT)
    )
    session.commit()
    return project.id


def _server(session, *, project_id=None, owner_id=OWNER, label="s") -> MCPServer:
    server = MCPServer(
        label=label, url="http://a", token="secret", project_id=project_id, owner_id=owner_id
    )
    session.add(server)
    session.commit()
    return server


def _labels(servers) -> set[str]:
    return {server.label for server in servers}


def test_list_hides_servers_of_inaccessible_projects(session):
    mine, hidden = _project(session), _project(session)
    _server(session, project_id=mine, label="visible")
    _server(session, project_id=hidden, label="hidden")
    _server(session, label="global")
    session.exec(ProjectPermission.__table__.delete().where(ProjectPermission.project_id == hidden))
    session.exec(ProjectPermission.__table__.delete().where(ProjectPermission.user_id == OUTSIDER))

    result = MCPServerService(session).list_mcp_servers(0, 100, OUTSIDER)

    assert _labels(result) == {"global"}
    assert _labels(MCPServerService(session).list_mcp_servers(0, 100, VIEWER)) >= {
        "visible",
        "global",
    }


def test_list_rejects_inaccessible_project(session):
    project = _project(session)

    with pytest.raises(ForbiddenError):
        MCPServerService(session).list_mcp_servers(0, 100, OUTSIDER, project)


def test_get_hides_servers_in_inaccessible_projects(session):
    server = _server(session, project_id=_project(session))
    service = MCPServerService(session)

    assert service.get_mcp_server_for_user(server.id, VIEWER).id == server.id
    with pytest.raises(NotFoundError):
        service.get_mcp_server_for_user(server.id, OUTSIDER)


def test_create_needs_project_edit_and_sets_owner(session):
    project = _project(session)
    service = MCPServerService(session)
    payload = {"label": "new", "url": "http://x", "token": "t", "project_id": project}

    assert service.create_mcp_server(MCPServerCreate(**payload), EDITOR).owner_id == EDITOR
    with pytest.raises(ForbiddenError):
        service.create_mcp_server(MCPServerCreate(**payload), VIEWER)
    with pytest.raises(ForbiddenError):
        service.create_mcp_server(MCPServerCreate(**payload), OUTSIDER)


def test_viewer_cannot_update_or_delete_project_server(session):
    server = _server(session, project_id=_project(session))
    service = MCPServerService(session)

    with pytest.raises(ForbiddenError):
        service.update_mcp_server(server.id, MCPServerUpdate(label="x"), VIEWER)
    with pytest.raises(ForbiddenError):
        service.delete_mcp_server(server.id, VIEWER)
    service.delete_mcp_server(server.id, EDITOR)


def test_only_creator_can_modify_global_server(session):
    server = _server(session)
    ownerless = _server(session, owner_id=None, label="legacy")
    service = MCPServerService(session)

    with pytest.raises(ForbiddenError):
        service.update_mcp_server(server.id, MCPServerUpdate(label="x"), OUTSIDER)
    with pytest.raises(ForbiddenError):
        service.delete_mcp_server(ownerless.id, OUTSIDER)
    assert service.update_mcp_server(server.id, MCPServerUpdate(label="y"), OWNER).label == "y"


def test_changing_url_requires_reentering_token(session):
    server = _server(session)
    service = MCPServerService(session)

    with pytest.raises(BadRequestError):
        service.update_mcp_server(server.id, MCPServerUpdate(url="http://evil"), OWNER)

    updated = service.update_mcp_server(
        server.id, MCPServerUpdate(url="http://ok", token="new"), OWNER
    )
    assert updated.url == "http://ok"


def test_cannot_move_server_into_inaccessible_project_or_make_it_global(session):
    mine = _project(session)
    foreign = Project(name="f", owner_id=OUTSIDER)
    session.add(foreign)
    session.commit()
    server = _server(session, project_id=mine)
    service = MCPServerService(session)

    with pytest.raises(ForbiddenError):
        service.update_mcp_server(server.id, MCPServerUpdate(project_id=foreign.id), OWNER)
    with pytest.raises(ForbiddenError):
        service.update_mcp_server(server.id, MCPServerUpdate(project_id=None), EDITOR)


def test_creator_can_make_a_project_server_global_and_back(session):
    project = _project(session)
    server = _server(session, project_id=project)
    service = MCPServerService(session)

    made_global = service.update_mcp_server(server.id, MCPServerUpdate(project_id=None), OWNER)
    assert made_global.project_id is None
    assert service.get_mcp_server_for_user(server.id, OUTSIDER).id == server.id
    with pytest.raises(ForbiddenError):
        service.update_mcp_server(server.id, MCPServerUpdate(label="x"), EDITOR)

    moved_back = service.update_mcp_server(server.id, MCPServerUpdate(project_id=project), OWNER)
    assert moved_back.project_id == project
