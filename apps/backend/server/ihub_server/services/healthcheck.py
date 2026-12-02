"""Readiness checks for the dependencies every request path needs."""

import asyncio
import logging
from typing import TYPE_CHECKING, Protocol

import anyio
import psycopg
from redis.exceptions import RedisError

if TYPE_CHECKING:
    from ihub_server.core.environment import Settings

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

    def __init__(self, settings: "Settings", timeout_seconds: float = 3.0) -> None:
        self._settings = settings
        self._timeout_seconds = timeout_seconds
        self._database_probe: asyncio.Task[bool] | None = None

    async def check(self, redis_client: PingableRedis) -> list[str]:
        """Return user-safe errors for unavailable dependencies; empty means ready."""
        errors: list[str] = []
        if not await self._database_ready():
            errors.append("database unavailable")
        if not await self._redis_ready(redis_client):
            errors.append("redis unavailable")
        return errors

    async def close(self) -> None:
        """Drain any probe still running after its callers disconnected."""
        if self._database_probe is not None:
            await self._database_probe

    async def _database_ready(self) -> bool:
        if self._database_probe is None:
            self._database_probe = asyncio.create_task(self._probe_database())
        return await asyncio.shield(self._database_probe)

    async def _probe_database(self) -> bool:
        try:
            # Keep the deadline active if the driver tries to cancel the query.
            with anyio.fail_after(self._timeout_seconds):
                connection = await psycopg.AsyncConnection.connect(
                    host=self._settings.POSTGRESQL_HOST,
                    port=self._settings.POSTGRESQL_PORT,
                    dbname=self._settings.POSTGRESQL_DATABASE,
                    user=self._settings.POSTGRESQL_USERNAME,
                    password=self._settings.POSTGRESQL_PASSWORD,
                    connect_timeout=3,
                    options="-c statement_timeout=2500",
                    autocommit=True,
                )
                try:
                    await connection.execute("SELECT 1")
                finally:
                    # Closing this unpooled connection needs no database response.
                    await connection.close()
        except (psycopg.Error, OSError, TimeoutError):
            _log.warning("Readiness: database check failed", exc_info=True)
            return False
        finally:
            self._database_probe = None
        return True

    async def _redis_ready(self, redis_client: PingableRedis) -> bool:
        try:
            await asyncio.wait_for(redis_client.ping(), timeout=self._timeout_seconds)
        except (RedisError, OSError, TimeoutError):
            _log.warning("Readiness: redis check failed", exc_info=True)
            return False
        return True
