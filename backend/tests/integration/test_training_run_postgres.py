"""PostgreSQL-only checks for concurrency and database-enforced immutability."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pumpfun_intelligence.db.models import TrainingRun, TrainingRunEvent
from pumpfun_intelligence.experiments.domain import TrainingRunStage, TrainingRunStatus
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.run_schemas import TrainingRunCreateRequest
from pumpfun_intelligence.experiments.service import (
    InvalidTrainingRunTransitionError,
    TrainingRunService,
)
from pumpfun_intelligence.workers.repository import TrainingRunLeaseRepository

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)


def _request() -> TrainingRunCreateRequest:
    return TrainingRunCreateRequest.model_validate(
        {
            "client_request_id": str(uuid4()),
            "spec": {
                "name": "postgres integration",
                "dataset": {
                    "training_start": "2026-06-01T00:00:00Z",
                    "training_end": "2026-07-01T00:00:00Z",
                },
            },
        }
    )


async def test_concurrent_idempotency_and_database_invariants() -> None:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    request = _request()
    cutoff = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)

    async def submit():
        async with sessions() as session:
            service = TrainingRunService(
                TrainingRunRepository(session),
                clock=lambda: cutoff,
            )
            return await service.create(request, actor="integration-test")

    first, second = await asyncio.gather(submit(), submit())
    assert {first.replayed, second.replayed} == {False, True}
    run_id = first.run.id
    assert second.run.id == run_id

    async with sessions() as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                update(TrainingRun).where(TrainingRun.id == run_id).values(name="mutated")
            )
            await session.commit()
        await session.rollback()

        event_id = await session.scalar(
            select(TrainingRunEvent.id).where(TrainingRunEvent.training_run_id == run_id)
        )
        with pytest.raises(DBAPIError):
            await session.execute(
                update(TrainingRunEvent)
                .where(TrainingRunEvent.id == event_id)
                .values(message="mutated")
            )
            await session.commit()
        await session.rollback()

    async with sessions() as session:
        claimed = await TrainingRunLeaseRepository(session).claim_next(
            worker_id="integration-test",
            lease_duration=timedelta(minutes=5),
            max_attempts=3,
        )
        assert claimed is not None
        lease = claimed.lease
        service = TrainingRunService(
            TrainingRunRepository(session),
            clock=lambda: cutoff,
        )
        running = await service.advance(
            run_id,
            stage=TrainingRunStage.PREPARING_DATASET,
            progress=0.1,
            message="claimed",
            actor="integration-test",
            lease=lease,
        )
        assert running.status == "running"
        with pytest.raises(InvalidTrainingRunTransitionError):
            await service.change_status(
                run_id,
                target=TrainingRunStatus.SUCCEEDED,
                stage=TrainingRunStage.COMPLETE,
                message="skipped required stages",
                actor="integration-test",
                lease=lease,
            )
        training = await service.advance(
            run_id,
            stage=TrainingRunStage.TRAINING,
            progress=0.4,
            dataset_summary={"included_tokens": 10},
            actor="integration-test",
            lease=lease,
        )
        assert training.stage == "training"

    async with sessions() as session:
        # The database rejects lifecycle skips even when callers bypass the service.
        with pytest.raises(DBAPIError):
            await session.execute(
                update(TrainingRun)
                .where(TrainingRun.id == run_id)
                .values(status="succeeded", stage="complete")
            )
            await session.commit()
        await session.rollback()

    # A new session simulates the API reading the run after a process restart.
    async with sessions() as session:
        persisted = await session.get(TrainingRun, run_id)
        assert persisted is not None
        assert persisted.status == "running"
        assert persisted.stage == "training"
        assert persisted.dataset_summary == {"included_tokens": 10}
        assert persisted.normalized_spec["schema_version"] == "experiment_spec_v1"
        rejected = await session.scalar(
            select(TrainingRunEvent).where(
                TrainingRunEvent.training_run_id == run_id,
                TrainingRunEvent.event_type == "transition_rejected",
            )
        )
        assert rejected is not None
        assert rejected.details["requested_stage"] == "complete"

    async with sessions() as session:
        await TrainingRunService(
            TrainingRunRepository(session),
            clock=lambda: cutoff,
        ).cancel(run_id, reason="integration fixture complete", actor="integration-test")

    await engine.dispose()


async def test_concurrent_cancellation_is_idempotent_and_audited_once() -> None:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    cutoff = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)

    async with sessions() as session:
        service = TrainingRunService(
            TrainingRunRepository(session),
            clock=lambda: cutoff,
        )
        created = await service.create(_request(), actor="integration-test")

    async def cancel():
        async with sessions() as session:
            service = TrainingRunService(
                TrainingRunRepository(session),
                clock=lambda: cutoff,
            )
            return await service.cancel(
                created.run.id,
                reason="concurrent request",
                actor="integration-test",
            )

    first, second = await asyncio.gather(cancel(), cancel())
    assert first.status == second.status == "cancelled"

    async with sessions() as session:
        events = await session.scalars(
            select(TrainingRunEvent).where(
                TrainingRunEvent.training_run_id == created.run.id,
                TrainingRunEvent.event_type == "status_changed",
            )
        )
        assert len(events.all()) == 1

    await engine.dispose()
