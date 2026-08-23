from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from pumpfun_intelligence.paper.execution import (
    ExecutionCosts,
    ExitPolicy,
    ExitReason,
    IndicativeQuote,
    MissingQuoteError,
    PaperExecutionError,
    StaleQuoteError,
    TakeProfitLevel,
    execute_entry,
    execute_sell_fill,
    process_exit_quote,
)
from pumpfun_intelligence.paper.ledger import (
    Fill,
    LedgerReconciliationError,
    apply_sell_fill,
    cash_entries_for_fill,
    initial_cash_entry,
    reconcile_portfolio,
)

NOW = datetime(2026, 8, 22, 12, tzinfo=timezone.utc)
FRESH_FOR = timedelta(seconds=5)
ZERO_COSTS = ExecutionCosts(
    slippage_bps=Decimal("0"),
    variable_fee_bps=Decimal("0"),
    fixed_fee_sol=Decimal("0"),
)


def _quote(
    price: str,
    *,
    at: datetime = NOW,
    mint: str = "mint-a",
    source_event_id: int | None = 1,
) -> IndicativeQuote:
    return IndicativeQuote(
        mint=mint,
        reference_price_sol=Decimal(price),
        observed_at=at,
        source_event_id=source_event_id,
    )


def _entry(*, costs: ExecutionCosts = ZERO_COSTS):
    return execute_entry(
        paper_run_id="run-a",
        position_id="position-a",
        strategy_version_id="strategy-v1",
        notional_sol=Decimal("1"),
        quote=_quote("1"),
        costs=costs,
        occurred_at=NOW,
        max_quote_age=FRESH_FOR,
    )


def _policy() -> ExitPolicy:
    return ExitPolicy(
        stop_loss_drawdown_fraction=Decimal("0.2"),
        take_profit_levels=(
            TakeProfitLevel(
                multiple=Decimal("1.2"),
                fraction_of_initial_quantity=Decimal("0.2"),
            ),
            TakeProfitLevel(
                multiple=Decimal("1.5"),
                fraction_of_initial_quantity=Decimal("0.3"),
            ),
        ),
        trailing_stop_drawdown_fraction=Decimal("0.2"),
        max_hold=timedelta(hours=1),
    )


def test_fill_math_applies_adverse_slippage_and_every_cost() -> None:
    costs = ExecutionCosts(
        slippage_bps=Decimal("100"),
        variable_fee_bps=Decimal("50"),
        fixed_fee_sol=Decimal("0.1"),
    )
    entry = execute_entry(
        paper_run_id="run-a",
        position_id="position-a",
        strategy_version_id="strategy-v1",
        notional_sol=Decimal("101"),
        quote=_quote("10"),
        costs=costs,
        occurred_at=NOW,
        max_quote_age=FRESH_FOR,
    )

    assert entry.fill.execution_price_sol == Decimal("10.10")
    assert entry.fill.quantity == Decimal("10")
    assert entry.fill.gross_notional_sol == Decimal("101.00")
    assert entry.fill.slippage_cost_sol == Decimal("1.00")
    assert entry.fill.variable_fee_sol == Decimal("0.505")
    assert entry.fill.cash_delta_sol == Decimal("-101.605")
    assert entry.position.entry_basis_sol == Decimal("101.605")
    assert [item.amount_sol for item in entry.cash_entries] == [
        Decimal("-101.00"),
        Decimal("-0.505"),
        Decimal("-0.1"),
    ]

    sell = execute_sell_fill(
        entry.position,
        quantity=Decimal("2"),
        quote=_quote("20", at=NOW + timedelta(seconds=1)),
        costs=costs,
        occurred_at=NOW + timedelta(seconds=1),
        max_quote_age=FRESH_FOR,
        reason="manual_test",
    )
    updated = apply_sell_fill(entry.position, sell)

    assert sell.execution_price_sol == Decimal("19.80")
    assert sell.gross_notional_sol == Decimal("39.60")
    assert sell.slippage_cost_sol == Decimal("0.40")
    assert sell.variable_fee_sol == Decimal("0.198")
    assert sell.cash_delta_sol == Decimal("39.302")
    assert updated.remaining_quantity == Decimal("8")
    assert updated.realized_pnl_sol == Decimal("18.981")


def test_every_fill_requires_a_fresh_causal_quote() -> None:
    with pytest.raises(MissingQuoteError):
        execute_entry(
            paper_run_id="run-a",
            position_id="position-a",
            strategy_version_id="strategy-v1",
            notional_sol=Decimal("1"),
            quote=None,
            costs=ZERO_COSTS,
            occurred_at=NOW,
            max_quote_age=FRESH_FOR,
        )

    with pytest.raises(StaleQuoteError, match="too old"):
        execute_entry(
            paper_run_id="run-a",
            position_id="position-a",
            strategy_version_id="strategy-v1",
            notional_sol=Decimal("1"),
            quote=_quote("1", at=NOW - timedelta(seconds=6)),
            costs=ZERO_COSTS,
            occurred_at=NOW,
            max_quote_age=FRESH_FOR,
        )

    with pytest.raises(StaleQuoteError, match="future"):
        execute_entry(
            paper_run_id="run-a",
            position_id="position-a",
            strategy_version_id="strategy-v1",
            notional_sol=Decimal("1"),
            quote=_quote("1", at=NOW + timedelta(seconds=1)),
            costs=ZERO_COSTS,
            occurred_at=NOW,
            max_quote_age=FRESH_FOR,
        )


def test_price_gap_executes_each_take_profit_and_leaves_trailing_remainder() -> None:
    entry = _entry()
    exit_costs = ExecutionCosts(
        slippage_bps=Decimal("0"),
        variable_fee_bps=Decimal("100"),
        fixed_fee_sol=Decimal("0.01"),
    )
    crossed_at = NOW + timedelta(seconds=1)
    crossed = process_exit_quote(
        entry.position,
        quote=_quote("2", at=crossed_at),
        policy=_policy(),
        costs=exit_costs,
        occurred_at=crossed_at,
        max_quote_age=FRESH_FOR,
    )

    assert [action.reason for action in crossed.actions] == [
        ExitReason.TAKE_PROFIT,
        ExitReason.TAKE_PROFIT,
    ]
    assert [fill.quantity for fill in crossed.fills] == [
        Decimal("0.2"),
        Decimal("0.3"),
    ]
    assert [fill.reason for fill in crossed.fills] == ["take_profit_1", "take_profit_2"]
    assert crossed.position.remaining_quantity == Decimal("0.5")
    assert crossed.position.completed_take_profit_steps == 2
    assert crossed.position.trailing_armed_at == crossed_at
    assert crossed.position.peak_reference_price_sol == Decimal("2")
    assert len(crossed.cash_entries) == 6
    assert sum((fill.fixed_fee_sol for fill in crossed.fills), Decimal("0")) == Decimal("0.02")

    higher_at = NOW + timedelta(seconds=2)
    higher = process_exit_quote(
        crossed.position,
        quote=_quote("2.2", at=higher_at),
        policy=_policy(),
        costs=exit_costs,
        occurred_at=higher_at,
        max_quote_age=FRESH_FOR,
    )
    assert higher.fills == ()
    assert higher.position.peak_reference_price_sol == Decimal("2.2")

    trail_at = NOW + timedelta(seconds=3)
    trailed = process_exit_quote(
        higher.position,
        quote=_quote("1.76", at=trail_at),
        policy=_policy(),
        costs=exit_costs,
        occurred_at=trail_at,
        max_quote_age=FRESH_FOR,
    )
    assert trailed.actions[0].reason is ExitReason.TRAILING_STOP
    assert trailed.fills[0].quantity == Decimal("0.5")
    assert trailed.position.remaining_quantity == 0


def test_exit_precedence_is_stop_then_profit_then_trailing_then_max_hold() -> None:
    entry = _entry()
    policy = _policy()
    expired_at = NOW + policy.max_hold

    profitable = process_exit_quote(
        entry.position,
        quote=_quote("1.5", at=expired_at),
        policy=policy,
        costs=ZERO_COSTS,
        occurred_at=expired_at,
        max_quote_age=FRESH_FOR,
    )
    assert [action.reason for action in profitable.actions] == [
        ExitReason.TAKE_PROFIT,
        ExitReason.TAKE_PROFIT,
    ]
    assert profitable.position.remaining_quantity == Decimal("0.5")

    stopped = process_exit_quote(
        entry.position,
        quote=_quote("0.8", at=expired_at),
        policy=policy,
        costs=ZERO_COSTS,
        occurred_at=expired_at,
        max_quote_age=FRESH_FOR,
    )
    assert stopped.actions[0].reason is ExitReason.HARD_STOP

    trailing_at = expired_at + timedelta(seconds=1)
    trailed = process_exit_quote(
        profitable.position,
        quote=_quote("1.2", at=trailing_at),
        policy=policy,
        costs=ZERO_COSTS,
        occurred_at=trailing_at,
        max_quote_age=FRESH_FOR,
    )
    assert trailed.actions[0].reason is ExitReason.TRAILING_STOP

    no_profit_policy = ExitPolicy(
        stop_loss_drawdown_fraction=Decimal("0.2"),
        take_profit_levels=(),
        trailing_stop_drawdown_fraction=Decimal("0.2"),
        max_hold=timedelta(seconds=10),
    )
    held = process_exit_quote(
        entry.position,
        quote=_quote("1", at=NOW + timedelta(seconds=10)),
        policy=no_profit_policy,
        costs=ZERO_COSTS,
        occurred_at=NOW + timedelta(seconds=10),
        max_quote_age=FRESH_FOR,
    )
    assert held.actions[0].reason is ExitReason.MAX_HOLD


def test_stale_trigger_cannot_mutate_or_fill_a_position() -> None:
    position = _entry().position
    with pytest.raises(StaleQuoteError):
        process_exit_quote(
            position,
            quote=_quote("0.5", at=NOW),
            policy=_policy(),
            costs=ZERO_COSTS,
            occurred_at=NOW + timedelta(seconds=6),
            max_quote_age=FRESH_FOR,
        )
    assert position.remaining_quantity == Decimal("1")
    assert position.peak_reference_price_sol == Decimal("1")


def test_exit_policy_requires_increasing_levels_and_a_real_remainder() -> None:
    with pytest.raises(PaperExecutionError, match="trailing remainder"):
        ExitPolicy(
            stop_loss_drawdown_fraction=Decimal("0.2"),
            take_profit_levels=(
                TakeProfitLevel(Decimal("1.2"), Decimal("0.5")),
                TakeProfitLevel(Decimal("1.5"), Decimal("0.5")),
            ),
            trailing_stop_drawdown_fraction=Decimal("0.2"),
            max_hold=timedelta(hours=1),
        )

    with pytest.raises(PaperExecutionError, match="increase strictly"):
        ExitPolicy(
            stop_loss_drawdown_fraction=Decimal("0.2"),
            take_profit_levels=(
                TakeProfitLevel(Decimal("1.5"), Decimal("0.2")),
                TakeProfitLevel(Decimal("1.2"), Decimal("0.2")),
            ),
            trailing_stop_drawdown_fraction=Decimal("0.2"),
            max_hold=timedelta(hours=1),
        )


def test_ledger_snapshot_reconciles_cash_basis_realized_pnl_and_equity() -> None:
    entry = _entry()
    sell_at = NOW + timedelta(seconds=1)
    sell = execute_sell_fill(
        entry.position,
        quantity=Decimal("0.25"),
        quote=_quote("2", at=sell_at),
        costs=ExecutionCosts(
            slippage_bps=Decimal("0"),
            variable_fee_bps=Decimal("100"),
            fixed_fee_sol=Decimal("0.01"),
        ),
        occurred_at=sell_at,
        max_quote_age=FRESH_FOR,
        reason="take_profit_1",
    )
    position = apply_sell_fill(
        entry.position,
        sell,
        completed_take_profit_steps=1,
    )
    entries = (
        initial_cash_entry(
            paper_run_id="run-a",
            amount_sol=Decimal("10"),
            occurred_at=NOW - timedelta(seconds=1),
        ),
        *entry.cash_entries,
        *cash_entries_for_fill(sell),
    )

    snapshot = reconcile_portfolio(
        paper_run_id="run-a",
        entries=entries,
        positions=(position,),
        mark_prices_sol={"position-a": Decimal("1.5")},
        observed_at=sell_at,
    )

    assert snapshot.cash_sol == Decimal("9.485")
    assert snapshot.gross_exposure_sol == Decimal("1.125")
    assert snapshot.realized_pnl_sol == Decimal("0.235")
    assert snapshot.unrealized_pnl_sol == Decimal("0.375")
    assert snapshot.equity_sol == Decimal("10.610")
    assert snapshot.equity_sol == (
        snapshot.net_deposits_sol + snapshot.realized_pnl_sol + snapshot.unrealized_pnl_sol
    )
    assert snapshot.total_fees_sol == Decimal("0.015")


def test_reconciliation_rejects_an_incomplete_cash_ledger() -> None:
    entry = _entry(
        costs=ExecutionCosts(
            slippage_bps=Decimal("0"),
            variable_fee_bps=Decimal("100"),
            fixed_fee_sol=Decimal("0.01"),
        )
    )
    complete_entries = (
        initial_cash_entry(
            paper_run_id="run-a",
            amount_sol=Decimal("10"),
            occurred_at=NOW - timedelta(seconds=1),
        ),
        *entry.cash_entries,
    )

    with pytest.raises(LedgerReconciliationError, match="do not reconcile"):
        reconcile_portfolio(
            paper_run_id="run-a",
            entries=complete_entries[:-1],
            positions=(entry.position,),
            mark_prices_sol={"position-a": Decimal("1")},
            observed_at=NOW,
        )


def test_numeric_38_18_round_trip_preserves_fill_and_equity_identity() -> None:
    entry = execute_entry(
        paper_run_id="run-a",
        position_id="position-a",
        strategy_version_id="strategy-v1",
        notional_sol=Decimal("0.1"),
        quote=_quote("3", source_event_id=10),
        costs=ExecutionCosts(
            slippage_bps=Decimal("17"),
            variable_fee_bps=Decimal("23"),
            fixed_fee_sol=Decimal("0.000005"),
        ),
        occurred_at=NOW,
        max_quote_age=FRESH_FOR,
    )
    restored = Fill(
        **{field: getattr(entry.fill, field) for field in entry.fill.__dataclass_fields__}
    )

    assert restored == entry.fill
    snapshot = reconcile_portfolio(
        paper_run_id="run-a",
        entries=(
            initial_cash_entry(
                paper_run_id="run-a",
                amount_sol=Decimal("1"),
                occurred_at=NOW - timedelta(seconds=1),
            ),
            *entry.cash_entries,
        ),
        positions=(entry.position,),
        mark_prices_sol={"position-a": Decimal("3")},
        observed_at=NOW,
    )
    assert snapshot.equity_sol == (
        snapshot.net_deposits_sol + snapshot.realized_pnl_sol + snapshot.unrealized_pnl_sol
    )


def test_position_cutoff_rejects_duplicate_and_out_of_order_quotes() -> None:
    entry = execute_entry(
        paper_run_id="run-a",
        position_id="position-a",
        strategy_version_id="strategy-v1",
        notional_sol=Decimal("1"),
        quote=_quote("1", source_event_id=10),
        costs=ZERO_COSTS,
        occurred_at=NOW,
        max_quote_age=FRESH_FOR,
    )
    with pytest.raises(StaleQuoteError, match="duplicate"):
        process_exit_quote(
            entry.position,
            quote=_quote("1.1", source_event_id=10),
            policy=_policy(),
            costs=ZERO_COSTS,
            occurred_at=NOW,
            max_quote_age=FRESH_FOR,
        )

    advanced_at = NOW + timedelta(seconds=1)
    advanced = process_exit_quote(
        entry.position,
        quote=_quote("1.1", at=advanced_at, source_event_id=11),
        policy=_policy(),
        costs=ZERO_COSTS,
        occurred_at=advanced_at,
        max_quote_age=FRESH_FOR,
    )
    assert advanced.position.last_source_event_id == 11

    with pytest.raises(StaleQuoteError, match="out-of-order"):
        process_exit_quote(
            advanced.position,
            quote=_quote(
                "0.5",
                at=NOW + timedelta(milliseconds=500),
                source_event_id=12,
            ),
            policy=_policy(),
            costs=ZERO_COSTS,
            occurred_at=advanced_at,
            max_quote_age=FRESH_FOR,
        )
