"""Transactional adapter between pure paper execution and the PostgreSQL ledger."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4, uuid5

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    PaperAccount,
    PaperCashLedgerEntry,
    PaperEquitySnapshot,
    PaperFill,
    PaperFillCost,
    PaperOrder,
    PaperPosition,
    PaperPositionExposureSnapshot,
    PaperRun,
    StrategyVersion,
)
from pumpfun_intelligence.paper.execution import (
    ExecutionCosts,
    ExitExecution,
    ExitPolicy,
    IndicativeQuote,
    process_exit_quote,
)
from pumpfun_intelligence.paper.execution import (
    execute_entry as calculate_entry,
)
from pumpfun_intelligence.paper.ledger import (
    CashEntryKind,
    CashLedgerEntry,
    Fill,
    PortfolioSnapshot,
    PositionState,
    Side,
    apply_sell_fill,
    ledger_decimal,
    position_from_buy_fill,
    reconcile_portfolio,
)

PAPER_RUN_SCHEMA_VERSION = "paper_run_v1"


class PaperLedgerPersistenceError(RuntimeError):
    pass


class PaperRunNotFoundError(PaperLedgerPersistenceError):
    pass


class PaperPositionNotFoundError(PaperLedgerPersistenceError):
    pass


class PaperLedgerIdempotencyConflictError(PaperLedgerPersistenceError):
    pass


class InsufficientPaperCashError(PaperLedgerPersistenceError):
    pass


@dataclass(frozen=True)
class DraftPaperRunResult:
    run: PaperRun
    account: PaperAccount
    replayed: bool


@dataclass(frozen=True)
class PaperExecutionWriteResult:
    position: PaperPosition
    fills: tuple[PaperFill, ...]
    replayed: bool


@dataclass(frozen=True)
class PaperSnapshotWriteResult:
    snapshot: PaperEquitySnapshot
    exposures: tuple[PaperPositionExposureSnapshot, ...]
    reconciliation: PortfolioSnapshot


class PaperLedgerService:
    """Own atomic writes and prove cached position state against append-only evidence."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def initialize_draft_run(
        self,
        *,
        client_request_id: UUID,
        name: str,
        strategy_version_id: UUID,
        initial_cash_sol: Decimal,
        workspace_id: UUID = DEFAULT_WORKSPACE_ID,
        created_at: datetime | None = None,
    ) -> DraftPaperRunResult:
        """Create the Step 6 ledger shell; Step 7 owns public promotion and activation."""
        now = created_at or datetime.now(timezone.utc)
        cash = ledger_decimal(initial_cash_sol, field="initial_cash_sol")
        if cash <= 0:
            raise PaperLedgerPersistenceError("initial paper cash must be positive")
        normalized_name = " ".join(name.split())
        if not normalized_name or len(normalized_name) > 120:
            raise PaperLedgerPersistenceError("paper run name must contain 1 to 120 characters")

        existing = await self._draft_by_request(client_request_id, workspace_id=workspace_id)
        if existing is not None:
            return self._draft_replay(
                existing,
                name=normalized_name,
                strategy_version_id=strategy_version_id,
                initial_cash_sol=cash,
            )
        strategy_version = await self.session.scalar(
            select(StrategyVersion).where(
                StrategyVersion.id == strategy_version_id,
                StrategyVersion.workspace_id == workspace_id,
            )
        )
        if strategy_version is None:
            raise PaperRunNotFoundError(f"strategy version {strategy_version_id} not found")

        run = PaperRun(
            id=uuid4(),
            workspace_id=workspace_id,
            client_request_id=client_request_id,
            name=normalized_name,
            strategy_id=strategy_version.strategy_id,
            strategy_version_id=strategy_version.id,
            model_artifact_id=strategy_version.model_artifact_id,
            run_schema_version=PAPER_RUN_SCHEMA_VERSION,
            status="draft",
            created_at=now,
        )
        account = PaperAccount(
            id=uuid4(),
            paper_run_id=run.id,
            base_currency="SOL",
            initial_cash_sol=cash,
            created_at=now,
        )
        initial_entry = PaperCashLedgerEntry(
            paper_run_id=run.id,
            paper_account_id=account.id,
            paper_fill_id=None,
            entry_key="initial_deposit",
            entry_type="initial_deposit",
            amount_sol=cash,
            occurred_at=now,
            created_at=now,
        )
        self.session.add(run)
        try:
            await self.session.flush()
            self.session.add(account)
            await self.session.flush()
            self.session.add(initial_entry)
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raced = await self._draft_by_request(
                client_request_id,
                workspace_id=workspace_id,
            )
            if raced is None:
                raise
            return self._draft_replay(
                raced,
                name=normalized_name,
                strategy_version_id=strategy_version_id,
                initial_cash_sol=cash,
            )
        await self.session.refresh(run)
        await self.session.refresh(account)
        return DraftPaperRunResult(run, account, replayed=False)

    async def execute_entry(
        self,
        *,
        paper_run_id: UUID,
        client_order_id: UUID,
        quote: IndicativeQuote,
        notional_sol: Decimal,
        costs: ExecutionCosts,
        occurred_at: datetime,
        max_quote_age: timedelta,
        commit: bool = True,
    ) -> PaperExecutionWriteResult:
        account, run = await self._lock_account_and_run(paper_run_id)
        existing = await self._execution_by_client_order(paper_run_id, client_order_id)
        if existing is not None:
            await self._assert_entry_replay(
                existing,
                run=run,
                quote=quote,
                notional_sol=notional_sol,
                costs=costs,
                occurred_at=occurred_at,
                max_quote_age=max_quote_age,
            )
            return PaperExecutionWriteResult(existing[0], (existing[1],), replayed=True)

        position_id = uuid4()
        execution = calculate_entry(
            paper_run_id=str(run.id),
            position_id=str(position_id),
            strategy_version_id=str(run.strategy_version_id),
            notional_sol=notional_sol,
            quote=quote,
            costs=costs,
            occurred_at=occurred_at,
            max_quote_age=max_quote_age,
        )
        cash_balance = await self._cash_balance(account.id)
        if (
            ledger_decimal(
                cash_balance + execution.fill.cash_delta_sol,
                field="cash_balance_sol",
            )
            < 0
        ):
            raise InsufficientPaperCashError("entry costs exceed available paper cash")

        position = self._new_position(run, execution.position)
        self.session.add(position)
        await self.session.flush()
        order, fill = self._execution_rows(
            run=run,
            account=account,
            position=position,
            client_order_id=client_order_id,
            fill=execution.fill,
            requested_notional_sol=ledger_decimal(
                notional_sol,
                field="requested_notional_sol",
            ),
        )
        self.session.add(order)
        await self.session.flush()
        self.session.add(fill)
        await self.session.flush()
        self._add_costs_and_cash(account, fill, execution.fill, costs)
        if not commit:
            # The deployment worker appends its decision in this transaction.
            await self.session.flush()
            return PaperExecutionWriteResult(position, (fill,), replayed=False)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raced = await self._execution_by_client_order(paper_run_id, client_order_id)
            if raced is None:
                raise
            await self._assert_entry_replay(
                raced,
                run=run,
                quote=quote,
                notional_sol=notional_sol,
                costs=costs,
                occurred_at=occurred_at,
                max_quote_age=max_quote_age,
            )
            return PaperExecutionWriteResult(raced[0], (raced[1],), replayed=True)
        await self.session.refresh(position)
        await self.session.refresh(fill)
        return PaperExecutionWriteResult(position, (fill,), replayed=False)

    async def process_quote(
        self,
        *,
        paper_run_id: UUID,
        paper_position_id: UUID,
        quote: IndicativeQuote,
        policy: ExitPolicy,
        costs: ExecutionCosts,
        occurred_at: datetime,
        max_quote_age: timedelta,
    ) -> PaperExecutionWriteResult:
        account, run = await self._lock_account_and_run(paper_run_id)
        position = await self.session.scalar(
            select(PaperPosition)
            .where(
                PaperPosition.id == paper_position_id,
                PaperPosition.paper_run_id == paper_run_id,
            )
            .with_for_update()
        )
        if position is None:
            raise PaperPositionNotFoundError(str(paper_position_id))
        if (
            quote.observed_at == position.last_quote_observed_at
            and quote.source_event_id == position.last_source_event_id
        ):
            return PaperExecutionWriteResult(position, (), replayed=True)

        state = await self._rebuild_position(position)
        execution = process_exit_quote(
            state,
            quote=quote,
            policy=policy,
            costs=costs,
            occurred_at=occurred_at,
            max_quote_age=max_quote_age,
        )
        persisted_fills: list[PaperFill] = []
        for domain_fill in execution.fills:
            client_order_id = self._exit_order_id(position.id, domain_fill)
            existing = await self._execution_by_client_order(
                paper_run_id,
                client_order_id,
            )
            if existing is not None:
                raise PaperLedgerIdempotencyConflictError("partially persisted exit quote detected")
            order, fill = self._execution_rows(
                run=run,
                account=account,
                position=position,
                client_order_id=client_order_id,
                fill=domain_fill,
                requested_quantity=domain_fill.quantity,
            )
            self.session.add(order)
            await self.session.flush()
            self.session.add(fill)
            await self.session.flush()
            self._add_costs_and_cash(account, fill, domain_fill, costs)
            persisted_fills.append(fill)

        self._apply_position_projection(position, execution)
        await self.session.commit()
        await self.session.refresh(position)
        for fill in persisted_fills:
            await self.session.refresh(fill)
        return PaperExecutionWriteResult(
            position,
            tuple(persisted_fills),
            replayed=False,
        )

    async def record_snapshot(
        self,
        *,
        paper_run_id: UUID,
        mark_prices_sol: Mapping[UUID, Decimal],
        source_event_id_cutoff: int,
        observed_at: datetime,
    ) -> PaperSnapshotWriteResult:
        if isinstance(source_event_id_cutoff, bool) or source_event_id_cutoff < 0:
            raise PaperLedgerPersistenceError("source event cutoff must be nonnegative")
        account, _run = await self._lock_account_and_run(paper_run_id)
        rows = list(
            (
                await self.session.scalars(
                    select(PaperPosition)
                    .where(PaperPosition.paper_run_id == paper_run_id)
                    .order_by(PaperPosition.opened_at, PaperPosition.id)
                )
            ).all()
        )
        states = [await self._rebuild_position(row) for row in rows]
        cash_entries = await self._domain_cash_entries(account.id)
        marks = {str(position_id): value for position_id, value in mark_prices_sol.items()}
        reconciliation = reconcile_portfolio(
            paper_run_id=str(paper_run_id),
            entries=cash_entries,
            positions=states,
            mark_prices_sol=marks,
            observed_at=observed_at,
        )
        latest_sequence = await self.session.scalar(
            select(func.max(PaperEquitySnapshot.sequence)).where(
                PaperEquitySnapshot.paper_run_id == paper_run_id
            )
        )
        cumulative_costs = ledger_decimal(
            await self.session.scalar(
                select(func.coalesce(func.sum(PaperFillCost.amount_sol), 0)).where(
                    PaperFillCost.paper_run_id == paper_run_id
                )
            ),
            field="cumulative_costs_sol",
        )
        snapshot = PaperEquitySnapshot(
            id=uuid4(),
            paper_run_id=paper_run_id,
            paper_account_id=account.id,
            sequence=int(latest_sequence or 0) + 1,
            source_event_id_cutoff=source_event_id_cutoff,
            cash_balance_sol=reconciliation.cash_sol,
            gross_exposure_sol=reconciliation.gross_exposure_sol,
            equity_sol=reconciliation.equity_sol,
            realized_pnl_sol=reconciliation.realized_pnl_sol,
            unrealized_pnl_sol=reconciliation.unrealized_pnl_sol,
            cumulative_costs_sol=cumulative_costs,
            open_position_count=reconciliation.open_position_count,
            observed_at=observed_at,
        )
        exposures: list[PaperPositionExposureSnapshot] = []
        for row, state in zip(rows, states):
            if state.remaining_quantity == 0:
                continue
            mark = ledger_decimal(mark_prices_sol[row.id], field="mark_price_sol")
            market_value = ledger_decimal(
                state.remaining_quantity * mark,
                field="market_value_sol",
            )
            remaining_basis = state.remaining_entry_basis_sol
            exposures.append(
                PaperPositionExposureSnapshot(
                    paper_run_id=paper_run_id,
                    paper_equity_snapshot_id=snapshot.id,
                    paper_position_id=row.id,
                    strategy_version_id=row.strategy_version_id,
                    mark_price_sol_per_token=mark,
                    remaining_quantity=state.remaining_quantity,
                    market_value_sol=market_value,
                    remaining_cost_basis_sol=remaining_basis,
                    unrealized_pnl_sol=ledger_decimal(
                        market_value - remaining_basis,
                        field="unrealized_pnl_sol",
                    ),
                )
            )
        self.session.add(snapshot)
        await self.session.flush()
        self.session.add_all(exposures)
        await self.session.commit()
        await self.session.refresh(snapshot)
        return PaperSnapshotWriteResult(snapshot, tuple(exposures), reconciliation)

    async def _draft_by_request(
        self,
        client_request_id: UUID,
        *,
        workspace_id: UUID,
    ) -> tuple[PaperRun, PaperAccount] | None:
        row = (
            await self.session.execute(
                select(PaperRun, PaperAccount)
                .join(PaperAccount, PaperAccount.paper_run_id == PaperRun.id)
                .where(
                    PaperRun.workspace_id == workspace_id,
                    PaperRun.client_request_id == client_request_id,
                )
            )
        ).one_or_none()
        return (row[0], row[1]) if row is not None else None

    @staticmethod
    def _draft_replay(
        existing: tuple[PaperRun, PaperAccount],
        *,
        name: str,
        strategy_version_id: UUID,
        initial_cash_sol: Decimal,
    ) -> DraftPaperRunResult:
        run, account = existing
        if (
            run.name != name
            or run.strategy_version_id != strategy_version_id
            or account.initial_cash_sol != initial_cash_sol
        ):
            raise PaperLedgerIdempotencyConflictError(str(run.client_request_id))
        return DraftPaperRunResult(run, account, replayed=True)

    async def _lock_account_and_run(
        self,
        paper_run_id: UUID,
    ) -> tuple[PaperAccount, PaperRun]:
        account = await self.session.scalar(
            select(PaperAccount).where(PaperAccount.paper_run_id == paper_run_id).with_for_update()
        )
        if account is None:
            raise PaperRunNotFoundError(str(paper_run_id))
        run = await self.session.get(PaperRun, paper_run_id)
        if run is None:
            raise PaperRunNotFoundError(str(paper_run_id))
        return account, run

    async def _cash_balance(self, account_id: UUID) -> Decimal:
        value = await self.session.scalar(
            select(func.coalesce(func.sum(PaperCashLedgerEntry.amount_sol), 0)).where(
                PaperCashLedgerEntry.paper_account_id == account_id
            )
        )
        return ledger_decimal(value, field="cash_balance_sol")

    async def _execution_by_client_order(
        self,
        paper_run_id: UUID,
        client_order_id: UUID,
    ) -> tuple[PaperPosition, PaperFill, PaperOrder] | None:
        row = (
            await self.session.execute(
                select(PaperPosition, PaperFill, PaperOrder)
                .join(PaperOrder, PaperOrder.paper_position_id == PaperPosition.id)
                .join(PaperFill, PaperFill.paper_order_id == PaperOrder.id)
                .where(
                    PaperOrder.paper_run_id == paper_run_id,
                    PaperOrder.client_order_id == client_order_id,
                )
            )
        ).one_or_none()
        return (row[0], row[1], row[2]) if row is not None else None

    @staticmethod
    def _new_position(run: PaperRun, state: PositionState) -> PaperPosition:
        return PaperPosition(
            id=UUID(state.position_id),
            paper_run_id=run.id,
            strategy_version_id=run.strategy_version_id,
            mint=state.mint,
            status="open",
            opened_at=state.opened_at,
            closed_at=None,
            last_quote_observed_at=state.last_quote_observed_at,
            last_source_event_id=state.last_source_event_id,
            initial_quantity=state.initial_quantity,
            remaining_quantity=state.remaining_quantity,
            total_cost_basis_sol=state.entry_basis_sol,
            realized_pnl_sol=state.realized_pnl_sol,
            peak_price_sol_per_token=state.peak_reference_price_sol,
            trailing_armed_at=state.trailing_armed_at,
            completed_take_profit_steps=state.completed_take_profit_steps,
            updated_at=state.opened_at,
        )

    @staticmethod
    def _execution_rows(
        *,
        run: PaperRun,
        account: PaperAccount,
        position: PaperPosition,
        client_order_id: UUID,
        fill: Fill,
        requested_notional_sol: Decimal | None = None,
        requested_quantity: Decimal | None = None,
    ) -> tuple[PaperOrder, PaperFill]:
        order = PaperOrder(
            id=uuid4(),
            paper_run_id=run.id,
            paper_position_id=position.id,
            strategy_version_id=run.strategy_version_id,
            client_order_id=client_order_id,
            side=fill.side.value,
            order_type="market",
            reason=fill.reason,
            requested_notional_sol=requested_notional_sol,
            requested_quantity=requested_quantity,
            submitted_at=fill.occurred_at,
        )
        row = PaperFill(
            id=uuid4(),
            paper_run_id=run.id,
            paper_account_id=account.id,
            paper_order_id=order.id,
            paper_position_id=position.id,
            strategy_version_id=run.strategy_version_id,
            fill_sequence=1,
            side=fill.side.value,
            source_event_id=fill.source_event_id,
            reference_price_sol_per_token=fill.reference_price_sol,
            execution_price_sol_per_token=fill.execution_price_sol,
            quantity=fill.quantity,
            gross_notional_sol=fill.gross_notional_sol,
            quote_observed_at=fill.quote_observed_at,
            occurred_at=fill.occurred_at,
        )
        return order, row

    def _add_costs_and_cash(
        self,
        account: PaperAccount,
        fill_row: PaperFill,
        fill: Fill,
        costs: ExecutionCosts,
    ) -> None:
        cost_rows = (
            PaperFillCost(
                id=uuid4(),
                paper_run_id=fill_row.paper_run_id,
                paper_fill_id=fill_row.id,
                cost_type="trading_fee",
                amount_sol=fill.variable_fee_sol,
                is_embedded=False,
                calculation_basis={
                    "base": "gross_notional_sol",
                    "rate_bps": str(costs.variable_fee_bps),
                },
            ),
            PaperFillCost(
                id=uuid4(),
                paper_run_id=fill_row.paper_run_id,
                paper_fill_id=fill_row.id,
                cost_type="slippage",
                amount_sol=fill.slippage_cost_sol,
                is_embedded=True,
                calculation_basis={
                    "base": "reference_price_sol_per_token",
                    "rate_bps": str(costs.slippage_bps),
                },
            ),
            PaperFillCost(
                id=uuid4(),
                paper_run_id=fill_row.paper_run_id,
                paper_fill_id=fill_row.id,
                cost_type="priority_fee",
                amount_sol=fill.fixed_fee_sol,
                is_embedded=False,
                calculation_basis={"fixed_sol": str(costs.fixed_fee_sol)},
            ),
        )
        self.session.add_all(cost_rows)
        mapping = {
            CashEntryKind.TRADE: "trade",
            CashEntryKind.VARIABLE_FEE: "trading_fee",
            CashEntryKind.FIXED_FEE: "priority_fee",
        }
        for entry in (
            CashLedgerEntry(
                paper_run_id=fill.paper_run_id,
                kind=CashEntryKind.TRADE,
                amount_sol=(
                    -fill.gross_notional_sol if fill.side is Side.BUY else fill.gross_notional_sol
                ),
                occurred_at=fill.occurred_at,
                position_id=fill.position_id,
                side=fill.side,
                reason=fill.reason,
            ),
            CashLedgerEntry(
                paper_run_id=fill.paper_run_id,
                kind=CashEntryKind.VARIABLE_FEE,
                amount_sol=-fill.variable_fee_sol,
                occurred_at=fill.occurred_at,
                position_id=fill.position_id,
                side=fill.side,
                reason=fill.reason,
            ),
            CashLedgerEntry(
                paper_run_id=fill.paper_run_id,
                kind=CashEntryKind.FIXED_FEE,
                amount_sol=-fill.fixed_fee_sol,
                occurred_at=fill.occurred_at,
                position_id=fill.position_id,
                side=fill.side,
                reason=fill.reason,
            ),
        ):
            if entry.amount_sol == 0:
                continue
            entry_type = mapping[entry.kind]
            self.session.add(
                PaperCashLedgerEntry(
                    paper_run_id=fill_row.paper_run_id,
                    paper_account_id=account.id,
                    paper_fill_id=fill_row.id,
                    entry_key=f"{fill_row.id}:{entry_type}",
                    entry_type=entry_type,
                    amount_sol=entry.amount_sol,
                    occurred_at=entry.occurred_at,
                )
            )

    async def _rebuild_position(self, row: PaperPosition) -> PositionState:
        side_order = case((PaperFill.side == "buy", 0), else_=1)
        fill_rows = list(
            (
                await self.session.scalars(
                    select(PaperFill)
                    .where(PaperFill.paper_position_id == row.id)
                    .order_by(PaperFill.occurred_at, side_order, PaperFill.id)
                )
            ).all()
        )
        if not fill_rows or fill_rows[0].side != "buy":
            raise PaperLedgerPersistenceError("position has no opening fill")
        domain_fills = [await self._domain_fill(fill) for fill in fill_rows]
        state = position_from_buy_fill(
            domain_fills[0],
            strategy_version_id=str(row.strategy_version_id),
        )
        for fill in domain_fills[1:]:
            if fill.side is not Side.SELL:
                raise PaperLedgerPersistenceError("v1 positions cannot contain add-on buys")
            completed_steps = state.completed_take_profit_steps
            if fill.reason.startswith("take_profit_"):
                completed_steps = max(completed_steps, int(fill.reason.rsplit("_", 1)[1]))
            state = apply_sell_fill(
                state,
                fill,
                completed_take_profit_steps=completed_steps,
            )
        economic_projection = (
            state.initial_quantity == row.initial_quantity
            and state.remaining_quantity == row.remaining_quantity
            and state.entry_basis_sol == row.total_cost_basis_sol
            and state.realized_pnl_sol == row.realized_pnl_sol
            and state.closed_at == row.closed_at
            and state.completed_take_profit_steps == row.completed_take_profit_steps
        )
        if not economic_projection:
            raise PaperLedgerPersistenceError("position projection does not reconcile to fills")
        return replace(
            state,
            peak_reference_price_sol=row.peak_price_sol_per_token,
            last_quote_observed_at=row.last_quote_observed_at,
            last_source_event_id=row.last_source_event_id,
            trailing_armed_at=row.trailing_armed_at,
        )

    async def _domain_fill(self, row: PaperFill) -> Fill:
        costs = list(
            (
                await self.session.scalars(
                    select(PaperFillCost).where(PaperFillCost.paper_fill_id == row.id)
                )
            ).all()
        )
        by_type = {cost.cost_type: cost.amount_sol for cost in costs}
        if set(by_type) != {"trading_fee", "slippage", "priority_fee"}:
            raise PaperLedgerPersistenceError("every fill requires all cost evidence")
        side = Side(row.side)
        cash_delta = ledger_decimal(
            (-row.gross_notional_sol if side is Side.BUY else row.gross_notional_sol)
            - by_type["trading_fee"]
            - by_type["priority_fee"],
            field="cash_delta_sol",
        )
        order = await self.session.get(PaperOrder, row.paper_order_id)
        if order is None:
            raise PaperLedgerPersistenceError("fill has no order")
        position = await self.session.get(PaperPosition, row.paper_position_id)
        if position is None:
            raise PaperLedgerPersistenceError("fill has no position")
        return Fill(
            paper_run_id=str(row.paper_run_id),
            position_id=str(row.paper_position_id),
            mint=position.mint,
            side=side,
            reason=order.reason,
            reference_price_sol=row.reference_price_sol_per_token,
            execution_price_sol=row.execution_price_sol_per_token,
            quantity=row.quantity,
            gross_notional_sol=row.gross_notional_sol,
            variable_fee_sol=by_type["trading_fee"],
            fixed_fee_sol=by_type["priority_fee"],
            slippage_cost_sol=by_type["slippage"],
            cash_delta_sol=cash_delta,
            occurred_at=row.occurred_at,
            quote_observed_at=row.quote_observed_at,
            source_event_id=row.source_event_id,
        )

    async def _domain_cash_entries(self, account_id: UUID) -> tuple[CashLedgerEntry, ...]:
        rows = list(
            (
                await self.session.scalars(
                    select(PaperCashLedgerEntry)
                    .where(PaperCashLedgerEntry.paper_account_id == account_id)
                    .order_by(
                        PaperCashLedgerEntry.occurred_at,
                        PaperCashLedgerEntry.id,
                    )
                )
            ).all()
        )
        entries: list[CashLedgerEntry] = []
        for row in rows:
            if row.entry_type == "initial_deposit":
                entries.append(
                    CashLedgerEntry(
                        paper_run_id=str(row.paper_run_id),
                        kind=CashEntryKind.INITIAL_DEPOSIT,
                        amount_sol=row.amount_sol,
                        occurred_at=row.occurred_at,
                    )
                )
                continue
            fill = await self.session.get(PaperFill, row.paper_fill_id)
            if fill is None:
                raise PaperLedgerPersistenceError("cash entry has no fill")
            kind = {
                "trade": CashEntryKind.TRADE,
                "trading_fee": CashEntryKind.VARIABLE_FEE,
                "priority_fee": CashEntryKind.FIXED_FEE,
            }[row.entry_type]
            entries.append(
                CashLedgerEntry(
                    paper_run_id=str(row.paper_run_id),
                    kind=kind,
                    amount_sol=row.amount_sol,
                    occurred_at=row.occurred_at,
                    position_id=str(fill.paper_position_id),
                    side=Side(fill.side),
                    reason=None,
                )
            )
        return tuple(entries)

    @staticmethod
    def _apply_position_projection(
        row: PaperPosition,
        execution: ExitExecution,
    ) -> None:
        state = execution.position
        row.status = "closed" if state.remaining_quantity == 0 else "open"
        row.closed_at = state.closed_at
        row.last_quote_observed_at = state.last_quote_observed_at
        row.last_source_event_id = state.last_source_event_id
        row.remaining_quantity = state.remaining_quantity
        row.realized_pnl_sol = state.realized_pnl_sol
        row.peak_price_sol_per_token = state.peak_reference_price_sol
        row.trailing_armed_at = state.trailing_armed_at
        row.completed_take_profit_steps = state.completed_take_profit_steps
        row.updated_at = max(state.last_quote_observed_at, state.closed_at or state.opened_at)

    @staticmethod
    def _exit_order_id(position_id: UUID, fill: Fill) -> UUID:
        source = fill.source_event_id or fill.quote_observed_at.isoformat()
        return uuid5(position_id, f"{source}:{fill.reason}")

    async def _assert_entry_replay(
        self,
        existing: tuple[PaperPosition, PaperFill, PaperOrder],
        *,
        run: PaperRun,
        quote: IndicativeQuote,
        notional_sol: Decimal,
        costs: ExecutionCosts,
        occurred_at: datetime,
        max_quote_age: timedelta,
    ) -> None:
        position, fill_row, order = existing
        expected = calculate_entry(
            paper_run_id=str(run.id),
            position_id=str(position.id),
            strategy_version_id=str(run.strategy_version_id),
            notional_sol=notional_sol,
            quote=quote,
            costs=costs,
            occurred_at=occurred_at,
            max_quote_age=max_quote_age,
        )
        actual = await self._domain_fill(fill_row)
        if (
            order.reason != "entry"
            or order.requested_notional_sol
            != ledger_decimal(notional_sol, field="requested_notional_sol")
            or actual != expected.fill
        ):
            raise PaperLedgerIdempotencyConflictError(str(order.client_order_id))
