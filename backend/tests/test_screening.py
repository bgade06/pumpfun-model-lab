from decimal import Decimal

from pumpfun_intelligence.screening import assess_structural_risk
from pumpfun_intelligence.token_state import TokenTradeState


def make_state(**overrides) -> TokenTradeState:
    defaults = dict(
        trade_count=20,
        buy_count=15,
        sell_count=5,
        unique_wallets=18,
        unique_buyers=16,
        unique_sellers=5,
        estimated_holders=15,
        buy_sol_volume=Decimal("30"),
        sell_sol_volume=Decimal("8"),
        sol_volume=Decimal("38"),
        net_sol_flow=Decimal("22"),
        buy_sell_count_ratio=3.0,
        top_holder_share=0.2,
        top5_holder_share=0.5,
        latest_market_cap_sol=Decimal("60"),
        peak_market_cap_sol=Decimal("65"),
        market_cap_growth=2.0,
        latest_bonding_curve_progress=Decimal("0.4"),
        creator_sold=False,
        creator_sell_sol=Decimal("0"),
        last_trade_at=None,
    )
    defaults.update(overrides)
    return TokenTradeState(**defaults)


def test_repeat_creator_pattern_is_high_structural_risk() -> None:
    result = assess_structural_risk(
        creator_launch_count=12,
        creator_graduated_count=0,
        identical_launch_count=10,
        creator_activity_span_seconds=900,
    )

    assert result.score == 100
    assert result.band == "high_structural_risk"
    assert result.trade_eligible is False
    assert len(result.reasons) == 4


def test_single_launch_is_not_promoted_to_opportunity() -> None:
    result = assess_structural_risk(
        creator_launch_count=1,
        creator_graduated_count=0,
        identical_launch_count=1,
        creator_activity_span_seconds=0,
    )

    assert result.score == 0
    assert result.band == "limited_evidence"
    assert result.trade_eligible is False
    assert result.data_completeness == 0.35


def test_moderate_repeat_activity_is_caution() -> None:
    result = assess_structural_risk(
        creator_launch_count=3,
        creator_graduated_count=1,
        identical_launch_count=3,
        creator_activity_span_seconds=7200,
    )

    assert result.score == 30
    assert result.band == "caution"


def test_clean_token_with_strong_flow_is_trade_eligible() -> None:
    result = assess_structural_risk(
        creator_launch_count=1,
        creator_graduated_count=0,
        identical_launch_count=1,
        creator_activity_span_seconds=0,
        trade_state=make_state(),
    )

    assert result.band == "limited_evidence"
    assert result.trade_eligible is True
    assert result.data_completeness == 0.65
    assert "buy/sell flow" not in result.missing_signals


def test_creator_sell_blocks_eligibility_and_adds_risk() -> None:
    result = assess_structural_risk(
        creator_launch_count=1,
        creator_graduated_count=0,
        identical_launch_count=1,
        creator_activity_span_seconds=0,
        trade_state=make_state(creator_sold=True, creator_sell_sol=Decimal("5")),
    )

    assert result.trade_eligible is False
    assert result.score >= 40
    assert any("dev dump" in reason for reason in result.reasons)


def test_high_concentration_blocks_eligibility() -> None:
    result = assess_structural_risk(
        creator_launch_count=1,
        creator_graduated_count=0,
        identical_launch_count=1,
        creator_activity_span_seconds=0,
        trade_state=make_state(top_holder_share=0.55, top5_holder_share=0.9),
    )

    assert result.trade_eligible is False
    assert any("top wallet holds" in reason for reason in result.reasons)


def test_early_single_holder_concentration_is_not_penalized() -> None:
    # First buyer trivially holds 100%; with too few holders this is not a risk.
    result = assess_structural_risk(
        creator_launch_count=1,
        creator_graduated_count=0,
        identical_launch_count=1,
        creator_activity_span_seconds=0,
        trade_state=make_state(
            trade_count=2,
            buy_count=2,
            sell_count=0,
            estimated_holders=2,
            unique_wallets=2,
            top_holder_share=1.0,
        ),
    )

    assert not any("top wallet holds" in reason for reason in result.reasons)
    # Too few trades/holders to be eligible, but not flagged as concentrated risk.
    assert result.trade_eligible is False
