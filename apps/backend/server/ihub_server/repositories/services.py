"""Repository helpers for Service CRUD and lifecycle registration."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from sqlalchemy import false, text, update
from sqlmodel import Session, col, select

from ihub_server.models import Service, ServiceCreate, ServiceUpdate

if TYPE_CHECKING:
    from ihub_server.utils.lifecycle_message import ParsedBrokerMessage


def list_services(session: Session, offset: int, limit: int) -> list[Service]:
    return cast(list[Service], session.exec(select(Service).offset(offset).limit(limit)).all())


def list_services_for_broker(session: Session, broker_id: int) -> list[Service]:
    return cast(
        list[Service],
        session.exec(select(Service).where(Service.broker_id == broker_id)).all(),
    )


def get_service(session: Session, service_id: int) -> Service | None:
    return session.get(Service, service_id)


def get_service_by_name(session: Session, service_name: str) -> Service | None:
    return session.exec(select(Service).where(Service.name == service_name)).first()


def create_service(
    session: Session,
    service: ServiceCreate,
    *,
    commit: bool = True,
) -> Service:
    db_service = Service.model_validate(service)
    session.add(db_service)
    if commit:
        session.commit()
        session.refresh(db_service)
    else:
        session.flush()
    return db_service


def update_service(
    session: Session,
    service: Service,
    updates: ServiceUpdate,
    *,
    commit: bool = True,
) -> Service:
    service_data = updates.model_dump(exclude_unset=True)
    service.sqlmodel_update(service_data)
    session.add(service)
    if commit:
        session.commit()
        session.refresh(service)
    else:
        session.flush()
    return service


def lock_lifecycle_service(session: Session, service_name: str) -> None:
    """Serialize lifecycle writes by service name until the transaction ends."""
    connection = session.connection()
    dialect = connection.dialect.name
    if dialect == "postgresql":
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"ihub:lifecycle-service:{service_name}"},
        )
    elif dialect == "sqlite":
        # Start a write transaction before looking up a row that may not exist.
        connection.execute(update(Service).where(false()).values(name=col(Service.name)))
    else:
        msg = f"Lifecycle service locking does not support database dialect {dialect!r}"
        raise NotImplementedError(msg)


def upsert_from_lifecycle(
    session: Session,
    parsed_message: ParsedBrokerMessage,
    broker_id: int,
    *,
    commit: bool = True,
) -> Service:
    hierarchy = parsed_message.hierarchy
    lock_lifecycle_service(session, hierarchy.service)

    existing = get_service_by_name(session, hierarchy.service)
    if existing is not None:
        updates = ServiceUpdate(
            broker_id=broker_id,
            last_lifecycle_message=parsed_message.created_at,
            organization=hierarchy.organization,
            facility=hierarchy.facility,
            system=hierarchy.system,
            subsystem=hierarchy.subsystem,
        )
        return update_service(session, existing, updates, commit=commit)

    new_service = ServiceCreate(
        name=hierarchy.service,
        created_at=parsed_message.created_at,
        broker_id=broker_id,
        organization=hierarchy.organization,
        facility=hierarchy.facility,
        system=hierarchy.system,
        subsystem=hierarchy.subsystem,
    )
    return create_service(session, new_service, commit=commit)
