"""PostgreSQL checks for singleton leadership and durable process health."""

import os
from datetime import timedelta
from uuid import uuid4

import pytest

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.operations.heartbeat import record_heartbeat
from pumpfun_intelligence.operations.leadership import singleton_role
from pumpfun_intelligence.operations.service import OperationsService

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)


async def test_singleton_leadership_releases_and_heartbeats_are_projected() -> None:
    assert TEST_DATABASE_URL is not None
    settings = Settings(app_env="test", database_url=TEST_DATABASE_URL)
    first_database = Database(settings)
    second_database = Database(settings)
    role = f"integration-{uuid4()}"
    try:
        async with singleton_role(first_database, role) as first:
            assert first.acquired is True
            async with singleton_role(second_database, role) as second:
                assert second.acquired is False
        async with singleton_role(second_database, role) as after_release:
            assert after_release.acquired is True

        instance_id = f"integration:{uuid4()}"
        await record_heartbeat(
            first_database,
            role="api",
            instance_id=instance_id,
            details={"fixture": True},
        )
        async with first_database.sessions() as session:
            status = await OperationsService(session).status(stale_after=timedelta(minutes=1))
        row = next(item for item in status.heartbeats if item.instance_id == instance_id)
        assert row.stale is False
        assert row.details == {"fixture": True}
    finally:
        await first_database.close()
        await second_database.close()
