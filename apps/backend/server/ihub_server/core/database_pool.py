"""Application pool with an idle-only checkout for readiness."""

from contextvars import ContextVar
from typing import TYPE_CHECKING

from sqlalchemy.pool import QueuePool
from sqlalchemy.util.queue import Empty

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.pool import ConnectionPoolEntry, PoolProxiedConnection

_idle_only: ContextVar[QueuePool | None] = ContextVar("readiness_idle_only", default=None)


class _NoIdleConnectionError(Exception):
    pass


class ReadinessQueuePool(QueuePool):
    def connect_idle(self) -> "PoolProxiedConnection | None":
        """Borrow an existing connection without waiting for or opening one."""
        # Pre-ping would perform synchronous I/O before readiness owns the checkout.
        if self._pre_ping:
            return None
        token = _idle_only.set(self)
        try:
            return self.connect()
        except _NoIdleConnectionError:
            return None
        finally:
            _idle_only.reset(token)

    def _do_get(self) -> "ConnectionPoolEntry":
        if _idle_only.get() is not self:
            return super()._do_get()
        try:
            return self._pool.get(False)
        except Empty:
            raise _NoIdleConnectionError from None

    def _should_wrap_creator(
        self, creator: "Callable[..., DBAPIConnection]"
    ) -> "Callable[[ConnectionPoolEntry], DBAPIConnection]":
        create = super()._should_wrap_creator(creator)

        def connect(record: "ConnectionPoolEntry") -> "DBAPIConnection":
            # SQLAlchemy can reconnect an idle entry after invalidation or recycle.
            if _idle_only.get() is self:
                raise _NoIdleConnectionError
            return create(record)

        return connect
