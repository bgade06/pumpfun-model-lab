"""PostgreSQL acceptance checks for immutable strategies and reconciled paper ledgers."""

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pumpfun_intelligence.db.models import (
    PaperCashLedgerEntry,
    PaperFill,
    PaperFillCost,
    PaperOrder,
    PaperPosition,
    StrategyVersion,
    TokenEvent,
)
from pumpfun_intelligence.experiments.fingerprint import fingerprint_json
from pumpfun_intelligence.paper.api_schemas import (
    StrategyCreateRequest,
    StrategyVersionCreateRequest,
)
from pumpfun_intelligence.paper.contracts import PaperStrategySpec
from pumpfun_intelligence.paper.execution import (
    ExecutionCosts,
    ExitPolicy,
    IndicativeQuote,
    TakeProfitLevel,
)
from pumpfun_intelligence.paper.ledger_service import (
    PaperLedgerIdempotencyConflictError,
    PaperLedgerService,
)
from pumpfun_intelligence.paper.repository import StrategyRepository
from pumpfun_intelligence.paper.service import StrategyService
from tests.integration.test_training_artifact_postgres import (
    _persist_artifact_fixture,
)

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)


def _strategy_spec(artifact_id, *, name: str, threshold: str = "0.6") -> PaperStrategySpec:
    return PaperStrategySpec.model_validate(
        {
            "name": name,
            "model_artifact_id": str(artifact_id),
            "prediction": {"score_threshold": threshold},
            "sizing": {"notional_sol": "1"},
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
                "max_open_positions": 5,
                "max_gross_exposure_sol": "5",
                "max_daily_loss_sol": "2",
                "minimum_cash_reserve_sol": "0",
            },
            "execution": {
                "fee_bps": "25",
                "slippage_bps": "100",
                "priority_fee_sol": "0.001",
            },
        }
    )


async def _quote_event(session, *, mint: str, observed_at: datetime, nonce: str) -> TokenEvent:
    event = TokenEvent(
        mint=mint,
        event_type="price_snapshot",
        market_cap_sol=Decimal("1000000000"),
        source="paper_ledger_test",
        event_fingerprint=fingerprint_json({"fixture": "paper_ledger", "nonce": nonce}),
        event_timestamp=observed_at,
        received_at=observed_at,
        raw_payload={"fixture": "paper_ledger"},
    )
    session.add(event)
    await session.commit()
    await session.refresh(event)
    return event


async def test_strategy_versions_and_paper_ledger_reconcile_end_to_end() -> None:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        artifact_id, _predictions = await _persist_artifact_fixture(sessions)
        nonce = str(uuid4())
        mint = f"paper-ledger-{nonce}"
        start = datetime.now(timezone.utc) + timedelta(seconds=1)

        async with sessions() as session:
            strategy_service = StrategyService(StrategyRepository(session))
            first = await strategy_service.create(
                StrategyCreateRequest(
                    client_request_id=uuid4(),
                    spec=_strategy_spec(artifact_id, name=f"strategy-a-{nonce}"),
                )
            )
            second = await strategy_service.create(
                StrategyCreateRequest(
                    client_request_id=uuid4(),
                    spec=_strategy_spec(artifact_id, name=f"strategy-b-{nonce}"),
                )
            )
            newer = await strategy_service.create_version(
                first.strategy.id,
                StrategyVersionCreateRequest(
                    client_request_id=uuid4(),
                    spec=_strategy_spec(
                        artifact_id,
                        name=first.strategy.name,
                        threshold="0.7",
                    ),
                ),
            )
            assert newer.version.version == 2

        async with sessions() as session:
            ledger = PaperLedgerService(session)
            run_a = await ledger.initialize_draft_run(
                client_request_id=uuid4(),
                name=f"paper-a-{nonce}",
                strategy_version_id=first.version.id,
                initial_cash_sol=Decimal("10"),
                created_at=start,
            )
            run_b = await ledger.initialize_draft_run(
                client_request_id=uuid4(),
                name=f"paper-b-{nonce}",
                strategy_version_id=second.version.id,
                initial_cash_sol=Decimal("10"),
                created_at=start,
            )

        async with sessions() as session:
            entry_event = await _quote_event(
                session,
                mint=mint,
                observed_at=start,
                nonce=f"{nonce}-entry",
            )
            take_profit_event = await _quote_event(
                session,
                mint=mint,
                observed_at=start + timedelta(seconds=1),
                nonce=f"{nonce}-tp",
            )
            trailing_event = await _quote_event(
                session,
                mint=mint,
                observed_at=start + timedelta(seconds=2),
                nonce=f"{nonce}-trailing",
            )

        costs = ExecutionCosts(
            slippage_bps=Decimal("100"),
            variable_fee_bps=Decimal("25"),
            fixed_fee_sol=Decimal("0.001"),
        )
        policy = ExitPolicy(
            stop_loss_drawdown_fraction=Decimal("0.3"),
            take_profit_levels=(
                TakeProfitLevel(
                    multiple=Decimal("1.5"),
                    fraction_of_initial_quantity=Decimal("0.4"),
                ),
            ),
            trailing_stop_drawdown_fraction=Decimal("0.2"),
            max_hold=timedelta(hours=1),
        )
        entry_quote = IndicativeQuote(
            mint=mint,
            reference_price_sol=Decimal("1"),
            observed_at=entry_event.received_at,
            source_event_id=entry_event.id,
        )

        async with sessions() as session:
            ledger = PaperLedgerService(session)
            order_a = uuid4()
            position_a = await ledger.execute_entry(
                paper_run_id=run_a.run.id,
                client_order_id=order_a,
                quote=entry_quote,
                notional_sol=Decimal("1"),
                costs=costs,
                occurred_at=start,
                max_quote_age=timedelta(seconds=5),
            )
            replay = await ledger.execute_entry(
                paper_run_id=run_a.run.id,
                client_order_id=order_a,
                quote=entry_quote,
                notional_sol=Decimal("1"),
                costs=costs,
                occurred_at=start,
                max_quote_age=timedelta(seconds=5),
            )
            assert replay.replayed is True
            with pytest.raises(PaperLedgerIdempotencyConflictError):
                await ledger.execute_entry(
                    paper_run_id=run_a.run.id,
                    client_order_id=order_a,
                    quote=entry_quote,
                    notional_sol=Decimal("2"),
                    costs=costs,
                    occurred_at=start,
                    max_quote_age=timedelta(seconds=5),
                )

        async with sessions() as session:
            ledger = PaperLedgerService(session)
            position_b = await ledger.execute_entry(
                paper_run_id=run_b.run.id,
                client_order_id=uuid4(),
                quote=entry_quote,
                notional_sol=Decimal("1"),
                costs=costs,
                occurred_at=start,
                max_quote_age=timedelta(seconds=5),
            )
            assert position_b.position.mint == position_a.position.mint == mint
            assert position_b.position.paper_run_id != position_a.position.paper_run_id
            assert position_a.position.strategy_version_id == first.version.id
            assert position_a.position.strategy_version_id != newer.version.id

        async with sessions() as session:
            ledger = PaperLedgerService(session)
            crossed = await ledger.process_quote(
                paper_run_id=run_a.run.id,
                paper_position_id=position_a.position.id,
                quote=IndicativeQuote(
                    mint=mint,
                    reference_price_sol=Decimal("1.5"),
                    observed_at=take_profit_event.received_at,
                    source_event_id=take_profit_event.id,
                ),
                policy=policy,
                costs=costs,
                occurred_at=take_profit_event.received_at,
                max_quote_age=timedelta(seconds=5),
            )
            assert len(crossed.fills) == 1
            assert crossed.position.remaining_quantity > 0
            assert crossed.position.trailing_armed_at is not None

            closed = await ledger.process_quote(
                paper_run_id=run_a.run.id,
                paper_position_id=position_a.position.id,
                quote=IndicativeQuote(
                    mint=mint,
                    reference_price_sol=Decimal("1.2"),
                    observed_at=trailing_event.received_at,
                    source_event_id=trailing_event.id,
                ),
                policy=policy,
                costs=costs,
                occurred_at=trailing_event.received_at,
                max_quote_age=timedelta(seconds=5),
            )
            assert closed.position.status == "closed"

            snapshot_a = await ledger.record_snapshot(
                paper_run_id=run_a.run.id,
                mark_prices_sol={},
                source_event_id_cutoff=trailing_event.id,
                observed_at=trailing_event.received_at,
            )
            assert snapshot_a.snapshot.equity_sol == (
                snapshot_a.snapshot.cash_balance_sol + snapshot_a.snapshot.gross_exposure_sol
            )
            assert snapshot_a.snapshot.realized_pnl_sol == (
                snapshot_a.reconciliation.realized_pnl_sol
            )

        async with sessions() as session:
            ledger = PaperLedgerService(session)
            snapshot_b = await ledger.record_snapshot(
                paper_run_id=run_b.run.id,
                mark_prices_sol={position_b.position.id: Decimal("1.1")},
                source_event_id_cutoff=trailing_event.id,
                observed_at=trailing_event.received_at,
            )
            assert snapshot_b.snapshot.open_position_count == 1
            assert len(snapshot_b.exposures) == 1

        async with sessions() as session:
            fill_count = await session.scalar(
                select(func.count())
                .select_from(PaperFill)
                .where(PaperFill.paper_run_id == run_a.run.id)
            )
            cost_count = await session.scalar(
                select(func.count())
                .select_from(PaperFillCost)
                .where(PaperFillCost.paper_run_id == run_a.run.id)
            )
            cash = await session.scalar(
                select(func.sum(PaperCashLedgerEntry.amount_sol)).where(
                    PaperCashLedgerEntry.paper_run_id == run_a.run.id
                )
            )
            assert fill_count == 3
            assert cost_count == 3 * fill_count
            assert cash == snapshot_a.snapshot.cash_balance_sol

            fill_id = await session.scalar(
                select(PaperFill.id).where(PaperFill.paper_run_id == run_a.run.id).limit(1)
            )
            with pytest.raises(DBAPIError, match="immutable"):
                await session.execute(
                    update(PaperFill).where(PaperFill.id == fill_id).values(quantity=Decimal("2"))
                )
                await session.commit()
            await session.rollback()

            with pytest.raises(DBAPIError, match="immutable"):
                await session.execute(
                    update(StrategyVersion)
                    .where(StrategyVersion.id == first.version.id)
                    .values(spec_hash="f" * 64)
                )
                await session.commit()
            await session.rollback()

            bad_order = PaperOrder(
                id=uuid4(),
                paper_run_id=run_b.run.id,
                paper_position_id=position_a.position.id,
                strategy_version_id=first.version.id,
                client_order_id=uuid4(),
                side="sell",
                order_type="market",
                reason="manual",
                requested_quantity=Decimal("0.1"),
                submitted_at=trailing_event.received_at,
            )
            session.add(bad_order)
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

            pinned = await session.get(PaperPosition, position_a.position.id)
            assert pinned is not None
            assert pinned.strategy_version_id == first.version.id
    finally:
        await engine.dispose()
