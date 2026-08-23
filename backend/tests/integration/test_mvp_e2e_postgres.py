"""MVP path from provider payloads through a paper dashboard contract."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from pumpfun_intelligence.analytics.service import DashboardAnalyticsService
from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import (
    IngestionCoverage,
    ModelArtifact,
    PaperDecision,
    PaperFill,
    PaperPosition,
    TokenEvent,
    TrainingDataset,
    TrainingDatasetRow,
    TrainingRun,
)
from pumpfun_intelligence.db.repository import EventRepository
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import normalize_pumpportal_event
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.run_schemas import TrainingRunCreateRequest
from pumpfun_intelligence.experiments.service import TrainingRunService
from pumpfun_intelligence.ingestion.coverage import (
    PUMPPORTAL_LIFECYCLE_STREAM,
    PUMPPORTAL_SOURCE,
)
from pumpfun_intelligence.paper.api_schemas import (
    PaperRunCreateRequest,
    StrategyCreateRequest,
)
from pumpfun_intelligence.paper.contracts import PaperStrategySpec
from pumpfun_intelligence.paper.deployment_service import PaperDeploymentService
from pumpfun_intelligence.paper.repository import StrategyRepository
from pumpfun_intelligence.paper.service import StrategyService
from pumpfun_intelligence.workers.paper import PaperWorker
from pumpfun_intelligence.workers.training import TrainingWorker

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)

BASE_HISTORICAL_START = datetime(2026, 7, 1, tzinfo=timezone.utc)


async def _store(database: Database, payload: dict, observed_at: datetime):
    event = normalize_pumpportal_event(payload, received_at=observed_at)
    async with database.sessions() as session:
        return await EventRepository(session).add(event)


async def _next_historical_start(database: Database) -> datetime:
    """Place this fixture after existing evidence so repeated runs stay isolated."""
    async with database.sessions() as session:
        latest = await session.scalar(select(func.max(TokenEvent.received_at)))
    if latest is None:
        return BASE_HISTORICAL_START
    return max(BASE_HISTORICAL_START, latest + timedelta(days=1))


async def _seed_historical_provider_fixture(
    database: Database,
    nonce: str,
    historical_start: datetime,
    data_cutoff: datetime,
) -> int:
    first_launch_id = 0
    for index in range(10):
        mint = f"e2e-history-{nonce}-{index}"
        launch_at = historical_start + timedelta(minutes=index * 10)
        launch = await _store(
            database,
            {
                "txType": "create",
                "mint": mint,
                "traderPublicKey": f"creator-{nonce}-{index}",
                "name": f"E2E token {index}",
                "symbol": f"E{index}",
                "uri": f"ipfs://{mint}",
                "marketCapSol": "30",
                "signature": f"launch-{mint}",
                "timestamp": int(launch_at.timestamp()),
            },
            launch_at,
        )
        first_launch_id = first_launch_id or launch.id
        # A replay must resolve to the same durable provider event.
        replay = await _store(database, launch.raw_payload, launch_at)
        assert replay.id == launch.id

        positive = index % 2 == 0
        trade_at = launch_at + timedelta(seconds=2)
        await _store(
            database,
            {
                "txType": "buy" if positive else "sell",
                "mint": mint,
                "traderPublicKey": f"wallet-{nonce}-{index}",
                "tokenAmount": "1000",
                "solAmount": "5" if positive else "0.1",
                "marketCapSol": "45" if positive else "20",
                "signature": f"trade-{mint}",
                "timestamp": int(trade_at.timestamp()),
            },
            trade_at,
        )
        if positive:
            migration_at = launch_at + timedelta(minutes=10)
            await _store(
                database,
                {
                    "txType": "migration",
                    "mint": mint,
                    "pool": f"pool-{mint}",
                    "signature": f"migration-{mint}",
                    "timestamp": int(migration_at.timestamp()),
                },
                migration_at,
            )

    async with database.sessions() as session:
        session.add(
            IngestionCoverage(
                source=PUMPPORTAL_SOURCE,
                stream=PUMPPORTAL_LIFECYCLE_STREAM,
                connected_at=historical_start - timedelta(minutes=1),
                last_heartbeat_at=data_cutoff,
                disconnected_at=data_cutoff,
                end_reason="integration_fixture",
            )
        )
        await session.commit()
    return first_launch_id


def _training_request(
    historical_start: datetime, historical_end: datetime
) -> TrainingRunCreateRequest:
    return TrainingRunCreateRequest.model_validate(
        {
            "client_request_id": str(uuid4()),
            "spec": {
                "name": "MVP end-to-end",
                "dataset": {
                    "training_start": historical_start.isoformat(),
                    "training_end": historical_end.isoformat(),
                    "observation_horizon_seconds": 5,
                    "minimum_completeness": 0,
                },
                "features": ["trade_count", "net_sol_flow"],
                "model": {
                    "family": "logistic_regression",
                    "class_weighting": "balanced",
                    "hyperparameters": {
                        "epochs": 80,
                        "learning_rate": 0.2,
                        "l2": 0.01,
                    },
                },
                "evaluation": {
                    "validation_fraction": 0.2,
                    "test_fraction": 0.2,
                    "decision_threshold": 0.5,
                },
            },
        }
    )


def _strategy(artifact_id) -> PaperStrategySpec:
    return PaperStrategySpec.model_validate(
        {
            "name": "E2E permissive strategy",
            "model_artifact_id": str(artifact_id),
            "prediction": {"score_threshold": "0.000000000001"},
            "sizing": {"notional_sol": "0.1"},
            "exit": {
                "hard_loss_fraction": "0.3",
                "take_profit_levels": [
                    {
                        "price_multiple": "1.5",
                        "fraction_of_initial_quantity": "0.4",
                    }
                ],
                "trailing_drawdown_fraction": "0.2",
                "max_hold_seconds": 3600,
            },
            "portfolio_risk": {
                "max_open_positions": 2,
                "max_gross_exposure_sol": "1",
                "max_daily_loss_sol": "0.5",
                "minimum_cash_reserve_sol": "0.1",
            },
            "execution": {
                "fee_bps": "0",
                "slippage_bps": "0",
                "priority_fee_sol": "0",
                "latency_seconds": 0,
            },
        }
    )


async def test_provider_to_training_to_forward_paper_dashboard_contract() -> None:
    assert TEST_DATABASE_URL is not None
    settings = Settings(
        app_env="test",
        database_url=TEST_DATABASE_URL,
        model_code_version="e2e-test",
        paper_quote_wait_seconds=0,
    )
    database = Database(settings)
    nonce = uuid4().hex
    try:
        historical_start = await _next_historical_start(database)
        historical_end = historical_start + timedelta(hours=2)
        data_cutoff = historical_start + timedelta(days=1)
        first_launch_id = await _seed_historical_provider_fixture(
            database,
            nonce,
            historical_start,
            data_cutoff,
        )
        async with database.sessions() as session:
            created = await TrainingRunService(
                TrainingRunRepository(session),
                clock=lambda: data_cutoff,
            ).create(
                _training_request(historical_start, historical_end),
                actor="integration:e2e",
            )
        worker = TrainingWorker(database, settings, worker_id="training:e2e")
        for _ in range(10):
            async with database.sessions() as session:
                run = await session.get(TrainingRun, created.run.id)
                if run is not None and run.status == "succeeded":
                    break
            assert await worker.run_once() is True
        async with database.sessions() as session:
            run = await session.get(TrainingRun, created.run.id)
            assert run is not None and run.status == "succeeded"
            dataset = await session.scalar(
                select(TrainingDataset).where(TrainingDataset.training_run_id == run.id)
            )
            assert dataset is not None
            assert dataset.included_count == 10
            assert dataset.positive_count == dataset.negative_count == 5
            row = await session.scalar(
                select(TrainingDatasetRow)
                .where(TrainingDatasetRow.training_dataset_id == dataset.id)
                .order_by(TrainingDatasetRow.id)
                .limit(1)
            )
            assert row is not None and row.launch_event_id >= first_launch_id
            assert set(row.feature_values) == {"trade_count", "net_sol_flow"}
            artifact = await session.scalar(
                select(ModelArtifact).where(ModelArtifact.training_run_id == run.id)
            )
            assert artifact is not None and artifact.finalized_at is not None

        async with database.sessions() as session:
            version = await StrategyService(StrategyRepository(session)).create(
                StrategyCreateRequest(
                    client_request_id=uuid4(),
                    spec=_strategy(artifact.id),
                )
            )
        async with database.sessions() as session:
            deployment = PaperDeploymentService(session)
            draft = await deployment.create(
                PaperRunCreateRequest(
                    client_request_id=uuid4(),
                    name="E2E forward paper",
                    strategy_version_id=version.version.id,
                    initial_cash_sol=Decimal("2"),
                ),
                actor="integration:e2e",
            )
            active = await deployment.activate(draft.run.id, actor="integration:e2e")

        launch_at = active.activated_at + timedelta(milliseconds=10)
        forward_mint = f"e2e-forward-{nonce}"
        await _store(
            database,
            {
                "txType": "create",
                "mint": forward_mint,
                "traderPublicKey": f"forward-creator-{nonce}",
                "name": "Forward candidate",
                "symbol": "FWD",
                "uri": f"ipfs://{forward_mint}",
                "marketCapSol": "30",
                "signature": f"launch-{forward_mint}",
                "timestamp": int(launch_at.timestamp()),
            },
            launch_at,
        )
        quote_at = launch_at + timedelta(seconds=5)
        await _store(
            database,
            {
                "txType": "buy",
                "mint": forward_mint,
                "traderPublicKey": f"forward-wallet-{nonce}",
                "tokenAmount": "1000",
                "solAmount": "5",
                "marketCapSol": "45",
                "signature": f"trade-{forward_mint}",
                "timestamp": int(quote_at.timestamp()),
            },
            quote_at,
        )
        async with database.sessions() as session:
            session.add(
                IngestionCoverage(
                    source=PUMPPORTAL_SOURCE,
                    stream=PUMPPORTAL_LIFECYCLE_STREAM,
                    connected_at=active.activated_at,
                    last_heartbeat_at=datetime.now(timezone.utc),
                )
            )
            await session.commit()

        await asyncio.sleep(5.2)
        paper_worker = PaperWorker(database, settings, worker_id="paper:e2e")
        decision = None
        for _ in range(20):
            await paper_worker.run_once()
            async with database.sessions() as session:
                decision = await session.scalar(
                    select(PaperDecision).where(PaperDecision.paper_run_id == active.id)
                )
            if decision is not None:
                break
        assert decision is not None
        assert decision.decision == "entered"
        assert decision.rejection_reasons == []

        async with database.sessions() as session:
            position = await session.scalar(
                select(PaperPosition).where(PaperPosition.paper_run_id == active.id)
            )
            assert position is not None and position.status == "open"
            fill = await session.scalar(
                select(PaperFill).where(PaperFill.paper_position_id == position.id)
            )
            assert fill is not None and fill.source_event_id == decision.quote_event_id
            analytics = DashboardAnalyticsService(session)
            outcomes = await analytics.paper_outcomes(active.id)
            drilldown = await analytics.decision_drilldown(active.id, decision.id)
        assert outcomes.evidence_kind == "forward_paper"
        assert outcomes.summary["entries"] == 1
        assert outcomes.summary["open_positions"] == 1
        assert outcomes.equity_curve
        assert drilldown.decision["decision_hash"] == decision.decision_hash
        assert len(drilldown.fills) == 1
    finally:
        await database.close()
