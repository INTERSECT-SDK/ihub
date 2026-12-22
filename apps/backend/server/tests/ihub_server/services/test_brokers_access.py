"""Behavior tests for broker access control, run against an in-memory database."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import String
from sqlalchemy.types import NullType
from sqlmodel import Session, SQLModel, create_engine

from ihub_server.models import (
    AccessLevel,
    Broker,
    BrokerCreate,
    BrokerUpdate,
    Project,
    ProjectPermission,
)
from ihub_server.models.broker import ProtocolEnum
from ihub_server.services.brokers import BrokerService
from ihub_server.services.errors import BadRequestError, ForbiddenError, NotFoundError

OWNER = uuid4()
VIEWER = uuid4()
EDITOR = uuid4()
OUTSIDER = uuid4()


@pytest.fixture
def session():
    # Some broker columns are declared by name only (no type); SQLite needs one to build DDL.
    untyped = [c for c in Broker.__table__.columns if isinstance(c.type, NullType)]
    for column in untyped:
        column.type = String()
    try:
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(
            engine,
            tables=[Project.__table__, ProjectPermission.__table__, Broker.__table__],
        )
        with Session(engine) as db_session:
            yield db_session
    finally:
        for column in untyped:
            column.type = NullType()


def _project(session: Session, owner: UUID = OWNER) -> UUID:
    """Create a project; only OWNER's projects are shared with the viewer and editor."""
    project = Project(name="p", owner_id=owner)
    session.add(project)
    session.commit()
    if owner == OWNER:
        for user, level in ((VIEWER, AccessLevel.VIEW), (EDITOR, AccessLevel.EDIT)):
            session.add(ProjectPermission(project_id=project.id, user_id=user, access_level=level))
        session.commit()
    return project.id


def _broker(session, *, project_id=None, owner_id=OWNER, label="b") -> Broker:
    broker = Broker(
        label=label,
        host_ip="10.0.0.1",
        port="5672",
        protocol=ProtocolEnum.AMQP,
        username="u",
        password="secret",
        orchestrator_url="http://orch",
        orchestrator_api_key="key",
        project_id=project_id,
        owner_id=owner_id,
    )
    session.add(broker)
    session.commit()
    return broker


def _labels(brokers) -> set[str]:
    return {broker.label for broker in brokers}


def test_list_shows_global_and_accessible_project_brokers_only(session):
    mine = _project(session)
    hidden = _project(session, owner=OUTSIDER)
    _broker(session, project_id=mine, label="mine")
    _broker(session, project_id=hidden, label="hidden")
    _broker(session, label="global")
    service = BrokerService(session)

    assert _labels(service.list_brokers_for_user(0, 100, VIEWER)) == {"mine", "global"}
    assert _labels(service.list_brokers_for_user(0, 100, OUTSIDER)) == {"global", "hidden"}
    with pytest.raises(ForbiddenError):
        service.list_brokers_for_user(0, 100, VIEWER, hidden)


def test_get_hides_brokers_in_inaccessible_projects(session):
    broker = _broker(session, project_id=_project(session))
    service = BrokerService(session)

    assert service.get_broker_for_user(broker.id, VIEWER).id == broker.id
    with pytest.raises(NotFoundError):
        service.get_broker_for_user(broker.id, OUTSIDER)


def test_global_broker_is_readable_by_all_but_modifiable_only_by_owner(session):
    broker = _broker(session)
    ownerless = _broker(session, owner_id=None, label="seed")
    service = BrokerService(session)

    assert service.get_broker_for_user(broker.id, OUTSIDER).id == broker.id
    with pytest.raises(ForbiddenError):
        service.require_modify_for_user(broker.id, OUTSIDER)
    with pytest.raises(ForbiddenError):
        service.delete_broker_for_user(ownerless.id, OWNER)
    assert service.require_modify_for_user(broker.id, OWNER).id == broker.id


def test_create_sets_owner_and_needs_project_edit(session):
    project = _project(session)
    service = BrokerService(session)
    payload = {
        "label": "new",
        "hostIP": "h",
        "port": "1",
        "protocol": "amqp0.9.1",
        "username": "u",
        "password": "p",
        "project_id": project,
    }

    assert service.create_broker_for_user(BrokerCreate(**payload), EDITOR).owner_id == EDITOR
    with pytest.raises(ForbiddenError):
        service.create_broker_for_user(BrokerCreate(**payload), VIEWER)
    global_broker = service.create_broker_for_user(
        BrokerCreate(**{**payload, "project_id": None}), OUTSIDER
    )
    assert global_broker.owner_id == OUTSIDER


def test_viewer_cannot_modify_a_project_broker(session):
    broker = _broker(session, project_id=_project(session))
    service = BrokerService(session)

    with pytest.raises(ForbiddenError):
        service.update_broker_for_user(broker.id, BrokerUpdate(label="x"), VIEWER)
    with pytest.raises(ForbiddenError):
        service.require_modify_for_user(broker.id, VIEWER)
    assert service.require_modify_for_user(broker.id, EDITOR).id == broker.id


def test_changing_the_address_requires_reentering_secrets(session):
    broker = _broker(session)
    service = BrokerService(session)

    with pytest.raises(BadRequestError):
        service.update_broker_for_user(broker.id, BrokerUpdate(hostIP="evil.example"), OWNER)
    with pytest.raises(BadRequestError):
        service.update_broker_for_user(
            broker.id, BrokerUpdate(orchestratorUrl="http://evil"), OWNER
        )

    updated = service.update_broker_for_user(
        broker.id, BrokerUpdate(hostIP="10.0.0.2", password="new"), OWNER
    )
    assert updated.host_ip == "10.0.0.2"
    assert service.update_broker_for_user(broker.id, BrokerUpdate(label="ok"), OWNER).label == "ok"


def test_cannot_move_broker_into_inaccessible_project_or_make_it_global(session):
    mine = _project(session)
    foreign = _project(session, owner=OUTSIDER)
    broker = _broker(session, project_id=mine)
    service = BrokerService(session)

    with pytest.raises(ForbiddenError):
        service.update_broker_for_user(broker.id, BrokerUpdate(project_id=foreign), OWNER)
    with pytest.raises(ForbiddenError):
        service.update_broker_for_user(broker.id, BrokerUpdate(project_id=None), EDITOR)


def test_creator_can_make_a_project_broker_global(session):
    broker = _broker(session, project_id=_project(session))
    service = BrokerService(session)

    made_global = service.update_broker_for_user(broker.id, BrokerUpdate(project_id=None), OWNER)

    assert made_global.project_id is None
    assert service.get_broker_for_user(broker.id, OUTSIDER).id == broker.id
