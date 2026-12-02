"""Readiness checks for the dependencies every request path needs."""

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Protocol

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

_log = logging.getLogger(__name__)


class PingableRedis(Protocol):
    """The part of the async Redis client that readiness needs."""

    async def ping(self) -> bool: ...


class HealthcheckService:
    """Check that PostgreSQL and Redis respond.

    Brokers are registered at runtime and are optional, so they do not gate
    readiness. Each check is bounded by ``timeout_seconds`` so a hung
    dependency fails the probe instead of stalling it.
    """

    def __init__(self, engine: "Engine", timeout_seconds: float = 3.0) -> None:
        self._engine = engine
        self._timeout_seconds = timeout_seconds
        self._database_probe: asyncio.Future[bool] | None = None
        self._database_deadline = 0.0

    async def check(self, redis_client: PingableRedis) -> list[str]:
        """Return user-safe errors for unavailable dependencies; empty means ready."""
        errors: list[str] = []
        if not await self._database_ready():
            errors.append("database unavailable")
        if not await self._redis_ready(redis_client):
            errors.append("redis unavailable")
        return errors

    async def close(self) -> None:
        """Wait for an active probe up to its original deadline."""
        if self._database_probe is not None and not self._database_probe.done():
            await self._wait_for_database(self._database_probe)

    async def _database_ready(self) -> bool:
        if self._database_probe is None or self._database_probe.done():
            self._database_deadline = time.monotonic() + self._timeout_seconds
            self._database_probe = asyncio.get_running_loop().run_in_executor(
                None, self._probe_database, self._database_deadline
            )
        return await self._wait_for_database(self._database_probe)

    async def _wait_for_database(self, probe: asyncio.Future[bool]) -> bool:
        remaining = self._database_deadline - time.monotonic()
        # A deadline or caller cancellation must leave the worker in flight
        # until it releases the connection.
        await asyncio.wait({probe}, timeout=max(0.0, remaining))
        if not probe.done():
            _log.warning("Readiness: database check exceeded its deadline")
            return False
        return probe.result()

    def _probe_database(self, deadline: float) -> bool:
        try:
            if time.monotonic() >= deadline:
                return False
            # On exit SQLAlchemy rolls back the implicit transaction and
            # returns the connection to the application pool.
            with self._engine.connect() as connection:
                if time.monotonic() >= deadline:
                    return False
                connection.exec_driver_sql("SET LOCAL statement_timeout = 2500")
                connection.exec_driver_sql("SELECT 1")
        except (SQLAlchemyError, OSError, TimeoutError):
            _log.warning("Readiness: database check failed", exc_info=True)
            return False
        return time.monotonic() < deadline

    async def _redis_ready(self, redis_client: PingableRedis) -> bool:
        try:
            return await asyncio.wait_for(redis_client.ping(), timeout=self._timeout_seconds)
        except (RedisError, OSError, TimeoutError):
            _log.warning("Readiness: redis check failed", exc_info=True)
            return False
