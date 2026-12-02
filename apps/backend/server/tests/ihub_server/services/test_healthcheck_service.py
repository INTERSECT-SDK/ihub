import asyncio
import os
import signal
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient
from psycopg import sql
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url

from ihub_server.core.database_pool import ReadinessQueuePool
from ihub_server.services.healthcheck import HealthcheckService


@asynccontextmanager
async def postgres_listener():
    connections = asyncio.Queue()
    writers = []

    def accept(reader, writer):
        writers.append(writer)
        connections.put_nowait((reader, writer))

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    engine = create_engine(
        f"postgresql+psycopg://test:probe-password@127.0.0.1:{port}/test"
        "?sslmode=disable&gssencmode=disable"
    )
    async with server:
        try:
            yield engine, connections
        finally:
            for writer in writers:
                writer.close()
                await writer.wait_closed()
            engine.dispose()


async def read_message(reader):
    length = int.from_bytes(await reader.readexactly(4), "big")
    return await reader.readexactly(length - 4)


def postgres_message(kind, payload):
    return kind + (len(payload) + 4).to_bytes(4, "big") + payload


async def receive_probe(connections, *, complete_handshake=True, expect_query=True):
    async with asyncio.timeout(3):
        reader, writer = await connections.get()
        startup = await read_message(reader)
        assert b"user\x00test\x00" in startup
        if complete_handshake:
            writer.write(
                postgres_message(b"R", bytes(4))  # AuthenticationOk
                + postgres_message(b"S", b"client_encoding\x00UTF8\x00")
                + postgres_message(b"Z", b"I")  # ReadyForQuery (idle)
            )
            await writer.drain()
            if expect_query:
                await receive_query(reader)
        return reader, writer


async def receive_query(reader):
    async with asyncio.timeout(3):
        assert await reader.readexactly(1) == b"Q"
        assert await read_message(reader) == b"SELECT 1\x00"


async def complete_query(writer):
    writer.write(postgres_message(b"C", b"SELECT 1\x00") + postgres_message(b"Z", b"I"))
    await writer.drain()


@pytest.fixture
def children(monkeypatch):
    processes = []
    launch = asyncio.create_subprocess_exec

    async def track_child(*args, **kwargs):
        assert all("probe-password" not in arg for arg in args)
        process = await launch(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", track_child)
    return processes


@pytest.fixture
def redis_client():
    return AsyncMock(ping=AsyncMock(return_value=True))


@pytest.fixture
def paused_launch(children, monkeypatch):
    launched = asyncio.Event()
    finish_launch = asyncio.Event()
    launch = asyncio.create_subprocess_exec

    async def pause_launch(*args, **kwargs):
        process = await launch(*args, **kwargs)
        launched.set()
        await finish_launch.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", pause_launch)
    return launched, finish_launch


@pytest.mark.parametrize(
    ("redis_result", "errors"),
    [
        (True, []),
        (False, ["redis unavailable"]),
    ],
)
def test_combines_results_after_successful_query(redis_result, errors, redis_client):
    async def check():
        async with postgres_listener() as (engine, connections):
            service = HealthcheckService(engine)
            response = asyncio.create_task(service.check(redis_client))
            try:
                _, writer = await receive_probe(connections)
                await complete_query(writer)
                assert await response == errors
            finally:
                await service.close()

    redis_client.ping.return_value = redis_result
    asyncio.run(check())
    redis_client.ping.assert_awaited_once()


def test_reports_every_unavailable_dependency(redis_client):
    async def check():
        async with postgres_listener() as (engine, connections):
            service = HealthcheckService(engine)
            response = asyncio.create_task(service.check(redis_client))
            try:
                _, writer = await receive_probe(connections)
                writer.close()
                assert await response == ["database unavailable", "redis unavailable"]
            finally:
                await service.close()

    redis_client.ping.side_effect = RedisConnectionError("refused")
    asyncio.run(check())


@pytest.mark.parametrize(
    ("database_ready", "redis_ready", "errors"),
    [
        (False, False, ["database unavailable", "redis unavailable"]),
        (True, False, ["redis unavailable"]),
        (False, True, ["database unavailable"]),
    ],
)
def test_readiness_shares_one_deadline(
    app, redis_client, monkeypatch, database_ready, redis_ready, errors
):
    redis_started = asyncio.Event()
    redis_cancelled = asyncio.Event()
    database_started = asyncio.Event()
    finish_database = asyncio.Event()

    async def stall():
        redis_started.set()
        try:
            await asyncio.Future()
        finally:
            redis_cancelled.set()

    async def probe_database(_deadline):
        database_started.set()
        if not database_ready:
            await finish_database.wait()
        return database_ready

    async def check():
        async with postgres_listener() as (engine, _):
            service = HealthcheckService(engine, timeout_seconds=0.5)
            monkeypatch.setattr(service, "_probe_database", probe_database)
            monkeypatch.setattr(app.state, "healthcheck_service", service, raising=False)
            monkeypatch.setattr(app.state, "redis", redis_client, raising=False)
            try:
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    async with asyncio.timeout(0.8):
                        response = await client.get("/api/v1/healthcheck")
                    assert response.status_code == 503
                    assert response.json() == {"errors": errors}
                    assert database_started.is_set()
                    if not redis_ready:
                        assert redis_started.is_set()
                        async with asyncio.timeout(0.2):
                            await redis_cancelled.wait()
                    if not database_ready:
                        assert not service._database_probe.task.done()
            finally:
                finish_database.set()
                await service.close()

    if not redis_ready:
        redis_client.ping.side_effect = stall
    asyncio.run(check())


@pytest.mark.parametrize("complete_handshake", [False, True], ids=["handshake", "query"])
def test_deadline_reaps_stalled_child_and_allows_retry(children, redis_client, complete_handshake):
    async def check_and_retry():
        loop = asyncio.get_running_loop()
        async with postgres_listener() as (engine, connections):
            timeout = 1.0
            service = HealthcheckService(engine, timeout_seconds=timeout)
            started = loop.time()
            try:
                async with asyncio.timeout(timeout + 0.5):
                    response = asyncio.create_task(service.check(redis_client))
                    reader, _ = await receive_probe(
                        connections, complete_handshake=complete_handshake
                    )
                    assert await response == ["database unavailable"]
                    assert loop.time() - started < timeout + 0.5

                async with asyncio.timeout(1):
                    await asyncio.shield(service._database_probe.task)
                    assert len(children) == 1
                    assert children[0].returncode == -signal.SIGKILL
                    assert await reader.read() == b""

                assert await service.check(redis_client) == ["database unavailable"]
                assert len(children) == 1
                await asyncio.sleep(1)
                retry = asyncio.create_task(service.check(redis_client))
                _, writer = await receive_probe(connections)
                await complete_query(writer)
                assert await retry == []
                assert len(children) == 2
                assert children[1].returncode == 0
            finally:
                await service.close()

    asyncio.run(check_and_retry())


def test_overlapping_callers_share_child_after_one_is_canceled(children, redis_client):
    async def overlap():
        async with postgres_listener() as (engine, connections):
            service = HealthcheckService(engine)
            first = asyncio.create_task(service.check(redis_client))
            try:
                _, writer = await receive_probe(connections)
                second = asyncio.create_task(service.check(redis_client))
                await asyncio.sleep(0)
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                assert len(children) == 1
                assert children[0].returncode is None

                await complete_query(writer)
                assert await second == []
                assert await service.check(redis_client) == []
                assert len(children) == 1
            finally:
                await service.close()

    asyncio.run(overlap())


def test_shutdown_reaps_active_child_and_refuses_new_probes(children, redis_client):
    async def shutdown():
        async with postgres_listener() as (engine, connections):
            service = HealthcheckService(engine, timeout_seconds=10)
            response = asyncio.create_task(service.check(redis_client))
            try:
                reader, _ = await receive_probe(connections)
                async with asyncio.timeout(1):
                    await service.close()
                    assert children[0].returncode == -signal.SIGKILL
                    assert await reader.read() == b""
                    assert await response == ["database unavailable"]
                    assert await service.check(redis_client) == ["database unavailable"]
                assert len(children) == 1
            finally:
                await service.close()

    asyncio.run(shutdown())


def test_readiness_deadline_during_launch(app, children, paused_launch, redis_client, monkeypatch):
    async def check_and_retry():
        launched, finish_launch = paused_launch
        async with postgres_listener() as (engine, connections):
            service = HealthcheckService(engine, timeout_seconds=0.1)
            monkeypatch.setattr(app.state, "healthcheck_service", service, raising=False)
            monkeypatch.setattr(app.state, "redis", redis_client, raising=False)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                path = "/api/v1/healthcheck"
                try:
                    async with asyncio.timeout(0.6):
                        first = asyncio.create_task(client.get(path))
                        await launched.wait()
                        child = children[0]
                        communicate = AsyncMock(wraps=child.communicate)
                        monkeypatch.setattr(child, "communicate", communicate)
                        response = await first
                        assert response.status_code == 503
                        assert response.json() == {"errors": ["database unavailable"]}
                        response = await client.get(path)
                        assert response.status_code == 503
                        assert response.json() == {"errors": ["database unavailable"]}
                        assert children == [child]
                        assert child.returncode is None

                    async with asyncio.timeout(1):
                        finish_launch.set()
                        await asyncio.shield(service._database_probe.task)
                        assert child.returncode == -signal.SIGKILL
                        communicate.assert_not_awaited()

                    # Give the fresh query a normal startup budget for the real subprocess.
                    monkeypatch.setattr(service, "_timeout_seconds", 3.0)
                    assert (await client.get(path)).json() == {"errors": ["database unavailable"]}
                    await asyncio.sleep(1)
                    retry = asyncio.create_task(client.get(path))
                    _, writer = await receive_probe(connections)
                    await complete_query(writer)
                    response = await retry
                    assert response.status_code == 200
                    assert response.json() == {"errors": []}
                    assert len(children) == 2
                    assert children[1].returncode == 0
                finally:
                    finish_launch.set()
                    await service.close()

    asyncio.run(check_and_retry())


def test_shutdown_reaps_child_when_launch_is_in_progress(children, paused_launch, redis_client):
    async def shutdown():
        launched, finish_launch = paused_launch
        async with postgres_listener() as (engine, _):
            service = HealthcheckService(engine, timeout_seconds=10)
            response = asyncio.create_task(service.check(redis_client))
            try:
                async with asyncio.timeout(1):
                    await launched.wait()
                    closing = asyncio.create_task(service.close())
                    await asyncio.sleep(0)
                    assert not closing.done()
                    finish_launch.set()
                    await closing
                    assert children[0].returncode == -signal.SIGKILL
                    assert await response == ["database unavailable"]
            finally:
                finish_launch.set()
                await service.close()

    asyncio.run(shutdown())


def test_refreshes_a_cached_success_after_expiry(children, redis_client):
    async def check():
        async with postgres_listener() as (engine, connections):
            service = HealthcheckService(engine)
            try:
                response = asyncio.create_task(service.check(redis_client))
                _, writer = await receive_probe(connections)
                await complete_query(writer)
                assert await response == []
                assert await service.check(redis_client) == []
                assert len(children) == 1

                await asyncio.sleep(1)
                response = asyncio.create_task(service.check(redis_client))
                _, writer = await receive_probe(connections)
                writer.close()
                assert await response == ["database unavailable"]
                assert len(children) == 2
            finally:
                await service.close()

    asyncio.run(check())


def test_idle_checkout_does_not_wait_create_or_reconnect():
    # SQLite is sufficient to exercise SQLAlchemy's pool bookkeeping.
    engine = create_engine("sqlite://", poolclass=ReadinessQueuePool, pool_size=1, max_overflow=0)
    pool = engine.pool
    creator = Mock(return_value=None)
    event.listen(engine, "do_connect", creator)
    try:
        assert pool.connect_idle() is None
        creator.assert_not_called()
        with engine.connect() as connection:
            assert pool.connect_idle() is None
            connection.connection.invalidate(soft=True)
        assert pool.connect_idle() is None
        assert creator.call_count == 1
        assert pool.checkedout() == 0

        with engine.connect():
            assert creator.call_count == 2
        assert pool.checkedout() == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize("outcome", ["timeout", "shutdown", "disconnect"])
def test_stalled_pooled_checkout_is_invalidated(children, redis_client, outcome):
    async def check():
        async with postgres_listener() as (engine, connections):
            # Use the real driver and pool with the wire fixture, without the dialect's
            # first-connect introspection queries.
            args, kwargs = engine.dialect.create_connect_args(engine.url)
            creator = Mock(side_effect=lambda: psycopg.connect(*args, **kwargs))
            engine.dispose()
            engine.pool = pool = ReadinessQueuePool(creator)

            def warm_pool():
                with engine.connect():
                    pass

            warming = asyncio.create_task(asyncio.to_thread(warm_pool))
            reader, writer = await receive_probe(connections, expect_query=False)
            await warming
            service = HealthcheckService(
                engine, timeout_seconds=10 if outcome == "shutdown" else 0.5
            )
            try:
                response = asyncio.create_task(service.check(redis_client))
                await receive_query(reader)
                assert pool.checkedout() == 1
                if outcome == "shutdown":
                    async with asyncio.timeout(1):
                        await service.close()
                elif outcome == "disconnect":
                    writer.close()
                    _, fallback = await receive_probe(connections)
                    await complete_query(fallback)

                assert await response == (
                    [] if outcome == "disconnect" else ["database unavailable"]
                )
                async with asyncio.timeout(1):
                    await asyncio.shield(service._database_probe.task)
                    assert pool.checkedout() == 0
                    if outcome != "disconnect":
                        # libpq may send Terminate before closing the socket.
                        assert await reader.read() in (b"", postgres_message(b"X", b""))
                        assert not children
                assert creator.call_count == 1

                if outcome == "timeout":
                    assert await service.check(redis_client) == ["database unavailable"]
                    await asyncio.sleep(1)
                    retry = asyncio.create_task(service.check(redis_client))
                    _, fallback = await receive_probe(connections)
                    await complete_query(fallback)
                    assert await retry == []
                    assert len(children) == 1
                    assert creator.call_count == 1
                elif outcome == "shutdown":
                    assert await service.check(redis_client) == ["database unavailable"]
                    assert not children
                else:
                    assert len(children) == 1
            finally:
                await service.close()

    asyncio.run(check())


def test_live_readiness_uses_idle_connection_with_role_at_connection_limit(
    app, children, redis_client, monkeypatch
):
    admin_url = os.environ.get("IHUB_READINESS_TEST_POSTGRES_URL")
    if admin_url is None:
        pytest.skip("set IHUB_READINESS_TEST_POSTGRES_URL to a disposable PostgreSQL admin URL")

    url = make_url(admin_url)
    admin_engine = create_engine(url)
    args, kwargs = admin_engine.dialect.create_connect_args(url)
    role = f"readiness_{uuid4().hex}"
    password = uuid4().hex
    engine = create_engine(
        url.set(username=role, password=password), poolclass=ReadinessQueuePool, pool_size=20
    )

    async def check():
        service = HealthcheckService(engine)
        monkeypatch.setattr(app.state, "healthcheck_service", service, raising=False)
        monkeypatch.setattr(app.state, "redis", redis_client, raising=False)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get("/api/v1/healthcheck")
            assert response.status_code == 200
            assert response.json() == {"errors": []}
            assert not children
            assert engine.pool.checkedout() == 0
        finally:
            await service.close()

    with psycopg.connect(*args, **kwargs, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER CONNECTION LIMIT 1 PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )
        try:
            with engine.connect() as connection:
                pid = connection.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
            args, kwargs = engine.dialect.create_connect_args(engine.url)
            with (
                pytest.raises(psycopg.OperationalError, match="too many connections for role"),
                psycopg.connect(*args, **kwargs),
            ):
                pass
            asyncio.run(check())
            with engine.connect() as connection:
                assert connection.exec_driver_sql("SELECT pg_backend_pid()").scalar_one() == pid
        finally:
            engine.dispose()
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
