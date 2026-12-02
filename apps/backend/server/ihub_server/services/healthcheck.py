"""Readiness checks for the dependencies every request path needs."""

import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from redis.exceptions import RedisError

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

_log = logging.getLogger(__name__)


class PingableRedis(Protocol):
    """The part of the async Redis client that readiness needs."""

    async def ping(self) -> bool: ...


@dataclass(frozen=True)
class _DatabaseProbe:
    task: asyncio.Task[bool]
    deadline: float


class HealthcheckService:
    """Check that PostgreSQL and Redis respond.

    Brokers are registered at runtime and are optional, so they do not gate
    readiness. Each check is bounded by ``timeout_seconds`` so a hung
    dependency fails the probe instead of stalling it.
    """

    def __init__(self, engine: "Engine", timeout_seconds: float = 3.0) -> None:
        args, kwargs = engine.dialect.create_connect_args(engine.url)
        # The dialect's Python adapters are only needed by the application engine.
        kwargs.pop("context", None)
        self._database_connect_parameters = json.dumps((args, kwargs)).encode()
        self._timeout_seconds = timeout_seconds
        self._database_probe: _DatabaseProbe | None = None
        self._database_process: asyncio.subprocess.Process | None = None
        self._closed = False

    async def check(self, redis_client: PingableRedis) -> list[str]:
        """Return user-safe errors for unavailable dependencies; empty means ready."""
        errors: list[str] = []
        if not await self._database_ready():
            errors.append("database unavailable")
        if not await self._redis_ready(redis_client):
            errors.append("redis unavailable")
        return errors

    async def close(self) -> None:
        """Stop accepting probes and reap any active child."""
        self._closed = True
        probe = self._database_probe
        if probe is not None and not probe.task.done():
            if self._database_process is not None:
                self._kill(self._database_process)
            await asyncio.shield(probe.task)

    async def _database_ready(self) -> bool:
        if self._closed:
            return False
        loop = asyncio.get_running_loop()
        probe = self._database_probe
        if probe is None or probe.task.done():
            deadline = loop.time() + self._timeout_seconds
            probe = _DatabaseProbe(asyncio.create_task(self._probe_database(deadline)), deadline)
            self._database_probe = probe
        if loop.time() >= probe.deadline:
            return False
        try:
            async with asyncio.timeout_at(probe.deadline):
                # The shared task owns the child through launch and cleanup.
                return await asyncio.shield(probe.task)
        except TimeoutError:
            return False

    async def _probe_database(self, deadline: float) -> bool:
        loop = asyncio.get_running_loop()
        try:
            if self._closed or loop.time() >= deadline:
                return False
            # Let launch finish so cleanup always has a process handle.
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "ihub_server.services._postgres_probe",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._database_process = process
            try:
                if self._closed:
                    return False
                if loop.time() >= deadline:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    await process.communicate(self._database_connect_parameters)
                if self._closed:
                    return False
                if loop.time() >= deadline:
                    raise TimeoutError
                if process.returncode == 0:
                    return True
                _log.warning("Readiness: database check failed")
            finally:
                self._kill(process)
                if process.stdin is not None:
                    process.stdin.close()
                await process.wait()
                self._database_process = None
        except TimeoutError:
            _log.warning("Readiness: database check exceeded its deadline")
        except OSError:
            _log.warning("Readiness: database check failed")
        return False

    @staticmethod
    def _kill(process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                # The child may have exited before asyncio received its exit status.
                pass

    async def _redis_ready(self, redis_client: PingableRedis) -> bool:
        try:
            return await asyncio.wait_for(redis_client.ping(), timeout=self._timeout_seconds)
        except (RedisError, OSError, TimeoutError):
            _log.warning("Readiness: redis check failed", exc_info=True)
            return False
