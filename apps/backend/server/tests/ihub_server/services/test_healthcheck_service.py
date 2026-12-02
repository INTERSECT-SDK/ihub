import asyncio
from threading import Event
from unittest.mock import AsyncMock, Mock

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import QueuePool

from ihub_server.services.healthcheck import HealthcheckService

SET_TIMEOUT = "SET LOCAL statement_timeout = 2500"
CHECK_QUERY = "SELECT 1"
PROBE_EVENTS = ["checkout", "begin", SET_TIMEOUT, CHECK_QUERY, "rollback", "checkin"]


@pytest.fixture
def database():
    engine = create_engine(
        "sqlite://",
        poolclass=QueuePool,
        pool_size=1,
        connect_args={"check_same_thread": False},
    )
    events = []

    @event.listens_for(engine, "checkout")
    def checkout(*_args):
        events.append("checkout")

    @event.listens_for(engine, "begin")
    def begin(_connection):
        events.append("begin")

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def execute(_connection, _cursor, statement, parameters, _context, _executemany):
        events.append(statement)
        # SQLite exercises SQLAlchemy's pool and transaction lifecycle.
        # The PostgreSQL SET LOCAL syntax is verified against PostgreSQL separately.
        if statement == SET_TIMEOUT:
            statement = CHECK_QUERY
        return statement, parameters

    @event.listens_for(engine, "rollback")
    def rollback(_connection):
        events.append("rollback")

    @event.listens_for(engine, "checkin")
    def checkin(*_args):
        events.append("checkin")

    yield engine, events
    engine.dispose()


@pytest.fixture
def redis_client():
    return AsyncMock(ping=AsyncMock(return_value=True))


def test_ready_when_database_and_redis_respond(database, redis_client):
    engine, events = database
    assert asyncio.run(HealthcheckService(engine).check(redis_client)) == []
    assert events == PROBE_EVENTS
    redis_client.ping.assert_awaited_once()


def test_failed_query_rolls_back_and_returns_connection(database, redis_client):
    engine, events = database

    @event.listens_for(engine, "before_cursor_execute")
    def fail_query(*_args):
        if events[-1] == CHECK_QUERY:
            raise OperationalError(CHECK_QUERY, None, OSError("query failed"))

    assert asyncio.run(HealthcheckService(engine).check(redis_client)) == ["database unavailable"]
    assert events == PROBE_EVENTS


def test_reports_every_unavailable_dependency(database, redis_client, monkeypatch):
    engine, _ = database
    monkeypatch.setattr(engine, "connect", Mock(side_effect=OSError("refused")))
    redis_client.ping.side_effect = RedisConnectionError("refused")
    assert asyncio.run(HealthcheckService(engine).check(redis_client)) == [
        "database unavailable",
        "redis unavailable",
    ]


def test_reports_redis_that_does_not_answer_in_time(database, redis_client):
    async def stall():
        await asyncio.Event().wait()

    engine, _ = database
    redis_client.ping.side_effect = stall
    service = HealthcheckService(engine, timeout_seconds=0.1)
    assert asyncio.run(service.check(redis_client)) == ["redis unavailable"]


def test_reports_false_redis_ping(database, redis_client):
    engine, _ = database
    redis_client.ping.return_value = False
    assert asyncio.run(HealthcheckService(engine).check(redis_client)) == ["redis unavailable"]


@pytest.mark.parametrize("stall_at", ["checkout", "query"])
def test_deadline_preserves_inflight_probe_until_cleanup(
    database, redis_client, monkeypatch, stall_at
):
    engine, events = database
    released = Event()

    async def check_and_retry():
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        checked_in = asyncio.Event()
        connect = engine.connect

        def stall():
            loop.call_soon_threadsafe(started.set)
            assert released.wait(5)

        def checkout():
            if stall_at == "checkout" and not released.is_set():
                stall()
            return connect()

        @event.listens_for(engine, "before_cursor_execute")
        def stall_query(*_args):
            if stall_at == "query" and events[-1] == CHECK_QUERY and not released.is_set():
                stall()

        @event.listens_for(engine, "checkin")
        def checkin(*_args):
            loop.call_soon_threadsafe(checked_in.set)

        monkeypatch.setattr(engine, "connect", Mock(side_effect=checkout))
        service = HealthcheckService(engine, timeout_seconds=0.2)
        try:
            assert await service.check(redis_client) == ["database unavailable"]
            assert started.is_set()
            assert await service.check(redis_client) == ["database unavailable"]
            engine.connect.assert_called_once()
            await asyncio.wait_for(service.close(), timeout=1)
            assert not checked_in.is_set()
        finally:
            released.set()

        await asyncio.wait_for(checked_in.wait(), timeout=1)
        assert events == (["checkout", "checkin"] if stall_at == "checkout" else PROBE_EVENTS)
        async with asyncio.timeout(1):
            while await service.check(redis_client):
                await asyncio.sleep(0)
        assert engine.connect.call_count == 2
        assert events[-len(PROBE_EVENTS) :] == PROBE_EVENTS

    asyncio.run(check_and_retry())


def test_overlapping_requests_share_probe_even_if_first_caller_disconnects(database, redis_client):
    engine, events = database
    release_query = Event()

    async def overlap():
        loop = asyncio.get_running_loop()
        query_started = asyncio.Event()

        @event.listens_for(engine, "before_cursor_execute")
        def stall_query(*_args):
            if events[-1] == CHECK_QUERY:
                loop.call_soon_threadsafe(query_started.set)
                assert release_query.wait(5)

        service = HealthcheckService(engine)
        first = asyncio.create_task(service.check(redis_client))
        try:
            await asyncio.wait_for(query_started.wait(), timeout=1)
            second = asyncio.create_task(service.check(redis_client))
            await asyncio.sleep(0)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
        finally:
            release_query.set()
        assert await second == []

    asyncio.run(overlap())
    assert events == PROBE_EVENTS
