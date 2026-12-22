"""Repository helpers for Broker CRUD operations."""

from collections.abc import Sequence
from typing import cast
from uuid import UUID

from sqlmodel import Session, or_, select

from ihub_server.models import Broker, BrokerCreate, BrokerUpdate


def list_brokers(
    session: Session,
    offset: int,
    limit: int,
    project_id: UUID | None = None,
    visible_project_ids: Sequence[UUID] | None = None,
) -> list[Broker]:
    """List brokers.

    Unscoped (internal use) unless ``visible_project_ids`` is given. Then global
    brokers plus those of ``project_id``, or of every project in ``visible_project_ids``.
    """
    statement = select(Broker)
    if visible_project_ids is not None:
        project_ids = [project_id] if project_id is not None else list(visible_project_ids)
        statement = statement.where(
            or_(
                Broker.project_id.is_(None),  # type: ignore[union-attr]
                Broker.project_id.in_(project_ids),  # type: ignore[union-attr]
            )
        )
    elif project_id is not None:
        statement = statement.where(
            or_(Broker.project_id == project_id, Broker.project_id.is_(None))  # type: ignore[union-attr]
        )
    return cast(list[Broker], session.exec(statement.offset(offset).limit(limit)).all())


def get_broker(session: Session, broker_id: int) -> Broker | None:
    return session.get(Broker, broker_id)


def create_broker(session: Session, broker: BrokerCreate, owner_id: UUID | None = None) -> Broker:
    db_broker = Broker.model_validate(broker, update={"owner_id": owner_id})
    session.add(db_broker)
    session.commit()
    session.refresh(db_broker)
    return db_broker


def update_broker(session: Session, broker: Broker, updates: BrokerUpdate) -> Broker:
    broker_data = updates.model_dump(exclude_unset=True)
    broker.sqlmodel_update(broker_data)
    session.add(broker)
    session.commit()
    session.refresh(broker)
    return broker


def delete_broker(session: Session, broker: Broker) -> None:
    session.delete(broker)
    session.commit()
