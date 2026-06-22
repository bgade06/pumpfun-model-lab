from pumpfun_intelligence.paper_trading import (
    PaperTradingConfig,
    backtest,
    evaluate_entry,
    expectancy_by_alpha_bucket,
    simulate_position,
)

CONFIG = PaperTradingConfig()


# --- entry filters ---


def test_entry_passes_when_all_filters_clear() -> None:
    decision = evaluate_entry(
        trade_eligible=True, model_score=0.7, creator_sold=False, top_holder_share=0.1
    )
    assert decision.enter is True


def test_entry_blocked_when_not_eligible() -> None:
    assert evaluate_entry(trade_eligible=False, model_score=0.9).enter is False


def test_entry_blocked_on_dev_sell() -> None:
    decision = evaluate_entry(trade_eligible=True, model_score=0.9, creator_sold=True)
    assert decision.enter is False
    assert "dev sold early" in decision.reasons


def test_entry_blocked_on_low_model_score() -> None:
    assert evaluate_entry(trade_eligible=True, model_score=0.3).enter is False


def test_entry_blocked_on_high_concentration() -> None:
    assert evaluate_entry(trade_eligible=True, model_score=0.9, top_holder_share=0.5).enter is False


def test_entry_blocked_without_model_score() -> None:
    assert evaluate_entry(trade_eligible=True, model_score=None).enter is False


# --- position simulation ---


def test_staged_exits_and_trailing_on_a_winner() -> None:
    # Entry 100 (+3% slippage -> 103). Crosses 2x/3x/5x then trails off the peak.
    trade = simulate_position(100.0, [210, 320, 520, 360], CONFIG)

    assert trade.status == "trailing_exit"
    assert trade.fraction_sold == 1.0
    assert trade.realized_pnl_sol > 0
    assert trade.realized_multiple is not None and trade.realized_multiple > 1
    assert trade.max_unrealized_multiple > 4
    reasons = [e["reason"] for e in trade.exits]
    assert reasons == ["take_profit_2x", "take_profit_3x", "take_profit_5x", "trailing_stop"]


def test_stop_loss_caps_the_downside() -> None:
    trade = simulate_position(100.0, [45], CONFIG)

    assert trade.status == "stopped"
    assert trade.fraction_sold == 1.0
    assert trade.realized_pnl_sol < 0
    assert trade.exits[0]["reason"] == "stop_loss"


def test_force_close_sells_remainder_at_last_price() -> None:
    # No exit triggers (between stop and 2x); force_close exits at the last price.
    series = [110, 130, 120]
    still_open = simulate_position(100.0, series, CONFIG)
    assert still_open.status == "open"
    closed = simulate_position(100.0, series, CONFIG, force_close=True)
    assert closed.status == "closed"
    assert closed.fraction_sold == 1.0
    assert closed.exits[-1]["reason"] == "max_hold"


def test_flat_token_stays_open_with_no_realized_pnl() -> None:
    trade = simulate_position(100.0, [100, 101, 99], CONFIG)

    assert trade.status == "open"
    assert trade.fraction_sold == 0.0
    assert trade.realized_pnl_sol == 0.0
    assert trade.realized_multiple is None


def test_partial_take_profit_leaves_position_open() -> None:
    trade = simulate_position(100.0, [210, 150], CONFIG)

    assert trade.fraction_sold == 0.25
    assert trade.status == "open"
    assert trade.realized_pnl_sol > 0


# --- aggregation ---


def test_backtest_aggregates_closed_trades() -> None:
    winner = simulate_position(100.0, [210, 320, 520, 360], CONFIG)
    loser = simulate_position(100.0, [45], CONFIG)

    report = backtest([winner, loser])

    assert report["trades"] == 2
    assert 0 <= report["win_rate"] <= 1
    assert "total_pnl_sol" in report


def test_expectancy_by_alpha_bucket() -> None:
    records = [
        {"status": "closed", "entry_alpha_score": 72, "realized_pnl_sol": 0.02,
         "realized_multiple": 1.4, "max_unrealized_multiple": 1.8},
        {"status": "stopped", "entry_alpha_score": 75, "realized_pnl_sol": -0.03,
         "realized_multiple": 0.4, "max_unrealized_multiple": 1.0},
        {"status": "stopped", "entry_alpha_score": 84, "realized_pnl_sol": -0.02,
         "realized_multiple": 0.5, "max_unrealized_multiple": 1.05},
        {"status": "open", "entry_alpha_score": 88, "realized_pnl_sol": 0.0,
         "realized_multiple": None, "max_unrealized_multiple": 1.2},
    ]
    by = {b["alpha_bucket"]: b for b in expectancy_by_alpha_bucket(records)}
    assert by["70-79"]["trades"] == 2
    assert by["70-79"]["win_rate"] == 0.5
    assert by["80-89"]["trades"] == 1  # the open position is excluded
    assert by["80-89"]["total_pnl_sol"] == -0.02


def test_backtest_handles_no_closable_trades() -> None:
    flat = simulate_position(100.0, [100, 100], CONFIG)
    report = backtest([flat])
    assert report["trades"] == 0
