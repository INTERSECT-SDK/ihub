import asyncio
from unittest.mock import AsyncMock

import psycopg
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from ihub_server.core.environment import settings
from ihub_server.services.healthcheck import HealthcheckService


@pytest.fixture
def database(monkeypatch):
    connection = AsyncMock(spec=psycopg.AsyncConnection)
    connect = AsyncMock(return_value=connection)
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
    return connect, connection


def test_ready_when_database_and_redis_respond(database):
    connect, connection = database
    assert asyncio.run(HealthcheckService(settings).check(AsyncMock())) == []
    connect.assert_awaited_once_with(
        host=settings.POSTGRESQL_HOST,
        port=settings.POSTGRESQL_PORT,
        dbname=settings.POSTGRESQL_DATABASE,
        user=settings.POSTGRESQL_USERNAME,
        password=settings.POSTGRESQL_PASSWORD,
        connect_timeout=3,
        options="-c statement_timeout=2500",
        autocommit=True,
    )
    connection.execute.assert_awaited_once_with("SELECT 1")
    connection.close.assert_awaited_once()


def test_database_probe_unwraps_bracketed_ipv6_host(database):
    connect, _ = database
    ipv6_settings = settings.model_copy(update={"POSTGRESQL_HOST": "[::1]"})

    assert asyncio.run(HealthcheckService(ipv6_settings).check(AsyncMock())) == []
    assert connect.await_args.kwargs["host"] == "::1"


def test_database_probe_preserves_url_connection_options(database, monkeypatch):
    connect, _ = database
    url = f"{settings.postgres_url}?sslmode=require&options=-c%20search_path%3Dpublic"
    monkeypatch.setattr(type(settings), "postgres_url", property(lambda _: url))

    assert asyncio.run(HealthcheckService(settings).check(AsyncMock())) == []
    assert connect.await_args.kwargs["sslmode"] == "require"
    assert connect.await_args.kwargs["options"] == (
        "-c search_path=public -c statement_timeout=2500"
    )


def test_reports_every_unavailable_dependency(database):
    connect, _ = database
    connect.side_effect = psycopg.OperationalError("refused")
    redis_client = AsyncMock()
    redis_client.ping.side_effect = RedisConnectionError("refused")
    assert asyncio.run(HealthcheckService(settings).check(redis_client)) == [
        "database unavailable",
        "redis unavailable",
    ]


async def _stall(*_args, **_kwargs):
    await asyncio.Event().wait()


def test_reports_redis_that_does_not_answer_in_time(database):
    redis_client = AsyncMock()
    redis_client.ping.side_effect = _stall
    service = HealthcheckService(settings, timeout_seconds=0.05)
    assert asyncio.run(service.check(redis_client)) == ["redis unavailable"]


def test_stalled_connect_times_out_and_can_retry(database):
    connect, connection = database
    connect.side_effect = _stall
    service = HealthcheckService(settings, timeout_seconds=0.05)

    async def check_and_retry():
        assert await service.check(AsyncMock()) == ["database unavailable"]
        connection.close.assert_not_awaited()
        connect.side_effect = None
        assert await service.check(AsyncMock()) == []
        connection.close.assert_awaited_once()

    asyncio.run(check_and_retry())


def test_stalled_query_times_out_even_when_driver_attempts_cleanup(database):
    _, connection = database

    async def stall_query(*_args):
        try:
            await _stall()
        except asyncio.CancelledError:
            # Psycopg can wait for another network response while cancelling.
            await _stall()
            raise

    connection.execute.side_effect = stall_query
    service = HealthcheckService(settings, timeout_seconds=0.05)
    assert asyncio.run(service.check(AsyncMock())) == ["database unavailable"]
    connection.close.assert_awaited_once()


def test_overlapping_requests_share_probe_even_if_first_caller_disconnects(database):
    connect, connection = database
    service = HealthcheckService(settings)

    async def overlap():
        query_started = asyncio.Event()
        finish_query = asyncio.Event()

        async def query(*_args):
            query_started.set()
            await finish_query.wait()

        connection.execute.side_effect = query
        first = asyncio.create_task(service.check(AsyncMock()))
        await query_started.wait()
        second = asyncio.create_task(service.check(AsyncMock()))
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        finish_query.set()
        assert await second == []

    asyncio.run(overlap())
    connect.assert_awaited_once()
    connection.close.assert_awaited_once()
