"""Readiness checks for the dependencies every request path needs."""

import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING, Protocol

from redis.exceptions import RedisError

from ._pooled_postgres_probe import probe_idle_connection

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

_log = logging.getLogger(__name__)
_DATABASE_CACHE_SECONDS = 1.0


class PingableRedis(Protocol):
    """The part of the async Redis client that readiness needs."""

    async def ping(self) -> bool: ...


@dataclass(frozen=True)
class _DatabaseProbe:
    task: asyncio.Task[tuple[bool, float]]
    deadline: float


class HealthcheckService:
    """Check that PostgreSQL and Redis respond.

    Brokers are registered at runtime and are optional, so they do not gate
    readiness. Both dependencies share one ``timeout_seconds`` request budget.
    """

    def __init__(self, engine: "Engine", timeout_seconds: float = 3.0) -> None:
        args, kwargs = engine.dialect.create_connect_args(engine.url)
        # The dialect's Python adapters are only needed by the application engine.
        kwargs.pop("context", None)
        self._database_connect_parameters = json.dumps((args, kwargs)).encode()
        self._engine = engine
        self._timeout_seconds = timeout_seconds
        self._database_probe: _DatabaseProbe | None = None
        self._database_process: asyncio.subprocess.Process | None = None
        self._stopping = Event()

    async def check(self, redis_client: PingableRedis) -> list[str]:
        """Return user-safe errors for unavailable dependencies; empty means ready."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._timeout_seconds
        checks = {
            asyncio.create_task(self._database_ready(deadline)): "database unavailable",
            asyncio.create_task(self._redis_ready(redis_client)): "redis unavailable",
        }
        try:
            done, _ = await asyncio.wait(checks, timeout=max(0, deadline - loop.time()))
            return [
                error for task, error in checks.items() if task not in done or not task.result()
            ]
        finally:
            # These belong to this request. The database waiter shields the shared refresh.
            for task in checks:
                if not task.done():
                    task.cancel()

    async def close(self) -> None:
        """Stop accepting database probes and clean up any active checkout or child."""
        self._stopping.set()
        probe = self._database_probe
        if probe is not None and not probe.task.done():
            if self._database_process is not None:
                self._kill(self._database_process)
            await asyncio.shield(probe.task)

    async def _database_ready(self, deadline: float) -> bool:
        if self._stopping.is_set():
            return False
        loop = asyncio.get_running_loop()
        probe = self._database_probe
        if probe is not None and probe.task.done():
            ready, expires_at = probe.task.result()
            if loop.time() < expires_at:
                return ready
            probe = None
        if probe is None:
            probe = _DatabaseProbe(asyncio.create_task(self._refresh_database(deadline)), deadline)
            self._database_probe = probe
        wait_until = min(deadline, probe.deadline)
        if loop.time() >= wait_until:
            return False
        try:
            async with asyncio.timeout_at(wait_until):
                ready, _ = await asyncio.shield(probe.task)
                return ready
        except TimeoutError:
            return False

    async def _refresh_database(self, deadline: float) -> tuple[bool, float]:
        loop = asyncio.get_running_loop()
        worker_deadline = monotonic() + (deadline - loop.time())
        ready = await asyncio.to_thread(
            probe_idle_connection, self._engine, worker_deadline, self._stopping
        )
        if ready is None:
            ready = await self._probe_database(deadline)
        finished = loop.time()
        # A timed-out refresh is unavailable from the deadline, even during cleanup.
        return (
            ready and finished < deadline and not self._stopping.is_set(),
            min(finished, deadline) + _DATABASE_CACHE_SECONDS,
        )

    async def _probe_database(self, deadline: float) -> bool:
        loop = asyncio.get_running_loop()
        try:
            if self._stopping.is_set() or loop.time() >= deadline:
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
                if self._stopping.is_set():
                    return False
                if loop.time() >= deadline:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    await process.communicate(self._database_connect_parameters)
                if self._stopping.is_set():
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
            return await redis_client.ping()
        except (RedisError, OSError):
            _log.warning("Readiness: redis check failed", exc_info=True)
            return False
