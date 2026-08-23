"""Deterministic paper fills and exit-policy state transitions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from enum import Enum

from pumpfun_intelligence.paper.ledger import (
    CashLedgerEntry,
    Fill,
    PositionState,
    Side,
    apply_sell_fill,
    cash_entries_for_fill,
    ledger_decimal,
    position_from_buy_fill,
)

BASIS_POINTS = Decimal("10000")
CALCULATION_PRECISION = 80


class PaperExecutionError(ValueError):
    """Raised when a simulated execution request is invalid."""


class MissingQuoteError(PaperExecutionError):
    """Raised when a fill is requested without an indicative quote."""


class StaleQuoteError(PaperExecutionError):
    """Raised when a fill would use stale or future market data."""


def _finite(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise PaperExecutionError(f"{field} must be a finite Decimal")
    return value


def _aware(value: datetime, *, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise PaperExecutionError(f"{field} must be timezone-aware")
    return value


@dataclass(frozen=True, slots=True)
class IndicativeQuote:
    """A system-received reference price; it is not an executable quote."""

    mint: str
    reference_price_sol: Decimal
    observed_at: datetime
    source_event_id: int | None = None

    def __post_init__(self) -> None:
        if not self.mint.strip():
            raise PaperExecutionError("quote mint cannot be empty")
        reference_price = ledger_decimal(
            _finite(self.reference_price_sol, field="reference_price_sol"),
            field="reference_price_sol",
        )
        object.__setattr__(self, "reference_price_sol", reference_price)
        if reference_price <= 0:
            raise PaperExecutionError("reference price must be positive")
        _aware(self.observed_at, field="observed_at")
        if self.source_event_id is not None and (
            isinstance(self.source_event_id, bool)
            or not isinstance(self.source_event_id, int)
            or self.source_event_id <= 0
        ):
            raise PaperExecutionError("source_event_id must be a positive integer")


@dataclass(frozen=True, slots=True)
class ExecutionCosts:
    """Adverse price movement plus variable and fixed charges for every fill."""

    slippage_bps: Decimal
    variable_fee_bps: Decimal
    fixed_fee_sol: Decimal

    def __post_init__(self) -> None:
        slippage = ledger_decimal(
            _finite(self.slippage_bps, field="slippage_bps"),
            field="slippage_bps",
        )
        variable_fee = ledger_decimal(
            _finite(self.variable_fee_bps, field="variable_fee_bps"),
            field="variable_fee_bps",
        )
        fixed_fee = ledger_decimal(
            _finite(self.fixed_fee_sol, field="fixed_fee_sol"),
            field="fixed_fee_sol",
        )
        object.__setattr__(self, "slippage_bps", slippage)
        object.__setattr__(self, "variable_fee_bps", variable_fee)
        object.__setattr__(self, "fixed_fee_sol", fixed_fee)
        if not Decimal("0") <= slippage < BASIS_POINTS:
            raise PaperExecutionError("slippage_bps must be between zero and 10000")
        if not Decimal("0") <= variable_fee <= BASIS_POINTS:
            raise PaperExecutionError("variable_fee_bps must be between zero and 10000")
        if fixed_fee < 0:
            raise PaperExecutionError("fixed_fee_sol cannot be negative")


@dataclass(frozen=True, slots=True)
class TakeProfitLevel:
    multiple: Decimal
    fraction_of_initial_quantity: Decimal

    def __post_init__(self) -> None:
        multiple = _finite(self.multiple, field="take_profit.multiple")
        fraction = _finite(
            self.fraction_of_initial_quantity,
            field="take_profit.fraction_of_initial_quantity",
        )
        if multiple <= 1:
            raise PaperExecutionError("take-profit multiples must exceed one")
        if not Decimal("0") < fraction < 1:
            raise PaperExecutionError("take-profit fractions must be between zero and one")


@dataclass(frozen=True, slots=True)
class ExitPolicy:
    """Version-owned exit rules interpreted only against post-entry quotes."""

    stop_loss_drawdown_fraction: Decimal
    take_profit_levels: tuple[TakeProfitLevel, ...]
    trailing_stop_drawdown_fraction: Decimal
    max_hold: timedelta

    def __post_init__(self) -> None:
        stop = _finite(
            self.stop_loss_drawdown_fraction,
            field="stop_loss_drawdown_fraction",
        )
        trailing = _finite(
            self.trailing_stop_drawdown_fraction,
            field="trailing_stop_drawdown_fraction",
        )
        if not Decimal("0") < stop < 1:
            raise PaperExecutionError("stop-loss drawdown must be between zero and one")
        if not Decimal("0") < trailing < 1:
            raise PaperExecutionError("trailing drawdown must be between zero and one")
        if self.max_hold <= timedelta(0):
            raise PaperExecutionError("max_hold must be positive")
        multiples = tuple(level.multiple for level in self.take_profit_levels)
        if any(current >= following for current, following in zip(multiples, multiples[1:])):
            raise PaperExecutionError("take-profit multiples must increase strictly")
        total_fraction = sum(
            (level.fraction_of_initial_quantity for level in self.take_profit_levels),
            start=Decimal("0"),
        )
        # Invariant: take profits cannot consume the tranche owned by the trailing stop.
        if total_fraction >= 1:
            raise PaperExecutionError("take-profit fractions must leave a trailing remainder")


class ExitReason(str, Enum):
    HARD_STOP = "hard_stop"
    TAKE_PROFIT = "take_profit"
    TRAILING_STOP = "trailing_stop"
    MAX_HOLD = "max_hold"


@dataclass(frozen=True, slots=True)
class ExitAction:
    reason: ExitReason
    quantity: Decimal
    trigger_price_sol: Decimal | None
    take_profit_step: int | None = None


@dataclass(frozen=True, slots=True)
class ExitPlan:
    position: PositionState
    actions: tuple[ExitAction, ...]


@dataclass(frozen=True, slots=True)
class EntryExecution:
    position: PositionState
    fill: Fill
    cash_entries: tuple[CashLedgerEntry, ...]


@dataclass(frozen=True, slots=True)
class ExitExecution:
    position: PositionState
    actions: tuple[ExitAction, ...]
    fills: tuple[Fill, ...]
    cash_entries: tuple[CashLedgerEntry, ...]


def require_fresh_quote(
    quote: IndicativeQuote | None,
    *,
    mint: str,
    occurred_at: datetime,
    max_quote_age: timedelta,
) -> IndicativeQuote:
    """Reject missing, future, mismatched, or expired execution inputs."""

    _aware(occurred_at, field="occurred_at")
    if max_quote_age < timedelta(0):
        raise PaperExecutionError("max_quote_age cannot be negative")
    if quote is None:
        raise MissingQuoteError("a fresh indicative quote is required for every fill")
    if quote.mint != mint:
        raise PaperExecutionError("quote mint does not match the execution request")
    if quote.observed_at > occurred_at:
        raise StaleQuoteError("future quotes cannot be used for execution")
    if occurred_at - quote.observed_at > max_quote_age:
        raise StaleQuoteError("indicative quote is too old for execution")
    return quote


def execute_buy_fill(
    *,
    paper_run_id: str,
    position_id: str,
    notional_sol: Decimal,
    quote: IndicativeQuote | None,
    costs: ExecutionCosts,
    occurred_at: datetime,
    max_quote_age: timedelta,
    reason: str = "entry",
) -> Fill:
    """Create a buy fill whose gross notional excludes explicit fees."""

    quote = require_fresh_quote(
        quote,
        mint=quote.mint if quote is not None else "",
        occurred_at=occurred_at,
        max_quote_age=max_quote_age,
    )
    notional = ledger_decimal(
        _finite(notional_sol, field="notional_sol"),
        field="notional_sol",
    )
    if notional <= 0:
        raise PaperExecutionError("buy notional must be positive")
    with localcontext() as context:
        context.prec = CALCULATION_PRECISION
        execution_price = ledger_decimal(
            quote.reference_price_sol * (Decimal("1") + costs.slippage_bps / BASIS_POINTS),
            field="execution_price_sol",
        )
        quantity = ledger_decimal(
            notional / execution_price,
            field="quantity",
        )
        gross_notional = ledger_decimal(
            execution_price * quantity,
            field="gross_notional_sol",
        )
        variable_fee = ledger_decimal(
            gross_notional * costs.variable_fee_bps / BASIS_POINTS,
            field="variable_fee_sol",
        )
        slippage_cost = ledger_decimal(
            (execution_price - quote.reference_price_sol) * quantity,
            field="slippage_cost_sol",
        )
        cash_delta = ledger_decimal(
            -gross_notional - variable_fee - costs.fixed_fee_sol,
            field="cash_delta_sol",
        )
    return Fill(
        paper_run_id=paper_run_id,
        position_id=position_id,
        mint=quote.mint,
        side=Side.BUY,
        reason=reason,
        reference_price_sol=quote.reference_price_sol,
        execution_price_sol=execution_price,
        quantity=quantity,
        gross_notional_sol=gross_notional,
        variable_fee_sol=variable_fee,
        fixed_fee_sol=costs.fixed_fee_sol,
        slippage_cost_sol=slippage_cost,
        cash_delta_sol=cash_delta,
        occurred_at=occurred_at,
        quote_observed_at=quote.observed_at,
        source_event_id=quote.source_event_id,
    )


def execute_sell_fill(
    position: PositionState,
    *,
    quantity: Decimal,
    quote: IndicativeQuote | None,
    costs: ExecutionCosts,
    occurred_at: datetime,
    max_quote_age: timedelta,
    reason: str,
) -> Fill:
    """Create an adverse-slippage sale without mutating position state."""

    quote = require_fresh_quote(
        quote,
        mint=position.mint,
        occurred_at=occurred_at,
        max_quote_age=max_quote_age,
    )
    if position.remaining_quantity == 0:
        raise PaperExecutionError("a closed position cannot be sold")
    quantity = ledger_decimal(
        _finite(quantity, field="quantity"),
        field="quantity",
    )
    if not Decimal("0") < quantity <= position.remaining_quantity:
        raise PaperExecutionError("sell quantity must be within the open position")
    with localcontext() as context:
        context.prec = CALCULATION_PRECISION
        execution_price = ledger_decimal(
            quote.reference_price_sol * (Decimal("1") - costs.slippage_bps / BASIS_POINTS),
            field="execution_price_sol",
        )
        gross_notional = ledger_decimal(
            execution_price * quantity,
            field="gross_notional_sol",
        )
        variable_fee = ledger_decimal(
            gross_notional * costs.variable_fee_bps / BASIS_POINTS,
            field="variable_fee_sol",
        )
        slippage_cost = ledger_decimal(
            (quote.reference_price_sol - execution_price) * quantity,
            field="slippage_cost_sol",
        )
        cash_delta = ledger_decimal(
            gross_notional - variable_fee - costs.fixed_fee_sol,
            field="cash_delta_sol",
        )
    return Fill(
        paper_run_id=position.paper_run_id,
        position_id=position.position_id,
        mint=position.mint,
        side=Side.SELL,
        reason=reason,
        reference_price_sol=quote.reference_price_sol,
        execution_price_sol=execution_price,
        quantity=quantity,
        gross_notional_sol=gross_notional,
        variable_fee_sol=variable_fee,
        fixed_fee_sol=costs.fixed_fee_sol,
        slippage_cost_sol=slippage_cost,
        cash_delta_sol=cash_delta,
        occurred_at=occurred_at,
        quote_observed_at=quote.observed_at,
        source_event_id=quote.source_event_id,
    )


def execute_entry(
    *,
    paper_run_id: str,
    position_id: str,
    strategy_version_id: str,
    notional_sol: Decimal,
    quote: IndicativeQuote | None,
    costs: ExecutionCosts,
    occurred_at: datetime,
    max_quote_age: timedelta,
) -> EntryExecution:
    fill = execute_buy_fill(
        paper_run_id=paper_run_id,
        position_id=position_id,
        notional_sol=notional_sol,
        quote=quote,
        costs=costs,
        occurred_at=occurred_at,
        max_quote_age=max_quote_age,
    )
    position = position_from_buy_fill(fill, strategy_version_id=strategy_version_id)
    return EntryExecution(
        position=position,
        fill=fill,
        cash_entries=cash_entries_for_fill(fill),
    )


def plan_exit(
    position: PositionState,
    *,
    quote: IndicativeQuote,
    policy: ExitPolicy,
    occurred_at: datetime,
) -> ExitPlan:
    """Observe one quote and select exits in deterministic precedence order."""

    _aware(occurred_at, field="occurred_at")
    if quote.mint != position.mint:
        raise PaperExecutionError("quote mint does not match the position")
    if quote.observed_at > occurred_at:
        raise StaleQuoteError("future quotes cannot drive exit decisions")
    if quote.observed_at < position.last_quote_observed_at:
        raise StaleQuoteError("out-of-order quotes cannot change position state")
    if quote.observed_at == position.last_quote_observed_at:
        if (
            quote.source_event_id is None
            or position.last_source_event_id is None
            or quote.source_event_id <= position.last_source_event_id
        ):
            raise StaleQuoteError("duplicate or ambiguous quotes cannot be replayed")
    if position.last_source_event_id is not None and quote.source_event_id is None:
        raise StaleQuoteError("a sourced position cannot advance from an unsourced quote")
    if position.remaining_quantity == 0:
        raise PaperExecutionError("a closed position has no exit plan")
    if position.completed_take_profit_steps > len(policy.take_profit_levels):
        raise PaperExecutionError("position state does not match its exit policy")

    observed = replace(
        position,
        peak_reference_price_sol=max(
            position.peak_reference_price_sol,
            quote.reference_price_sol,
        ),
        last_quote_observed_at=quote.observed_at,
        last_source_event_id=quote.source_event_id,
    )
    stop_price = position.entry_reference_price_sol * (
        Decimal("1") - policy.stop_loss_drawdown_fraction
    )
    if quote.reference_price_sol <= stop_price:
        return ExitPlan(
            position=observed,
            actions=(
                ExitAction(
                    reason=ExitReason.HARD_STOP,
                    quantity=position.remaining_quantity,
                    trigger_price_sol=stop_price,
                ),
            ),
        )

    take_profit_actions: list[ExitAction] = []
    available = position.remaining_quantity
    for step_index in range(
        position.completed_take_profit_steps,
        len(policy.take_profit_levels),
    ):
        level = policy.take_profit_levels[step_index]
        trigger_price = position.entry_reference_price_sol * level.multiple
        if quote.reference_price_sol < trigger_price:
            break
        with localcontext() as context:
            context.prec = CALCULATION_PRECISION
            quantity = ledger_decimal(
                position.initial_quantity * level.fraction_of_initial_quantity,
                field="take_profit_quantity",
            )
        if quantity > available:
            raise PaperExecutionError("take-profit state exceeds the remaining position")
        available -= quantity
        take_profit_actions.append(
            ExitAction(
                reason=ExitReason.TAKE_PROFIT,
                quantity=quantity,
                trigger_price_sol=trigger_price,
                take_profit_step=step_index + 1,
            )
        )
    if take_profit_actions:
        return ExitPlan(position=observed, actions=tuple(take_profit_actions))

    trailing_ready = position.completed_take_profit_steps == len(policy.take_profit_levels)
    armed_before_observation = position.trailing_armed_at is not None
    if trailing_ready and position.trailing_armed_at is None:
        armed_at = position.opened_at if not policy.take_profit_levels else occurred_at
        observed = replace(observed, trailing_armed_at=armed_at)
        armed_before_observation = not policy.take_profit_levels
    if trailing_ready and armed_before_observation:
        trailing_price = observed.peak_reference_price_sol * (
            Decimal("1") - policy.trailing_stop_drawdown_fraction
        )
        if (
            observed.trailing_armed_at is not None
            and occurred_at > observed.trailing_armed_at
            and quote.reference_price_sol <= trailing_price
        ):
            return ExitPlan(
                position=observed,
                actions=(
                    ExitAction(
                        reason=ExitReason.TRAILING_STOP,
                        quantity=position.remaining_quantity,
                        trigger_price_sol=trailing_price,
                    ),
                ),
            )

    if occurred_at - position.opened_at >= policy.max_hold:
        return ExitPlan(
            position=observed,
            actions=(
                ExitAction(
                    reason=ExitReason.MAX_HOLD,
                    quantity=position.remaining_quantity,
                    trigger_price_sol=None,
                ),
            ),
        )
    return ExitPlan(position=observed, actions=())


def _fill_reason(action: ExitAction) -> str:
    if action.reason is ExitReason.TAKE_PROFIT:
        return f"take_profit_{action.take_profit_step}"
    return action.reason.value


def process_exit_quote(
    position: PositionState,
    *,
    quote: IndicativeQuote | None,
    policy: ExitPolicy,
    costs: ExecutionCosts,
    occurred_at: datetime,
    max_quote_age: timedelta,
) -> ExitExecution:
    """Atomically plan and account for every exit fill caused by one fresh quote."""

    quote = require_fresh_quote(
        quote,
        mint=position.mint,
        occurred_at=occurred_at,
        max_quote_age=max_quote_age,
    )
    plan = plan_exit(position, quote=quote, policy=policy, occurred_at=occurred_at)
    current = plan.position
    fills: list[Fill] = []
    entries: list[CashLedgerEntry] = []
    for action in plan.actions:
        fill = execute_sell_fill(
            current,
            quantity=action.quantity,
            quote=quote,
            costs=costs,
            occurred_at=occurred_at,
            max_quote_age=max_quote_age,
            reason=_fill_reason(action),
        )
        completed_steps = (
            action.take_profit_step
            if action.reason is ExitReason.TAKE_PROFIT
            else current.completed_take_profit_steps
        )
        current = apply_sell_fill(
            current,
            fill,
            completed_take_profit_steps=completed_steps,
        )
        fills.append(fill)
        entries.extend(cash_entries_for_fill(fill))

    if (
        current.remaining_quantity > 0
        and current.completed_take_profit_steps == len(policy.take_profit_levels)
        and current.trailing_armed_at is None
    ):
        current = replace(current, trailing_armed_at=occurred_at)
    return ExitExecution(
        position=current,
        actions=plan.actions,
        fills=tuple(fills),
        cash_entries=tuple(entries),
    )


__all__ = [
    "EntryExecution",
    "ExecutionCosts",
    "ExitAction",
    "ExitExecution",
    "ExitPlan",
    "ExitPolicy",
    "ExitReason",
    "IndicativeQuote",
    "MissingQuoteError",
    "PaperExecutionError",
    "StaleQuoteError",
    "TakeProfitLevel",
    "execute_buy_fill",
    "execute_entry",
    "execute_sell_fill",
    "plan_exit",
    "process_exit_quote",
    "require_fresh_quote",
]
