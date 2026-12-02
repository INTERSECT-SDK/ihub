"""Bounded, synchronous work for an idle PostgreSQL readiness checkout."""

from contextlib import closing
from selectors import DefaultSelector
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING

from psycopg import Connection, Error, generators
from psycopg.generators import Ready
from psycopg.pq import ExecStatus, TransactionStatus
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from ihub_server.core.database_pool import ReadinessQueuePool

if TYPE_CHECKING:
    from psycopg.pq.abc import PGconn, PGresult


def probe_idle_connection(engine: Engine, deadline: float, stopping: Event) -> bool | None:
    """Try a pooled query. Return None when the cold-start probe can be tried."""
    if stopping.is_set() or monotonic() >= deadline:
        return False
    pool = engine.pool
    if not isinstance(pool, ReadinessQueuePool):
        return None
    try:
        checkout = pool.connect_idle()
    except (Error, OSError, SQLAlchemyError):
        return None
    if checkout is None:
        return None

    reusable = False
    try:
        connection = checkout.driver_connection
        if not isinstance(connection, Connection):
            return None
        pgconn = connection.pgconn
        if pgconn.transaction_status != TransactionStatus.IDLE:
            return None
        if stopping.is_set() or monotonic() >= deadline:
            reusable = True
            return False
        previous_mode = pgconn.nonblocking
        pgconn.nonblocking = 1
        pgconn.send_query(b"SELECT 1")
        results = _read_results(pgconn, deadline, stopping)
        pgconn.nonblocking = previous_mode
        reusable = pgconn.transaction_status == TransactionStatus.IDLE
    except TimeoutError:
        return False
    except (Error, OSError, SQLAlchemyError):
        return None
    else:
        return (
            True
            if reusable and len(results) == 1 and results[0].status == ExecStatus.TUPLES_OK
            else None
        )
    finally:
        try:
            if not reusable:
                checkout.invalidate()
        finally:
            checkout.close()


def _read_results(pgconn: "PGconn", deadline: float, stopping: Event) -> "list[PGresult]":
    # Psycopg's generator flushes and drains libpq without starting a transaction.
    with DefaultSelector() as selector, closing(generators.execute(pgconn)) as query:
        try:
            selector.register(pgconn.socket, next(query))
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or stopping.is_set():
                    raise TimeoutError
                # Wake periodically for shutdown as well as for socket activity.
                events = selector.select(min(remaining, 0.05))
                if events and monotonic() < deadline and not stopping.is_set():
                    wait_for = query.send(Ready(events[0][1]))
                    selector.modify(pgconn.socket, wait_for)
        except StopIteration as completed:
            results: list[PGresult] = completed.value
            return results
