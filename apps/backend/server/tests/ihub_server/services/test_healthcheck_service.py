import asyncio

import sqlalchemy as sa
from redis.exceptions import ConnectionError as RedisConnectionError

from ihub_server.services.healthcheck import HealthcheckService


class FakeRedis:
    def __init__(self, *, error: Exception | None = None, delay_seconds: float = 0) -> None:
        self._error = error
        self._delay_seconds = delay_seconds

    async def ping(self) -> bool:
        await asyncio.sleep(self._delay_seconds)
        if self._error:
            raise self._error
        return True


def _reachable_database() -> sa.Engine:
    return sa.create_engine("sqlite://")


def _unreachable_database(tmp_path) -> sa.Engine:
    return sa.create_engine(f"sqlite:///{tmp_path / 'missing-dir' / 'db.sqlite'}")


def test_ready_when_database_and_redis_respond():
    service = HealthcheckService(_reachable_database())

    assert asyncio.run(service.check(FakeRedis())) == []


def test_reports_unreachable_database(tmp_path):
    service = HealthcheckService(_unreachable_database(tmp_path))

    assert asyncio.run(service.check(FakeRedis())) == ["database unavailable"]


def test_reports_unreachable_redis():
    service = HealthcheckService(_reachable_database())
    redis_client = FakeRedis(error=RedisConnectionError("refused"))

    assert asyncio.run(service.check(redis_client)) == ["redis unavailable"]


def test_reports_redis_that_does_not_answer_in_time():
    service = HealthcheckService(_reachable_database(), timeout_seconds=0.01)

    assert asyncio.run(service.check(FakeRedis(delay_seconds=1))) == ["redis unavailable"]


def test_reports_every_unavailable_dependency(tmp_path):
    service = HealthcheckService(_unreachable_database(tmp_path))
    redis_client = FakeRedis(error=RedisConnectionError("refused"))

    assert asyncio.run(service.check(redis_client)) == [
        "database unavailable",
        "redis unavailable",
    ]
