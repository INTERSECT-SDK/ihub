import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.schema import CreateSchema, DropSchema
from sqlmodel import Session, SQLModel, create_engine, select

from ihub_server.models import Capability, LifecycleMessage, Service
from ihub_server.models.service import Hierarchy
from ihub_server.services import lifecycle as lifecycle_module
from ihub_server.services.capabilities import CapabilityService
from ihub_server.services.lifecycle import LifecycleIngestService, LifecycleMessageService
from ihub_server.utils.lifecycle_message import ParsedBrokerMessage


def test_create_from_message_returns_empty_without_advertisement(monkeypatch):
    service = LifecycleMessageService(session=None)
    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_a: [])

    assert service.create_from_message({}, {}, broker_id=1) == []


def test_create_from_message_persists_each_capability(monkeypatch):
    service = LifecycleMessageService(session=None)
    first, second = SimpleNamespace(name="first"), SimpleNamespace(name="second")
    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_a: [first, second])
    monkeypatch.setattr(
        lifecycle_module.lifecycle_repository,
        "create_lifecycle_message",
        lambda _session, parsed: f"created-{parsed.name}",
    )

    assert service.create_from_message({}, {}, broker_id=1) == [
        "created-first",
        "created-second",
    ]


def test_handle_lifecycle_message_skips_when_unparsed(monkeypatch):
    calls = []

    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_a: [])

    @contextmanager
    def session_factory():
        calls.append("session")
        yield None

    service = LifecycleIngestService(session_factory)

    service.handle_lifecycle_message({}, {}, broker_id=1)

    assert calls == []


def test_handle_lifecycle_message_upserts(monkeypatch):
    parsed = SimpleNamespace()
    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_a: [parsed])
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_a: SimpleNamespace(status="connected"),
    )

    lifecycle_calls = []
    service_calls = []
    capability_calls = []

    class FakeLifecycleService:
        def __init__(self, _session):
            pass

        def create_from_parsed(self, _msg, **_kwargs):
            lifecycle_calls.append("created")

    class FakeServiceService:
        def __init__(self, _session):
            pass

        def upsert_from_lifecycle(self, _msg, _broker_id, **_kwargs):
            service_calls.append("upsert")
            return SimpleNamespace(id=1)

    class FakeCapabilityService:
        def __init__(self, _session):
            pass

        def upsert_from_lifecycle(self, _msg, _service, **_kwargs):
            capability_calls.append("upsert")

    monkeypatch.setattr(lifecycle_module, "LifecycleMessageService", FakeLifecycleService)
    monkeypatch.setattr(lifecycle_module, "ServiceService", FakeServiceService)
    monkeypatch.setattr(lifecycle_module, "CapabilityService", FakeCapabilityService)

    @contextmanager
    def session_factory():
        yield SimpleNamespace(commit=lambda: None)

    service = LifecycleIngestService(session_factory)

    service.handle_lifecycle_message({}, {}, broker_id=1)

    assert lifecycle_calls == ["created"]
    assert service_calls == ["upsert"]
    assert capability_calls == ["upsert"]


def test_handle_lifecycle_message_skips_when_broker_disconnected(monkeypatch):
    parsed = SimpleNamespace()
    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_a: [parsed])
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_a: SimpleNamespace(status="disconnected"),
    )

    lifecycle_calls = []
    service_calls = []
    capability_calls = []

    class FakeLifecycleService:
        def __init__(self, _session):
            lifecycle_calls.append("init")

    class FakeServiceService:
        def __init__(self, _session):
            service_calls.append("init")

    class FakeCapabilityService:
        def __init__(self, _session):
            capability_calls.append("init")

    monkeypatch.setattr(lifecycle_module, "LifecycleMessageService", FakeLifecycleService)
    monkeypatch.setattr(lifecycle_module, "ServiceService", FakeServiceService)
    monkeypatch.setattr(lifecycle_module, "CapabilityService", FakeCapabilityService)

    @contextmanager
    def session_factory():
        yield None

    service = LifecycleIngestService(session_factory)

    service.handle_lifecycle_message({}, {}, broker_id=1)

    assert lifecycle_calls == []
    assert service_calls == []
    assert capability_calls == []


def test_handle_lifecycle_message_skips_when_broker_missing(monkeypatch):
    parsed = SimpleNamespace()
    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_a: [parsed])
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_a: None,
    )

    lifecycle_calls = []

    class FakeLifecycleService:
        def __init__(self, _session):
            lifecycle_calls.append("init")

    monkeypatch.setattr(lifecycle_module, "LifecycleMessageService", FakeLifecycleService)

    @contextmanager
    def session_factory():
        yield None

    service = LifecycleIngestService(session_factory)

    service.handle_lifecycle_message({}, {}, broker_id=1)

    assert lifecycle_calls == []


def test_list_messages(monkeypatch):
    service = LifecycleMessageService(session=None)
    monkeypatch.setattr(
        lifecycle_module.lifecycle_repository,
        "list_lifecycle_messages",
        lambda *_a: ["msg"],
    )

    assert service.list_messages(1, 0, 10) == ["msg"]


def test_duplicate_lifecycle_ingest_refreshes_capability_schema(monkeypatch):
    engine = create_engine("sqlite://")
    Service.__table__.create(engine)
    Capability.__table__.create(engine)
    LifecycleMessage.__table__.create(engine)
    first_created_at = datetime(2026, 7, 10, 12, tzinfo=UTC)

    def parsed_message(
        message_id: str,
        created_at: datetime,
        endpoints_schema: dict,
    ) -> ParsedBrokerMessage:
        parsed = ParsedBrokerMessage(
            message_id=message_id,
            broker_id=1,
            created_at=created_at,
            hierarchy=Hierarchy(
                organization="org",
                facility="facility",
                system="system",
                subsystem="subsystem",
                service="service",
            ),
        )
        parsed.sdk_capability_name = "example-capability"
        parsed.endpoint_names = ", ".join(endpoints_schema["endpoints"])
        parsed.endpoints_schema = endpoints_schema
        return parsed

    messages = iter(
        [
            parsed_message(
                "message-1",
                first_created_at,
                {"endpoints": {"first": {}}},
            ),
            parsed_message(
                "message-2",
                first_created_at + timedelta(minutes=5),
                {
                    "endpoints": {"second": {}},
                    "components": {"schemas": {"EventPayload": {"type": "object"}}},
                },
            ),
        ]
    )
    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_args: [next(messages)])
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )

    ingest_service = LifecycleIngestService(lambda: Session(engine))
    ingest_service.handle_lifecycle_message({}, {}, broker_id=1)
    ingest_service.handle_lifecycle_message({}, {}, broker_id=1)

    with Session(engine) as session:
        lifecycle_rows = session.exec(select(LifecycleMessage)).all()
        capability = session.exec(select(Capability)).one()

    assert len(lifecycle_rows) == 1
    assert lifecycle_rows[0].message_id == "message-2"
    assert capability.endpoints_schema == {
        "endpoints": {"second": {}},
        "components": {"schemas": {"EventPayload": {"type": "object"}}},
    }
    assert capability.last_lifecycle_message.replace(tzinfo=UTC) == (
        first_created_at + timedelta(minutes=5)
    )
    engine.dispose()


@pytest.mark.parametrize(
    ("root_schema", "schemas"),
    [
        (
            "Node",
            {
                "Node": {
                    "type": "object",
                    "properties": {"next": {"$ref": "#/components/schemas/Node"}},
                }
            },
        ),
        (
            "A",
            {
                "A": {
                    "type": "object",
                    "properties": {"b": {"$ref": "#/components/schemas/B"}},
                },
                "B": {
                    "type": "object",
                    "properties": {"a": {"$ref": "#/components/schemas/A"}},
                },
            },
        ),
    ],
    ids=["direct-recursion", "indirect-recursion"],
)
def test_lifecycle_ingest_persists_recursive_schemas_as_json(
    monkeypatch,
    root_schema,
    schemas,
):
    engine = create_engine("sqlite://")
    Service.__table__.create(engine)
    Capability.__table__.create(engine)
    LifecycleMessage.__table__.create(engine)
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )
    headers = SimpleNamespace(
        source="org.facility.system.subsystem.recursive-service",
        created_at=datetime(2026, 9, 21, tzinfo=UTC),
        message_id=f"recursive-{root_schema}",
    )
    payload = {
        "schema": {
            "capabilities": {
                "BaseCapability": {},
                "RecursiveCapability": {
                    "endpoints": {
                        "recursive": {
                            "publish": {
                                "message": {
                                    "payload": {"$ref": f"#/components/schemas/{root_schema}"}
                                }
                            }
                        }
                    }
                },
            },
            "components": {"schemas": schemas},
        }
    }

    LifecycleIngestService(lambda: Session(engine)).handle_lifecycle_message(
        headers,
        payload,
        broker_id=1,
    )

    with Session(engine) as session:
        persisted = session.exec(select(Capability)).one().endpoints_schema

    assert persisted is not None
    assert persisted["endpoints"]["recursive"]["publish"]["message"]["payload"] == {
        "$ref": f"#/components/schemas/{root_schema}"
    }
    assert persisted["components"]["schemas"] == schemas
    json.dumps(persisted)
    engine.dispose()


def test_lifecycle_ingest_scopes_same_capability_name_to_service(monkeypatch):
    engine = create_engine("sqlite://")
    Service.__table__.create(engine)
    Capability.__table__.create(engine)
    LifecycleMessage.__table__.create(engine)
    first_published_at = datetime(2026, 8, 24, 12, tzinfo=UTC)

    def parsed_message(
        *,
        message_id: str,
        broker_id: int,
        service_name: str,
        created_at: datetime,
        endpoint_name: str,
    ) -> ParsedBrokerMessage:
        parsed = ParsedBrokerMessage(
            message_id=message_id,
            broker_id=broker_id,
            created_at=created_at,
            hierarchy=Hierarchy(
                organization="org",
                facility="facility",
                system="system",
                subsystem="subsystem",
                service=service_name,
            ),
        )
        parsed.sdk_capability_name = "shared-capability"
        parsed.endpoint_names = endpoint_name
        parsed.endpoints_schema = {"endpoints": {endpoint_name: {}}}
        return parsed

    messages = iter(
        [
            parsed_message(
                message_id="service-a-1",
                broker_id=1,
                service_name="service-a",
                created_at=first_published_at,
                endpoint_name="service-a-original",
            ),
            parsed_message(
                message_id="service-b-1",
                broker_id=2,
                service_name="service-b",
                created_at=first_published_at + timedelta(minutes=1),
                endpoint_name="service-b-original",
            ),
            parsed_message(
                message_id="service-a-2",
                broker_id=3,
                service_name="service-a",
                created_at=first_published_at + timedelta(minutes=2),
                endpoint_name="service-a-updated",
            ),
        ]
    )
    monkeypatch.setattr(lifecycle_module, "parse_broker_messages", lambda *_args: [next(messages)])
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )

    ingest_service = LifecycleIngestService(lambda: Session(engine))
    ingest_service.handle_lifecycle_message({}, {}, broker_id=1)
    ingest_service.handle_lifecycle_message({}, {}, broker_id=2)

    with Session(engine) as session:
        service_b = session.exec(select(Service).where(Service.name == "service-b")).one()
        service_b_capability = session.exec(
            select(Capability).where(Capability.service_id == service_b.id)
        ).one()
        service_b_snapshot = (
            service_b_capability.id,
            service_b_capability.broker_id,
            service_b_capability.last_lifecycle_message,
            service_b_capability.endpoints_schema,
        )

    ingest_service.handle_lifecycle_message({}, {}, broker_id=3)

    with Session(engine) as session:
        services = session.exec(select(Service)).all()
        capabilities = session.exec(select(Capability)).all()
        capabilities_by_service = {
            session.get(Service, capability.service_id).name: capability
            for capability in capabilities
        }

    assert len(services) == 2
    assert len(capabilities) == 2
    assert set(capabilities_by_service) == {"service-a", "service-b"}
    assert capabilities_by_service["service-a"].broker_id == 3
    assert capabilities_by_service["service-a"].endpoints_schema == {
        "endpoints": {"service-a-updated": {}},
    }
    preserved_service_b = capabilities_by_service["service-b"]
    assert (
        preserved_service_b.id,
        preserved_service_b.broker_id,
        preserved_service_b.last_lifecycle_message,
        preserved_service_b.endpoints_schema,
    ) == service_b_snapshot
    engine.dispose()


def _create_lifecycle_health_engine():
    engine = create_engine("sqlite://")
    Service.__table__.create(engine)
    Capability.__table__.create(engine)
    LifecycleMessage.__table__.create(engine)
    return engine


def _lifecycle_health_headers(message_id: str, service: str = "service"):
    return SimpleNamespace(
        source=f"org.facility.system.subsystem.{service}",
        created_at=datetime(2026, 9, 26, 12, tzinfo=UTC),
        message_id=message_id,
    )


def _lifecycle_health_payload(endpoint_name: str, *, valid: bool = True):
    return {
        "schema": {
            "capabilities": {
                "BaseCapability": {},
                "HealthCapability": {
                    "endpoints": {endpoint_name: {}} if valid else [],
                },
            }
        }
    }


def test_attributable_parse_failure_records_and_success_clears_health(monkeypatch):
    engine = _create_lifecycle_health_engine()
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )
    ingest = LifecycleIngestService(lambda: Session(engine))
    ingest.handle_lifecycle_message(
        _lifecycle_health_headers("successful"),
        _lifecycle_health_payload("preserved"),
        broker_id=1,
    )
    ingest.handle_lifecycle_message(
        _lifecycle_health_headers("other-successful", "other-service"),
        _lifecycle_health_payload("other-preserved"),
        broker_id=1,
    )

    with pytest.raises(TypeError, match="endpoints must be an object"):
        ingest.handle_lifecycle_message(
            _lifecycle_health_headers("rejected"),
            _lifecycle_health_payload("ignored", valid=False),
            broker_id=1,
        )

    with Session(engine) as session:
        service = session.exec(select(Service).where(Service.name == "service")).one()
        other_service = session.exec(select(Service).where(Service.name == "other-service")).one()
        capability = session.exec(
            select(Capability).where(Capability.service_id == service.id)
        ).one()
        other_capability = session.exec(
            select(Capability).where(Capability.service_id == other_service.id)
        ).one()
        lifecycle = session.exec(
            select(LifecycleMessage).where(LifecycleMessage.service == "service")
        ).one()
        assert capability.lifecycle_error == lifecycle_module.LIFECYCLE_PARSING_ERROR
        assert capability.lifecycle_error_at is not None
        assert capability.endpoints_schema == {"endpoints": {"preserved": {}}}
        assert lifecycle.message_id == "rejected"
        assert lifecycle.endpoint_names == "preserved"
        assert other_capability.lifecycle_error is None

    ingest.handle_lifecycle_message(
        _lifecycle_health_headers("recovered"),
        _lifecycle_health_payload("recovered"),
        broker_id=1,
    )

    with Session(engine) as session:
        service = session.exec(select(Service).where(Service.name == "service")).one()
        recovered = session.exec(
            select(Capability).where(Capability.service_id == service.id)
        ).one()
        assert recovered.lifecycle_error is None
        assert recovered.lifecycle_error_at is None

    engine.dispose()


def test_persistence_failure_preserves_last_successful_metadata(monkeypatch):
    engine = _create_lifecycle_health_engine()
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )
    ingest = LifecycleIngestService(lambda: Session(engine))
    ingest.handle_lifecycle_message(
        _lifecycle_health_headers("successful"),
        _lifecycle_health_payload("preserved"),
        broker_id=1,
    )

    def fail_capability_upsert(*_args, **_kwargs):
        raise RuntimeError("database detail that must remain server-only")

    monkeypatch.setattr(
        lifecycle_module.CapabilityService,
        "upsert_from_lifecycle",
        fail_capability_upsert,
    )

    with pytest.raises(RuntimeError, match="database detail"):
        ingest.handle_lifecycle_message(
            _lifecycle_health_headers("failed-save"),
            _lifecycle_health_payload("must-not-replace"),
            broker_id=1,
        )

    with Session(engine) as session:
        capability = session.exec(select(Capability)).one()
        lifecycle = session.exec(select(LifecycleMessage)).one()
        assert capability.lifecycle_error == lifecycle_module.LIFECYCLE_PERSISTENCE_ERROR
        assert capability.endpoints_schema == {"endpoints": {"preserved": {}}}
        assert lifecycle.message_id == "failed-save"
        assert lifecycle.endpoint_names == "preserved"

    engine.dispose()


def _multi_capability_payload(*, invalid_capability: str | None = None):
    capabilities = {
        "intersect_sdk": {"endpoints": {"get_status": {}}},
        "FirstCapability": {"endpoints": {"first": {}}},
        "SecondCapability": {"endpoints": {"second": {}}},
        "ThirdCapability": {"endpoints": {"third": {}}},
    }
    if invalid_capability is not None:
        capabilities[invalid_capability] = {"endpoints": []}
    return {"schema": {"capabilities": capabilities}}


def test_lifecycle_ingest_persists_every_capability_of_a_service(monkeypatch):
    engine = _create_lifecycle_health_engine()
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )

    LifecycleIngestService(lambda: Session(engine)).handle_lifecycle_message(
        _lifecycle_health_headers("multi-capability"),
        _multi_capability_payload(),
        broker_id=1,
    )

    with Session(engine) as session:
        service = session.exec(select(Service)).one()
        capabilities = CapabilityService(session).list_capabilities_for_service(
            service.id, offset=0, limit=100
        )
        lifecycle_messages = session.exec(select(LifecycleMessage)).all()

    assert sorted(capability.name for capability in capabilities) == [
        "FirstCapability",
        "SecondCapability",
        "ThirdCapability",
    ]
    assert {capability.name: capability.endpoints_schema for capability in capabilities} == {
        "FirstCapability": {"endpoints": {"first": {}}},
        "SecondCapability": {"endpoints": {"second": {}}},
        "ThirdCapability": {"endpoints": {"third": {}}},
    }
    assert all(capability.lifecycle_last_updated for capability in capabilities)
    assert sorted(message.sdk_capability_name for message in lifecycle_messages) == [
        "FirstCapability",
        "SecondCapability",
        "ThirdCapability",
    ]
    engine.dispose()


@pytest.fixture(params=["sqlite", "postgresql"])
def lifecycle_registration_engine(request, tmp_path):
    schema = None
    if request.param == "postgresql":
        url = os.environ.get("IHUB_LIFECYCLE_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("set IHUB_LIFECYCLE_TEST_POSTGRES_URL to a disposable PostgreSQL URL")
        schema = f"lifecycle_test_{uuid4().hex}"
        engine = create_engine(
            url,
            connect_args={"options": f"-c search_path={schema} -c statement_timeout=10000"},
        )
    else:
        engine = create_engine(
            f"sqlite:///{tmp_path / 'lifecycle.db'}", connect_args={"timeout": 10}
        )

    try:
        with engine.begin() as connection:
            if schema is not None:
                connection.execute(CreateSchema(schema))
            # Provide the foreign key target while the test stubs broker status.
            connection.exec_driver_sql("CREATE TABLE broker (id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql("INSERT INTO broker (id) VALUES (1)")
            SQLModel.metadata.create_all(
                connection,
                tables=[Service.__table__, Capability.__table__, LifecycleMessage.__table__],
            )
        yield engine
    finally:
        try:
            if schema is not None:
                with engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        finally:
            engine.dispose()


def test_concurrent_advertisements_register_one_service(lifecycle_registration_engine, monkeypatch):
    engine = lifecycle_registration_engine
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )

    first_registered = Event()
    second_attempting_write = Event()
    create_message = lifecycle_module.lifecycle_repository.create_lifecycle_message

    def pause_first_advertisement(session, parsed, *, commit):
        if parsed.message_id == "first-advertisement" and parsed.sdk_capability_name == "First":
            first_registered.set()
            assert second_attempting_write.wait(timeout=5), "second advertisement did not reach SQL"
        return create_message(session, parsed, commit=commit)

    monkeypatch.setattr(
        lifecycle_module.lifecycle_repository, "create_lifecycle_message", pause_first_advertisement
    )

    @event.listens_for(engine, "before_cursor_execute")
    def observe_registration_write(_conn, _cursor, statement, _params, _context, _executemany):
        # With the first advertisement paused, the second reaches either the lock
        # or, on the old path, an INSERT based on a stale lookup.
        sql = statement.lower()
        if first_registered.is_set() and (
            sql.startswith(("update service ", "insert into service "))
            or "pg_advisory_xact_lock" in sql
        ):
            second_attempting_write.set()

    ingest = LifecycleIngestService(lambda: Session(engine))

    def advertise(message_id, first_capability):
        payload = {
            "schema": {
                "capabilities": {
                    "intersect_sdk": {},
                    first_capability: {"endpoints": {"unique": {}}},
                    "Shared": {"endpoints": {"shared": {}}},
                },
            },
        }
        ingest.handle_lifecycle_message(_lifecycle_health_headers(message_id), payload, broker_id=1)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(advertise, "first-advertisement", "First")
        assert first_registered.wait(timeout=5), "first advertisement did not register service"
        second = executor.submit(advertise, "second-advertisement", "Second")
        first.result(timeout=15)
        second.result(timeout=15)

    with Session(engine) as session:
        service = session.exec(select(Service)).one()
        capabilities = session.exec(select(Capability)).all()
        messages = session.exec(select(LifecycleMessage)).all()
        assert [capability.service_id for capability in capabilities] == [service.id] * 3
        assert sorted(capability.name for capability in capabilities) == [
            "First",
            "Second",
            "Shared",
        ]
        assert sorted(message.sdk_capability_name for message in messages) == [
            "First",
            "Second",
            "Shared",
        ]


@pytest.mark.parametrize("lifecycle_registration_engine", ["postgresql"], indirect=True)
def test_successful_retry_waits_for_rejected_advertisement(
    lifecycle_registration_engine, monkeypatch
):
    engine = lifecycle_registration_engine
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )
    ingest = LifecycleIngestService(lambda: Session(engine))

    def advertise(message_id, *, invalid_capability=None):
        ingest.handle_lifecycle_message(
            _lifecycle_health_headers(message_id, "overlap-service"),
            _multi_capability_payload(invalid_capability=invalid_capability),
            broker_id=1,
        )

    advertise("accepted")
    first_error_written = Event()
    release_rejection = Event()
    rejected_pid = None
    record_error = lifecycle_module.lifecycle_repository.record_ingest_error

    def pause_after_first_error(session, identity, error_message, received_at):
        nonlocal rejected_pid
        recorded = record_error(session, identity, error_message, received_at)
        if identity.sdk_capability_name == "FirstCapability":
            session.flush()
            rejected_pid = session.connection().scalar(text("SELECT pg_backend_pid()"))
            first_error_written.set()
            assert release_rejection.wait(timeout=15), "rejected advertisement was not released"
        return recorded

    monkeypatch.setattr(
        lifecycle_module.lifecycle_repository, "record_ingest_error", pause_after_first_error
    )
    waiting_for_rejection = text("""
        SELECT EXISTS (
            SELECT 1 FROM pg_locks
            WHERE locktype = 'advisory' AND NOT granted
              AND :rejected_pid = ANY(pg_blocking_pids(pid))
        )
    """)

    with ThreadPoolExecutor(max_workers=2) as executor:
        rejected = executor.submit(advertise, "rejected", invalid_capability="SecondCapability")
        try:
            assert first_error_written.wait(timeout=5), "rejection did not write its first error"
            retry = executor.submit(advertise, "retry")
            with engine.connect() as connection:
                deadline = monotonic() + 5
                while not connection.scalar(waiting_for_rejection, {"rejected_pid": rejected_pid}):
                    assert monotonic() < deadline, "PostgreSQL did not report the retry waiting"
                    sleep(0.02)
        finally:
            release_rejection.set()

        with pytest.raises(TypeError, match="endpoints must be an object"):
            rejected.result(timeout=15)
        retry.result(timeout=15)

    with Session(engine) as session:
        capabilities = session.exec(select(Capability)).all()
        messages = session.exec(select(LifecycleMessage)).all()
        assert {
            capability.name: (capability.lifecycle_error, capability.lifecycle_error_at)
            for capability in capabilities
        } == {
            "FirstCapability": (None, None),
            "SecondCapability": (None, None),
            "ThirdCapability": (None, None),
        }
        assert {message.sdk_capability_name: message.message_id for message in messages} == {
            "FirstCapability": "retry",
            "SecondCapability": "retry",
            "ThirdCapability": "retry",
        }


def test_rejected_multi_capability_advertisement_marks_every_capability(monkeypatch):
    engine = _create_lifecycle_health_engine()
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )
    ingest = LifecycleIngestService(lambda: Session(engine))
    ingest.handle_lifecycle_message(
        _lifecycle_health_headers("accepted"),
        _multi_capability_payload(),
        broker_id=1,
    )

    with pytest.raises(TypeError, match="endpoints must be an object"):
        ingest.handle_lifecycle_message(
            _lifecycle_health_headers("rejected"),
            _multi_capability_payload(invalid_capability="SecondCapability"),
            broker_id=1,
        )

    with Session(engine) as session:
        capabilities = session.exec(select(Capability)).all()

    assert {capability.name: capability.lifecycle_error for capability in capabilities} == {
        "FirstCapability": lifecycle_module.LIFECYCLE_PARSING_ERROR,
        "SecondCapability": lifecycle_module.LIFECYCLE_PARSING_ERROR,
        "ThirdCapability": lifecycle_module.LIFECYCLE_PARSING_ERROR,
    }
    assert {capability.name: capability.endpoints_schema for capability in capabilities} == {
        "FirstCapability": {"endpoints": {"first": {}}},
        "SecondCapability": {"endpoints": {"second": {}}},
        "ThirdCapability": {"endpoints": {"third": {}}},
    }
    engine.dispose()


def test_rejected_advertisement_continues_after_one_health_write_fails(
    lifecycle_registration_engine, monkeypatch, caplog
):
    engine = lifecycle_registration_engine
    monkeypatch.setattr(lifecycle_module._log, "propagate", True)
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )
    ingest = LifecycleIngestService(lambda: Session(engine))
    ingest.handle_lifecycle_message(
        _lifecycle_health_headers("accepted"), _multi_capability_payload(), broker_id=1
    )
    prior_error_at = datetime(2026, 9, 26, 11)
    with Session(engine) as session:
        middle = session.exec(select(Capability).where(Capability.name == "SecondCapability")).one()
        middle_message = session.exec(
            select(LifecycleMessage).where(
                LifecycleMessage.sdk_capability_name == "SecondCapability"
            )
        ).one()
        prior_message_updated = middle_message.last_updated
        middle.lifecycle_error = "Prior error"
        middle.lifecycle_error_at = prior_error_at
        session.commit()

    record_error = lifecycle_module.lifecycle_repository.record_ingest_error

    def fail_middle_write(session, identity, error_message, received_at):
        recorded = record_error(session, identity, error_message, received_at)
        if identity.sdk_capability_name == "SecondCapability":
            session.flush()
            raise RuntimeError("health write failed")
        return recorded

    monkeypatch.setattr(
        lifecycle_module.lifecycle_repository, "record_ingest_error", fail_middle_write
    )

    with pytest.raises(TypeError, match="endpoints must be an object"):
        ingest.handle_lifecycle_message(
            _lifecycle_health_headers("rejected"),
            _multi_capability_payload(invalid_capability="SecondCapability"),
            broker_id=1,
        )

    with Session(engine) as session:
        capabilities = {c.name: c for c in session.exec(select(Capability))}
        messages = {m.sdk_capability_name: m for m in session.exec(select(LifecycleMessage))}
        for name in ("FirstCapability", "ThirdCapability"):
            assert capabilities[name].lifecycle_error == lifecycle_module.LIFECYCLE_PARSING_ERROR
            assert capabilities[name].lifecycle_error_at is not None
            assert messages[name].message_id == "rejected"
            assert messages[name].last_updated == capabilities[name].lifecycle_error_at
        assert (
            capabilities["FirstCapability"].lifecycle_error_at
            == capabilities["ThirdCapability"].lifecycle_error_at
        )
        assert capabilities["SecondCapability"].lifecycle_error == "Prior error"
        assert capabilities["SecondCapability"].lifecycle_error_at == prior_error_at
        assert messages["SecondCapability"].message_id == "accepted"
        assert messages["SecondCapability"].last_updated == prior_message_updated

    assert (
        "broker_id=1 message_id=rejected source=org.facility.system.subsystem.service "
        "capability=SecondCapability" in caplog.text
    )


@pytest.mark.parametrize("lifecycle_registration_engine", ["sqlite"], indirect=True)
@pytest.mark.parametrize("failure_point", ["lock", "commit"])
def test_health_batch_failure_preserves_original_ingest_error(
    lifecycle_registration_engine, monkeypatch, caplog, failure_point
):
    engine = lifecycle_registration_engine
    monkeypatch.setattr(lifecycle_module._log, "propagate", True)
    monkeypatch.setattr(
        lifecycle_module.broker_repository,
        "get_broker",
        lambda *_args: SimpleNamespace(status="connected"),
    )
    ingest = LifecycleIngestService(lambda: Session(engine))
    ingest.handle_lifecycle_message(
        _lifecycle_health_headers("accepted"), _multi_capability_payload(), broker_id=1
    )

    def fail_batch(*_args):
        raise RuntimeError(f"health batch {failure_point} failed")

    if failure_point == "lock":
        monkeypatch.setattr(
            lifecycle_module.service_repository, "lock_lifecycle_service", fail_batch
        )
    else:
        monkeypatch.setattr(Session, "commit", fail_batch)

    with pytest.raises(TypeError, match="endpoints must be an object"):
        ingest.handle_lifecycle_message(
            _lifecycle_health_headers("rejected"),
            _multi_capability_payload(invalid_capability="SecondCapability"),
            broker_id=1,
        )

    assert (
        "Failed to record lifecycle ingest health batch. broker_id=1 message_id=rejected"
        in caplog.text
    )
    assert f"health batch {failure_point} failed" in caplog.text
    with Session(engine) as session:
        capabilities = session.exec(select(Capability)).all()
        messages = session.exec(select(LifecycleMessage)).all()
        assert [(c.lifecycle_error, c.lifecycle_error_at) for c in capabilities] == [
            (None, None)
        ] * 3
        assert [m.message_id for m in messages] == ["accepted"] * 3
