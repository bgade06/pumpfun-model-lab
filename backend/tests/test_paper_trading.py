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
        trade_eligible=True,
        model_score=0.7,
        creator_sold=False,
        top_holder_share=0.1,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=0.8,
    )
    assert decision.enter is True


def test_entry_blocked_when_not_eligible() -> None:
    assert evaluate_entry(
        trade_eligible=False,
        model_score=0.9,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=0.8,
    ).enter is False


def test_entry_blocked_on_dev_sell() -> None:
    decision = evaluate_entry(
        trade_eligible=True,
        model_score=0.9,
        creator_sold=True,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=0.8,
    )
    assert decision.enter is False
    assert "dev sold early" in decision.reasons


def test_entry_blocked_on_low_model_score() -> None:
    assert evaluate_entry(
        trade_eligible=True,
        model_score=0.3,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=0.8,
    ).enter is False


def test_entry_blocked_on_high_concentration() -> None:
    assert evaluate_entry(
        trade_eligible=True,
        model_score=0.9,
        top_holder_share=0.5,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=0.8,
    ).enter is False


def test_entry_blocked_without_model_score() -> None:
    assert evaluate_entry(
        trade_eligible=True,
        model_score=None,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=0.8,
    ).enter is False


def test_entry_can_allow_missing_model_score_for_heuristic_experiments() -> None:
    config = PaperTradingConfig(
        require_model_score=False, require_expected_return_score=False
    )
    assert evaluate_entry(
        trade_eligible=True,
        model_score=None,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        config=config,
    ).enter is True


def test_entry_blocked_by_weak_momentum() -> None:
    decision = evaluate_entry(
        trade_eligible=True,
        model_score=0.9,
        net_sol_flow=8,
        bonding_curve_progress=0.45,
        expected_return_score=0.8,
    )
    assert decision.enter is False
    assert any("net SOL flow" in reason for reason in decision.reasons)
    assert any("bonding curve progress" in reason for reason in decision.reasons)


def test_return_gate_is_observational_by_default() -> None:
    # v3.2: the self-referential return model records scores but does not
    # gate entries (see PaperTradingConfig strategy notes).
    decision = evaluate_entry(
        trade_eligible=True,
        model_score=0.9,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=None,
    )
    assert decision.enter is True


def test_return_gate_still_blocks_when_explicitly_configured() -> None:
    strict = PaperTradingConfig(
        min_expected_return_score=0.55, require_expected_return_score=True
    )
    low = evaluate_entry(
        trade_eligible=True,
        model_score=0.9,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=0.2,
        config=strict,
    )
    assert low.enter is False
    assert any("expected return score" in reason for reason in low.reasons)

    missing = evaluate_entry(
        trade_eligible=True,
        model_score=0.9,
        net_sol_flow=25,
        bonding_curve_progress=0.7,
        expected_return_score=None,
        config=strict,
    )
    assert missing.enter is False
    assert "no expected return score available" in missing.reasons


# --- position simulation ---


def test_staged_exits_and_trailing_on_a_winner() -> None:
    # Entry 100 (+1.5% slippage -> 101.5). Crosses 1.15x/1.3x/1.5x; the v3
    # ladder sells the full position, so no trailing tranche remains.
    trade = simulate_position(100.0, [130, 160, 210, 145], CONFIG)

    assert trade.status == "closed"
    assert trade.fraction_sold == 1.0
    assert trade.realized_pnl_sol > 0
    assert trade.realized_multiple is not None and trade.realized_multiple > 1
    assert trade.max_unrealized_multiple > 2
    reasons = [e["reason"] for e in trade.exits]
    assert reasons == [
        "take_profit_1.15x",
        "take_profit_1.3x",
        "take_profit_1.5x",
    ]


def test_stop_loss_caps_the_downside() -> None:
    trade = simulate_position(100.0, [45], CONFIG)

    assert trade.status == "stopped"
    assert trade.fraction_sold == 1.0
    assert trade.realized_pnl_sol < 0
    assert trade.exits[0]["reason"] == "stop_loss"


def test_force_close_sells_remainder_at_last_price() -> None:
    # No exit triggers (between stop and 1.25x); force_close exits at the last price.
    series = [110, 120, 115]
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
    trade = simulate_position(100.0, [130, 120], CONFIG)

    assert trade.fraction_sold == 0.34
    assert trade.status == "open"
    assert trade.realized_pnl_sol > 0


# --- aggregation ---


def test_backtest_aggregates_closed_trades() -> None:
    winner = simulate_position(100.0, [130, 160, 210, 145], CONFIG)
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
