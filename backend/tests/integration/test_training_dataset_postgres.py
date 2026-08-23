"""PostgreSQL checks for causal rebuilds, concurrency, and final immutability."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pumpfun_intelligence.db.models import (
    TokenEvent,
    TrainingDataset,
    TrainingDatasetRow,
    TrainingRun,
)
from pumpfun_intelligence.db.repository import EventRepository
from pumpfun_intelligence.events import EventType, NormalizedEvent, TradeSide
from pumpfun_intelligence.experiments.dataset import DatasetBuilder
from pumpfun_intelligence.experiments.dataset_repository import TrainingDatasetRepository
from pumpfun_intelligence.experiments.dataset_service import DatasetBuildService
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.run_schemas import TrainingRunCreateRequest
from pumpfun_intelligence.experiments.service import TrainingRunService
from pumpfun_intelligence.ingestion.coverage import CoverageRepository
from pumpfun_intelligence.workers.repository import TrainingRunLeaseRepository

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)

BASE_COHORT_START = datetime(2026, 7, 10, tzinfo=timezone.utc)


def _request(cohort_start: datetime) -> TrainingRunCreateRequest:
    return TrainingRunCreateRequest.model_validate(
        {
            "client_request_id": str(uuid4()),
            "spec": {
                "name": "causal postgres dataset",
                "dataset": {
                    "training_start": cohort_start.isoformat(),
                    "training_end": (cohort_start + timedelta(hours=2)).isoformat(),
                    "observation_horizon_seconds": 60,
                    "minimum_completeness": 0.8,
                },
            },
        }
    )


async def _next_cohort_start(sessions) -> datetime:
    """Choose a window beyond prior append-only integration fixtures."""

    async with sessions() as session:
        latest = await session.scalar(select(func.max(TokenEvent.received_at)))
    return max(BASE_COHORT_START, (latest or BASE_COHORT_START) + timedelta(days=1))


async def _seed_events(sessions, cohort_start: datetime) -> list[str]:
    mints = [f"dataset-integration-{uuid4()}" for _ in range(10)]
    async with sessions() as session:
        repository = EventRepository(session)
        for index, mint in enumerate(mints):
            launched_at = cohort_start + timedelta(minutes=index)
            await repository.add(
                NormalizedEvent(
                    event_type=EventType.NEW_TOKEN,
                    source="pumpportal",
                    received_at=launched_at,
                    chain_timestamp=launched_at - timedelta(seconds=1),
                    mint=mint,
                    creator_wallet=f"creator-{mint}",
                    name=f"Token {index}",
                    symbol=f"T{index}",
                    metadata_uri=f"ipfs://{mint}",
                    market_cap_sol=Decimal("30"),
                    tx_signature=f"launch-{mint}",
                    raw_payload={"mint": mint},
                )
            )
            await repository.add(
                NormalizedEvent(
                    event_type=EventType.TRADE,
                    source="pumpportal",
                    received_at=launched_at + timedelta(seconds=20),
                    chain_timestamp=launched_at + timedelta(seconds=19),
                    mint=mint,
                    wallet=f"buyer-{mint}",
                    side=TradeSide.BUY,
                    token_amount=Decimal("100"),
                    sol_amount=Decimal("1"),
                    market_cap_sol=Decimal("40"),
                    bonding_curve_progress=Decimal("0.2"),
                    tx_signature=f"trade-{mint}",
                    raw_payload={},
                )
            )
            migration_delay = timedelta(hours=2 if index % 2 == 0 else 7)
            await repository.add(
                NormalizedEvent(
                    event_type=EventType.MIGRATION,
                    source="pumpportal",
                    received_at=launched_at + migration_delay + timedelta(seconds=1),
                    chain_timestamp=launched_at + migration_delay,
                    mint=mint,
                    tx_signature=f"migration-{mint}",
                    raw_payload={"mint": mint},
                )
            )
        first_launch = cohort_start
        await repository.add(
            NormalizedEvent(
                event_type=EventType.TRADE,
                source="pumpportal",
                received_at=first_launch + timedelta(seconds=90),
                chain_timestamp=first_launch + timedelta(seconds=30),
                mint=mints[0],
                wallet="late-buyer",
                side=TradeSide.BUY,
                token_amount=Decimal("100"),
                sol_amount=Decimal("2"),
                market_cap_sol=Decimal("45"),
                bonding_curve_progress=Decimal("0.3"),
                tx_signature=f"late-trade-{mints[0]}",
                raw_payload={},
            )
        )
    return mints


async def test_concurrent_build_is_reproducible_and_finalized_rows_are_immutable() -> None:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    cohort_start = await _next_cohort_start(sessions)
    data_cutoff = cohort_start + timedelta(days=1)
    mints = await _seed_events(sessions, cohort_start)

    async with sessions() as session:
        coverage = CoverageRepository(session)
        coverage_id = await coverage.start(
            source="pumpportal",
            stream="launches_migrations",
            at=cohort_start - timedelta(minutes=1),
        )
        await coverage.finish(
            coverage_id,
            at=cohort_start + timedelta(hours=8),
            reason="fixture_complete",
        )
        run_service = TrainingRunService(
            TrainingRunRepository(session),
            clock=lambda: data_cutoff,
        )
        created = await run_service.create(
            _request(cohort_start),
            actor="integration-test",
        )
        run_id = created.run.id
        assert any(
            item["end_reason"] == "fixture_complete"
            for item in created.run.source_coverage_manifest
        )

    async with sessions() as session:
        claimed = await TrainingRunLeaseRepository(session).claim_next(
            worker_id="integration-test",
            lease_duration=timedelta(minutes=5),
            max_attempts=3,
        )
        assert claimed is not None
        lease = claimed.lease

    async def build():
        async with sessions() as session:
            run_repository = TrainingRunRepository(session)
            return await DatasetBuildService(
                run_repository,
                TrainingDatasetRepository(session),
                lifecycle=TrainingRunService(
                    run_repository,
                    clock=lambda: data_cutoff,
                ),
            ).build(run_id, lease=lease, actor="integration-test")

    first, second = await asyncio.gather(build(), build())
    assert {first.replayed, second.replayed} == {False, True}
    assert first.dataset.id == second.dataset.id

    async with sessions() as session:
        run = await session.get(TrainingRun, run_id)
        assert run is not None
        assert run.stage == "training"
        dataset = await TrainingDatasetRepository(session).get_by_run(run_id)
        assert dataset is not None
        assert dataset.finalized_at is not None
        assert dataset.included_count == 10
        assert dataset.positive_count == dataset.negative_count == 5
        rows = await TrainingDatasetRepository(session).list_rows(dataset.id)
        assert len(rows) == 10
        assert rows[0].mint == mints[0]
        assert rows[0].feature_values["trade_count"] == 1

    async with sessions() as session:
        await EventRepository(session).add(
            NormalizedEvent(
                event_type=EventType.TRADE,
                source="historical_backfill",
                received_at=cohort_start + timedelta(seconds=25),
                chain_timestamp=cohort_start + timedelta(seconds=24),
                mint=mints[0],
                wallet="post-snapshot-buyer",
                side=TradeSide.BUY,
                token_amount=Decimal("50"),
                sol_amount=Decimal("3"),
                tx_signature=f"post-snapshot-{mints[0]}",
                raw_payload={},
            )
        )
        run = await session.get(TrainingRun, run_id)
        rebuilt = await DatasetBuilder(session).prepare(run)
        assert rebuilt.fingerprint == first.dataset.fingerprint

    async with sessions() as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                update(TrainingDataset)
                .where(TrainingDataset.id == first.dataset.id)
                .values(fingerprint="f" * 64)
            )
            await session.commit()
        await session.rollback()

        row = await session.scalar(
            select(TrainingDatasetRow).where(
                TrainingDatasetRow.training_dataset_id == first.dataset.id
            )
        )
        assert row is not None
        late_values = {
            column.name: getattr(row, column.name)
            for column in TrainingDatasetRow.__table__.columns
            if column.name != "id"
        }
        late_values["mint"] = f"late-{uuid4()}"
        with pytest.raises(DBAPIError):
            await session.execute(insert(TrainingDatasetRow).values(**late_values))
            await session.commit()
        await session.rollback()

        event_id = await session.scalar(select(TokenEvent.id).where(TokenEvent.mint == mints[0]))
        with pytest.raises(DBAPIError):
            await session.execute(
                update(TokenEvent)
                .where(TokenEvent.id == event_id)
                .values(raw_payload={"mutated": True})
            )
            await session.commit()
        await session.rollback()

    async with sessions() as session:
        await TrainingRunService(
            TrainingRunRepository(session),
            clock=lambda: data_cutoff,
        ).cancel(run_id, reason="integration fixture complete", actor="integration-test")

    await engine.dispose()
