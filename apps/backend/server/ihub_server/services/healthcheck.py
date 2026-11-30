"""Readiness checks for the dependencies every request path needs."""

import asyncio
import logging
from typing import Protocol

import sqlalchemy as sa
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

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

    def __init__(self, engine: sa.Engine, timeout_seconds: float = 3.0) -> None:
        self._engine = engine
        self._timeout_seconds = timeout_seconds

    async def check(self, redis_client: PingableRedis) -> list[str]:
        """Return user-safe errors for unavailable dependencies; empty means ready."""
        errors: list[str] = []
        if not await self._database_ready():
            errors.append("database unavailable")
        if not await self._redis_ready(redis_client):
            errors.append("redis unavailable")
        return errors

    async def _database_ready(self) -> bool:
        try:
            await asyncio.wait_for(
                asyncio.to_thread(self._select_one), timeout=self._timeout_seconds
            )
        except (SQLAlchemyError, TimeoutError):
            _log.warning("Readiness: database check failed", exc_info=True)
            return False
        return True

    def _select_one(self) -> None:
        with self._engine.connect() as connection:
            connection.execute(sa.text("SELECT 1"))

    async def _redis_ready(self, redis_client: PingableRedis) -> bool:
        try:
            await asyncio.wait_for(redis_client.ping(), timeout=self._timeout_seconds)
        except (RedisError, OSError, TimeoutError):
            _log.warning("Readiness: redis check failed", exc_info=True)
            return False
        return True
