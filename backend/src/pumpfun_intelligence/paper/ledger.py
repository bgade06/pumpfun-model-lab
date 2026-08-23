"""Exact paper-position accounting and cash-ledger reconciliation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, DecimalException, localcontext
from enum import Enum

LEDGER_QUANTUM = Decimal("0.000000000000000001")
LEDGER_INTEGER_LIMIT = Decimal("100000000000000000000")
LEDGER_CALCULATION_PRECISION = 80


class PaperLedgerError(ValueError):
    """Raised when a paper-ledger value violates an accounting invariant."""


class LedgerReconciliationError(PaperLedgerError):
    """Raised when cash and position accounting do not resolve exactly."""


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


class CashEntryKind(str, Enum):
    INITIAL_DEPOSIT = "initial_deposit"
    TRADE = "trade"
    VARIABLE_FEE = "variable_fee"
    FIXED_FEE = "fixed_fee"


def ledger_decimal(value: Decimal, *, field: str = "value") -> Decimal:
    """Normalize one value to the PostgreSQL NUMERIC(38, 18) boundary."""

    if not isinstance(value, Decimal) or not value.is_finite():
        raise PaperLedgerError(f"{field} must be a finite Decimal")
    try:
        with localcontext() as context:
            context.prec = LEDGER_CALCULATION_PRECISION
            normalized = value.quantize(LEDGER_QUANTUM, rounding=ROUND_HALF_UP)
    except DecimalException as exc:
        raise PaperLedgerError(f"{field} exceeds ledger precision") from exc
    if abs(normalized) >= LEDGER_INTEGER_LIMIT:
        raise PaperLedgerError(f"{field} exceeds ledger precision")
    return normalized


def _calculated(value: Decimal, *, field: str) -> Decimal:
    return ledger_decimal(value, field=field)


def _sum(values: Iterable[Decimal], *, field: str) -> Decimal:
    with localcontext() as context:
        context.prec = LEDGER_CALCULATION_PRECISION
        return _calculated(sum(values, start=Decimal("0")), field=field)


def _aware(value: datetime, *, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise PaperLedgerError(f"{field} must be timezone-aware")
    return value


def _identifier(value: str, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PaperLedgerError(f"{field} cannot be empty")
    return value


def _event_id(value: int | None, *, field: str) -> int | None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
        raise PaperLedgerError(f"{field} must be a positive integer")
    return value


@dataclass(frozen=True, slots=True)
class Fill:
    """One immutable simulated fill with all costs represented explicitly."""

    paper_run_id: str
    position_id: str
    mint: str
    side: Side
    reason: str
    reference_price_sol: Decimal
    execution_price_sol: Decimal
    quantity: Decimal
    gross_notional_sol: Decimal
    variable_fee_sol: Decimal
    fixed_fee_sol: Decimal
    slippage_cost_sol: Decimal
    cash_delta_sol: Decimal
    occurred_at: datetime
    quote_observed_at: datetime
    source_event_id: int | None = None

    def __post_init__(self) -> None:
        _identifier(self.paper_run_id, field="paper_run_id")
        _identifier(self.position_id, field="position_id")
        _identifier(self.mint, field="mint")
        _identifier(self.reason, field="reason")
        if not isinstance(self.side, Side):
            raise PaperLedgerError("side must be a Side value")
        _aware(self.occurred_at, field="occurred_at")
        _aware(self.quote_observed_at, field="quote_observed_at")
        _event_id(self.source_event_id, field="source_event_id")
        if self.quote_observed_at > self.occurred_at:
            raise PaperLedgerError("a fill cannot use a future quote")

        for field in (
            "reference_price_sol",
            "execution_price_sol",
            "quantity",
            "gross_notional_sol",
            "variable_fee_sol",
            "fixed_fee_sol",
            "slippage_cost_sol",
            "cash_delta_sol",
        ):
            object.__setattr__(
                self,
                field,
                ledger_decimal(getattr(self, field), field=field),
            )
        for field in (
            "reference_price_sol",
            "execution_price_sol",
            "quantity",
            "gross_notional_sol",
        ):
            if getattr(self, field) <= 0:
                raise PaperLedgerError(f"{field} must be positive after ledger rounding")
        for field in ("variable_fee_sol", "fixed_fee_sol", "slippage_cost_sol"):
            if getattr(self, field) < 0:
                raise PaperLedgerError(f"{field} cannot be negative")

        with localcontext() as context:
            context.prec = LEDGER_CALCULATION_PRECISION
            expected_gross = _calculated(
                self.execution_price_sol * self.quantity,
                field="gross_notional_sol",
            )
        if self.gross_notional_sol != expected_gross:
            raise PaperLedgerError("gross notional must equal rounded price times quantity")
        direction = Decimal("-1") if self.side is Side.BUY else Decimal("1")
        expected_cash = _sum(
            (
                direction * self.gross_notional_sol,
                -self.variable_fee_sol,
                -self.fixed_fee_sol,
            ),
            field="cash_delta_sol",
        )
        if self.cash_delta_sol != expected_cash:
            raise PaperLedgerError("cash delta does not include the fill's complete costs")

        with localcontext() as context:
            context.prec = LEDGER_CALCULATION_PRECISION
            if self.side is Side.BUY:
                difference = self.execution_price_sol - self.reference_price_sol
            else:
                difference = self.reference_price_sol - self.execution_price_sol
            expected_slippage = _calculated(
                difference * self.quantity,
                field="slippage_cost_sol",
            )
        if expected_slippage < 0 or self.slippage_cost_sol != expected_slippage:
            raise PaperLedgerError("slippage must be adverse and match the execution price")


@dataclass(frozen=True, slots=True)
class PositionState:
    """The replayable accounting state of one run-scoped paper position."""

    paper_run_id: str
    position_id: str
    strategy_version_id: str
    mint: str
    opened_at: datetime
    entry_reference_price_sol: Decimal
    entry_execution_price_sol: Decimal
    initial_quantity: Decimal
    remaining_quantity: Decimal
    entry_basis_sol: Decimal
    realized_pnl_sol: Decimal
    peak_reference_price_sol: Decimal
    last_quote_observed_at: datetime
    last_source_event_id: int | None = None
    completed_take_profit_steps: int = 0
    trailing_armed_at: datetime | None = None
    closed_at: datetime | None = None

    def __post_init__(self) -> None:
        _identifier(self.paper_run_id, field="paper_run_id")
        _identifier(self.position_id, field="position_id")
        _identifier(self.strategy_version_id, field="strategy_version_id")
        _identifier(self.mint, field="mint")
        _aware(self.opened_at, field="opened_at")
        _aware(self.last_quote_observed_at, field="last_quote_observed_at")
        _event_id(self.last_source_event_id, field="last_source_event_id")
        if self.trailing_armed_at is not None:
            _aware(self.trailing_armed_at, field="trailing_armed_at")
            if self.trailing_armed_at < self.opened_at:
                raise PaperLedgerError("trailing stop cannot arm before position entry")
        if self.closed_at is not None:
            _aware(self.closed_at, field="closed_at")
            if self.closed_at < self.opened_at:
                raise PaperLedgerError("position cannot close before entry")
            if self.last_quote_observed_at > self.closed_at:
                raise PaperLedgerError("a closed position cannot observe a later quote")

        for field in (
            "entry_reference_price_sol",
            "entry_execution_price_sol",
            "initial_quantity",
            "remaining_quantity",
            "entry_basis_sol",
            "realized_pnl_sol",
            "peak_reference_price_sol",
        ):
            object.__setattr__(
                self,
                field,
                ledger_decimal(getattr(self, field), field=field),
            )
        for field in (
            "entry_reference_price_sol",
            "entry_execution_price_sol",
            "initial_quantity",
            "entry_basis_sol",
            "peak_reference_price_sol",
        ):
            if getattr(self, field) <= 0:
                raise PaperLedgerError(f"{field} must be positive after ledger rounding")
        if self.peak_reference_price_sol < self.entry_reference_price_sol:
            raise PaperLedgerError("peak price cannot be below the entry reference price")
        if not Decimal("0") <= self.remaining_quantity <= self.initial_quantity:
            raise PaperLedgerError("remaining quantity must be within the original position")
        if isinstance(self.completed_take_profit_steps, bool) or not isinstance(
            self.completed_take_profit_steps, int
        ):
            raise PaperLedgerError("completed take-profit steps must be an integer")
        if self.completed_take_profit_steps < 0:
            raise PaperLedgerError("completed take-profit steps cannot be negative")
        if self.remaining_quantity == 0 and self.closed_at is None:
            raise PaperLedgerError("a flat position requires a close timestamp")
        if self.remaining_quantity > 0 and self.closed_at is not None:
            raise PaperLedgerError("an open position cannot have a close timestamp")

    @property
    def sold_quantity(self) -> Decimal:
        return _sum(
            (self.initial_quantity, -self.remaining_quantity),
            field="sold_quantity",
        )

    @property
    def remaining_entry_basis_sol(self) -> Decimal:
        with localcontext() as context:
            context.prec = LEDGER_CALCULATION_PRECISION
            return _calculated(
                self.entry_basis_sol * self.remaining_quantity / self.initial_quantity,
                field="remaining_entry_basis_sol",
            )


@dataclass(frozen=True, slots=True)
class CashLedgerEntry:
    """One signed, append-only change to paper-account cash."""

    paper_run_id: str
    kind: CashEntryKind
    amount_sol: Decimal
    occurred_at: datetime
    position_id: str | None = None
    side: Side | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.paper_run_id, field="paper_run_id")
        if not isinstance(self.kind, CashEntryKind):
            raise PaperLedgerError("kind must be a CashEntryKind value")
        _aware(self.occurred_at, field="occurred_at")
        object.__setattr__(
            self,
            "amount_sol",
            ledger_decimal(self.amount_sol, field="amount_sol"),
        )
        if self.kind is CashEntryKind.INITIAL_DEPOSIT:
            if self.amount_sol <= 0 or self.position_id is not None or self.side is not None:
                raise PaperLedgerError("initial deposits must be positive and account-scoped")
            return
        if self.position_id is None or self.side is None:
            raise PaperLedgerError("fill-derived cash entries require a position and side")
        _identifier(self.position_id, field="position_id")
        if not isinstance(self.side, Side):
            raise PaperLedgerError("fill-derived cash entries require a valid side")
        if self.kind is CashEntryKind.TRADE:
            if self.side is Side.BUY and self.amount_sol >= 0:
                raise PaperLedgerError("buy trade cash must be negative")
            if self.side is Side.SELL and self.amount_sol <= 0:
                raise PaperLedgerError("sell trade cash must be positive")
        elif self.amount_sol > 0:
            raise PaperLedgerError("fees cannot increase cash")


@dataclass(frozen=True, slots=True)
class PortfolioSnapshot:
    """A reconciled point-in-time paper-account valuation."""

    paper_run_id: str
    observed_at: datetime
    net_deposits_sol: Decimal
    cash_sol: Decimal
    gross_exposure_sol: Decimal
    equity_sol: Decimal
    realized_pnl_sol: Decimal
    unrealized_pnl_sol: Decimal
    remaining_entry_basis_sol: Decimal
    total_fees_sol: Decimal
    open_position_count: int

    def __post_init__(self) -> None:
        _identifier(self.paper_run_id, field="paper_run_id")
        _aware(self.observed_at, field="observed_at")
        for field in (
            "net_deposits_sol",
            "cash_sol",
            "gross_exposure_sol",
            "equity_sol",
            "realized_pnl_sol",
            "unrealized_pnl_sol",
            "remaining_entry_basis_sol",
            "total_fees_sol",
        ):
            object.__setattr__(
                self,
                field,
                ledger_decimal(getattr(self, field), field=field),
            )
        if self.open_position_count < 0:
            raise PaperLedgerError("open_position_count cannot be negative")


def position_from_buy_fill(fill: Fill, *, strategy_version_id: str) -> PositionState:
    """Open a position whose cost basis includes every entry-fill cost."""

    if fill.side is not Side.BUY:
        raise PaperLedgerError("positions can only open from buy fills")
    return PositionState(
        paper_run_id=fill.paper_run_id,
        position_id=fill.position_id,
        strategy_version_id=strategy_version_id,
        mint=fill.mint,
        opened_at=fill.occurred_at,
        entry_reference_price_sol=fill.reference_price_sol,
        entry_execution_price_sol=fill.execution_price_sol,
        initial_quantity=fill.quantity,
        remaining_quantity=fill.quantity,
        entry_basis_sol=-fill.cash_delta_sol,
        realized_pnl_sol=Decimal("0"),
        peak_reference_price_sol=fill.reference_price_sol,
        last_quote_observed_at=fill.quote_observed_at,
        last_source_event_id=fill.source_event_id,
    )


def apply_sell_fill(
    position: PositionState,
    fill: Fill,
    *,
    completed_take_profit_steps: int | None = None,
) -> PositionState:
    """Apply net sale proceeds against the change in rounded remaining basis."""

    if fill.side is not Side.SELL:
        raise PaperLedgerError("only sell fills can reduce a position")
    if position.remaining_quantity == 0:
        raise PaperLedgerError("a closed position cannot receive another fill")
    if (
        fill.paper_run_id != position.paper_run_id
        or fill.position_id != position.position_id
        or fill.mint != position.mint
    ):
        raise PaperLedgerError("fill ownership does not match the position")
    if fill.occurred_at < position.opened_at:
        raise PaperLedgerError("a position cannot be sold before it opens")
    if fill.quote_observed_at < position.last_quote_observed_at:
        raise PaperLedgerError("a fill cannot move the position event cutoff backward")
    if (
        fill.quote_observed_at == position.last_quote_observed_at
        and fill.source_event_id is not None
        and position.last_source_event_id is not None
        and fill.source_event_id < position.last_source_event_id
    ):
        raise PaperLedgerError("a fill cannot move the position event ID backward")
    if fill.quantity > position.remaining_quantity:
        raise PaperLedgerError("sell quantity exceeds the open position")

    next_step_count = (
        position.completed_take_profit_steps
        if completed_take_profit_steps is None
        else completed_take_profit_steps
    )
    if next_step_count < position.completed_take_profit_steps:
        raise PaperLedgerError("completed take-profit steps cannot decrease")
    with localcontext() as context:
        context.prec = LEDGER_CALCULATION_PRECISION
        remaining = _calculated(
            position.remaining_quantity - fill.quantity,
            field="remaining_quantity",
        )
        next_remaining_basis = _calculated(
            position.entry_basis_sol * remaining / position.initial_quantity,
            field="remaining_entry_basis_sol",
        )
    allocated_basis = _sum(
        (position.remaining_entry_basis_sol, -next_remaining_basis),
        field="allocated_entry_basis_sol",
    )
    realized = _sum(
        (position.realized_pnl_sol, fill.cash_delta_sol, -allocated_basis),
        field="realized_pnl_sol",
    )
    return replace(
        position,
        remaining_quantity=remaining,
        realized_pnl_sol=realized,
        peak_reference_price_sol=max(
            position.peak_reference_price_sol,
            fill.reference_price_sol,
        ),
        last_quote_observed_at=fill.quote_observed_at,
        last_source_event_id=fill.source_event_id,
        completed_take_profit_steps=next_step_count,
        closed_at=fill.occurred_at if remaining == 0 else None,
    )


def initial_cash_entry(
    *, paper_run_id: str, amount_sol: Decimal, occurred_at: datetime
) -> CashLedgerEntry:
    return CashLedgerEntry(
        paper_run_id=paper_run_id,
        kind=CashEntryKind.INITIAL_DEPOSIT,
        amount_sol=amount_sol,
        occurred_at=occurred_at,
    )


def cash_entries_for_fill(fill: Fill) -> tuple[CashLedgerEntry, ...]:
    """Split a fill into trade, variable-fee, and fixed-fee cash movements."""

    trade_sign = Decimal("-1") if fill.side is Side.BUY else Decimal("1")
    common = {
        "paper_run_id": fill.paper_run_id,
        "occurred_at": fill.occurred_at,
        "position_id": fill.position_id,
        "side": fill.side,
        "reason": fill.reason,
    }
    return (
        CashLedgerEntry(
            kind=CashEntryKind.TRADE,
            amount_sol=trade_sign * fill.gross_notional_sol,
            **common,
        ),
        CashLedgerEntry(
            kind=CashEntryKind.VARIABLE_FEE,
            amount_sol=-fill.variable_fee_sol,
            **common,
        ),
        CashLedgerEntry(
            kind=CashEntryKind.FIXED_FEE,
            amount_sol=-fill.fixed_fee_sol,
            **common,
        ),
    )


def reconcile_portfolio(
    *,
    paper_run_id: str,
    entries: Sequence[CashLedgerEntry],
    positions: Sequence[PositionState],
    mark_prices_sol: Mapping[str, Decimal],
    observed_at: datetime,
) -> PortfolioSnapshot:
    """Value open positions and enforce the exact cash-plus-PnL identity."""

    _identifier(paper_run_id, field="paper_run_id")
    _aware(observed_at, field="observed_at")
    if any(entry.paper_run_id != paper_run_id for entry in entries):
        raise LedgerReconciliationError("cash entries span more than one paper run")
    if any(entry.occurred_at > observed_at for entry in entries):
        raise LedgerReconciliationError("snapshot cannot include future cash entries")
    if any(position.paper_run_id != paper_run_id for position in positions):
        raise LedgerReconciliationError("positions span more than one paper run")
    if any(
        position.opened_at > observed_at
        or position.last_quote_observed_at > observed_at
        or (position.closed_at is not None and position.closed_at > observed_at)
        for position in positions
    ):
        raise LedgerReconciliationError("snapshot cannot include future position state")

    position_ids = [position.position_id for position in positions]
    if len(position_ids) != len(set(position_ids)):
        raise LedgerReconciliationError("position IDs must be unique within a snapshot")
    open_positions = [position for position in positions if position.remaining_quantity > 0]
    expected_marks = {position.position_id for position in open_positions}
    if set(mark_prices_sol) != expected_marks:
        raise LedgerReconciliationError("marks must match the open-position set exactly")

    exposures: list[Decimal] = []
    for position in open_positions:
        mark = ledger_decimal(
            mark_prices_sol[position.position_id],
            field="mark_price_sol",
        )
        if mark <= 0:
            raise LedgerReconciliationError("mark prices must be positive after rounding")
        with localcontext() as context:
            context.prec = LEDGER_CALCULATION_PRECISION
            exposures.append(
                _calculated(
                    position.remaining_quantity * mark,
                    field="position_exposure_sol",
                )
            )

    exposure = _sum(exposures, field="gross_exposure_sol")
    cash = _sum((entry.amount_sol for entry in entries), field="cash_sol")
    deposits = _sum(
        (entry.amount_sol for entry in entries if entry.kind is CashEntryKind.INITIAL_DEPOSIT),
        field="net_deposits_sol",
    )
    fees = -_sum(
        (
            entry.amount_sol
            for entry in entries
            if entry.kind in {CashEntryKind.VARIABLE_FEE, CashEntryKind.FIXED_FEE}
        ),
        field="total_fees_sol",
    )
    realized = _sum(
        (position.realized_pnl_sol for position in positions),
        field="realized_pnl_sol",
    )
    remaining_basis = _sum(
        (position.remaining_entry_basis_sol for position in open_positions),
        field="remaining_entry_basis_sol",
    )
    unrealized = _sum(
        (exposure, -remaining_basis),
        field="unrealized_pnl_sol",
    )
    equity = _sum((cash, exposure), field="equity_sol")
    pnl_equity = _sum(
        (deposits, realized, unrealized),
        field="pnl_equity_sol",
    )

    # Invariant: rounded fills affect cash and remaining basis exactly once.
    if equity != pnl_equity:
        raise LedgerReconciliationError("cash, position basis, and realized PnL do not reconcile")
    return PortfolioSnapshot(
        paper_run_id=paper_run_id,
        observed_at=observed_at,
        net_deposits_sol=deposits,
        cash_sol=cash,
        gross_exposure_sol=exposure,
        equity_sol=equity,
        realized_pnl_sol=realized,
        unrealized_pnl_sol=unrealized,
        remaining_entry_basis_sol=remaining_basis,
        total_fees_sol=fees,
        open_position_count=len(open_positions),
    )


__all__ = [
    "LEDGER_QUANTUM",
    "CashEntryKind",
    "CashLedgerEntry",
    "Fill",
    "LedgerReconciliationError",
    "PaperLedgerError",
    "PortfolioSnapshot",
    "PositionState",
    "Side",
    "apply_sell_fill",
    "cash_entries_for_fill",
    "initial_cash_entry",
    "ledger_decimal",
    "position_from_buy_fill",
    "reconcile_portfolio",
]
