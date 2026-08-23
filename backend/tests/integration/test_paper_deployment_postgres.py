"""PostgreSQL checks for activation boundaries, lifecycle, and worker fencing."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import PaperRun, PaperRunEvent, TokenEvent
from pumpfun_intelligence.experiments.fingerprint import fingerprint_json
from pumpfun_intelligence.paper.api_schemas import (
    PaperRunCreateRequest,
    StrategyCreateRequest,
)
from pumpfun_intelligence.paper.contracts import PaperStrategySpec
from pumpfun_intelligence.paper.deployment_service import PaperDeploymentService
from pumpfun_intelligence.paper.repository import StrategyRepository
from pumpfun_intelligence.paper.service import StrategyService
from pumpfun_intelligence.workers.paper import PaperWorker
from tests.integration.test_training_artifact_postgres import _persist_artifact_fixture

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)


def _spec(artifact_id, name: str) -> PaperStrategySpec:
    return PaperStrategySpec.model_validate(
        {
            "name": name,
            "model_artifact_id": str(artifact_id),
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
            },
        }
    )


async def _launch(session, nonce: str) -> TokenEvent:
    now = datetime.now(timezone.utc)
    event = TokenEvent(
        mint=f"paper-deployment-{nonce}",
        event_type="new_token",
        source="paper_deployment_test",
        event_fingerprint=fingerprint_json({"paper_deployment": nonce}),
        received_at=now,
        event_timestamp=now,
        raw_payload={"fixture": "paper_deployment"},
    )
    session.add(event)
    await session.commit()
    await session.refresh(event)
    return event


async def test_activation_cutoff_lifecycle_and_audit_are_database_guarded() -> None:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        artifact_id, _predictions = await _persist_artifact_fixture(sessions)
        nonce = str(uuid4())
        async with sessions() as session:
            version = await StrategyService(StrategyRepository(session)).create(
                StrategyCreateRequest(
                    client_request_id=uuid4(),
                    spec=_spec(artifact_id, f"deployment-{nonce}"),
                )
            )
        async with sessions() as session:
            pre_activation = await _launch(session, f"pre-{nonce}")
            service = PaperDeploymentService(session)
            created = await service.create(
                PaperRunCreateRequest(
                    client_request_id=uuid4(),
                    name=f"paper-{nonce}",
                    strategy_version_id=version.version.id,
                    initial_cash_sol=Decimal("2"),
                ),
                actor="test:integration",
            )
            active = await service.activate(
                created.run.id,
                actor="test:integration",
            )
            assert active.activation_event_id_cutoff >= pre_activation.id
            assert active.activated_at is not None

        async with sessions() as session:
            post_activation = await _launch(session, f"post-{nonce}")
            run = await session.get(PaperRun, active.id)
            assert run is not None
            assert post_activation.id > run.activation_event_id_cutoff
            assert post_activation.received_at > run.activated_at

            paused = await PaperDeploymentService(session).pause(
                run.id,
                actor="test:integration",
            )
            assert paused.status == "paused"
            resumed = await PaperDeploymentService(session).resume(
                run.id,
                actor="test:integration",
            )
            assert resumed.status == "active"

        # Other fixtures are fenced so two replicas contend for this exact run.
        now = datetime.now(timezone.utc)
        async with sessions() as session:
            blocked_ids = list(
                (
                    await session.scalars(
                        select(PaperRun.id).where(
                            PaperRun.id != active.id,
                            PaperRun.status.in_(("active", "paused", "stopping")),
                        )
                    )
                ).all()
            )
            if blocked_ids:
                await session.execute(
                    update(PaperRun)
                    .where(PaperRun.id.in_(blocked_ids))
                    .values(
                        worker_id="integration:blocker",
                        heartbeat_at=now,
                        lease_expires_at=now + timedelta(minutes=5),
                    )
                )
                await session.commit()
        database = SimpleNamespace(sessions=sessions)
        worker_a = PaperWorker(
            database,  # type: ignore[arg-type]
            Settings(app_env="test", database_url=TEST_DATABASE_URL),
            worker_id="paper:replica-a",
        )
        worker_b = PaperWorker(
            database,  # type: ignore[arg-type]
            Settings(app_env="test", database_url=TEST_DATABASE_URL),
            worker_id="paper:replica-b",
        )
        lease_a, lease_b = await asyncio.gather(
            worker_a._claim_next(),
            worker_b._claim_next(),
        )
        claims = [lease for lease in (lease_a, lease_b) if lease is not None]
        assert len(claims) == 1 and claims[0].run_id == active.id
        owner = worker_a if lease_a is not None else worker_b
        await owner._release(claims[0])
        if blocked_ids:
            async with sessions() as session:
                await session.execute(
                    update(PaperRun)
                    .where(
                        PaperRun.id.in_(blocked_ids),
                        PaperRun.worker_id == "integration:blocker",
                    )
                    .values(
                        worker_id=None,
                        heartbeat_at=None,
                        lease_expires_at=None,
                    )
                )
                await session.commit()

        async with sessions() as session:
            events = list(
                (
                    await session.scalars(
                        select(PaperRunEvent)
                        .where(PaperRunEvent.paper_run_id == active.id)
                        .order_by(PaperRunEvent.id)
                    )
                ).all()
            )
            assert [event.event_type for event in events] == [
                "created",
                "activated",
                "paused",
                "resumed",
            ]
            with pytest.raises(DBAPIError, match="identity is immutable"):
                await session.execute(
                    update(PaperRun).where(PaperRun.id == active.id).values(name="mutated")
                )
                await session.commit()
            await session.rollback()
    finally:
        await engine.dispose()
