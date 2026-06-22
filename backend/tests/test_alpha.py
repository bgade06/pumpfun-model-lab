from decimal import Decimal

from pumpfun_intelligence.alpha import compute_alpha_score
from pumpfun_intelligence.token_state import TokenTradeState
from pumpfun_intelligence.wallets import CreatorReputation


def creator(score: int = 80, band: str = "proven") -> CreatorReputation:
    return CreatorReputation(
        score=score, band=band, reasons=[], sample_size=5,
        graduation_rate=0.4, rug_rate=0.0,
    )


def state(**overrides) -> TokenTradeState:
    defaults = dict(
        trade_count=40, buy_count=30, sell_count=10,
        unique_wallets=35, unique_buyers=32, unique_sellers=8,
        estimated_holders=30,
        buy_sol_volume=Decimal("40"), sell_sol_volume=Decimal("8"),
        sol_volume=Decimal("48"), net_sol_flow=Decimal("32"),
        buy_sell_count_ratio=3.0, top_holder_share=0.12, top5_holder_share=0.4,
        latest_market_cap_sol=Decimal("60"), peak_market_cap_sol=Decimal("70"),
        market_cap_growth=2.0, latest_bonding_curve_progress=Decimal("0.6"),
        creator_sold=False, creator_sell_sol=Decimal("0"), last_trade_at=None,
    )
    defaults.update(overrides)
    return TokenTradeState(**defaults)


def test_strong_token_scores_high_and_alerts() -> None:
    a = compute_alpha_score(
        creator=creator(score=90),
        trade_state=state(estimated_holders=50, latest_bonding_curve_progress=Decimal("0.85")),
        structural_risk_score=0, sniper_buyers=0, market_cap_sol=60.0,
    )
    assert a.score >= 80
    assert a.rug_risk <= 30
    assert a.alert_eligible is True


def test_creator_sold_blocks_alert_and_warns() -> None:
    a = compute_alpha_score(
        creator=creator(), trade_state=state(creator_sold=True, creator_sell_sol=Decimal("5")),
        structural_risk_score=0, market_cap_sol=60.0,
    )
    assert a.alert_eligible is False
    assert any("dev dump" in w for w in a.warnings)
    assert a.rug_risk >= 40


def test_high_concentration_penalized_and_blocks_alert() -> None:
    a = compute_alpha_score(
        creator=creator(), trade_state=state(top_holder_share=0.55, top5_holder_share=0.9),
        structural_risk_score=0, market_cap_sol=60.0,
    )
    assert a.alert_eligible is False
    assert a.components["concentration_penalty"] < 0


def test_sniper_dominated_drags_score() -> None:
    clean = compute_alpha_score(creator=creator(), trade_state=state(), structural_risk_score=0)
    sniped = compute_alpha_score(
        creator=creator(), trade_state=state(), structural_risk_score=0, sniper_buyers=15
    )
    assert sniped.score < clean.score
    assert any("sniper" in w for w in sniped.warnings)


def test_no_trades_scores_low_no_alert() -> None:
    empty = TokenTradeState(
        trade_count=0, buy_count=0, sell_count=0, unique_wallets=0, unique_buyers=0,
        unique_sellers=0, estimated_holders=0, buy_sol_volume=Decimal(0),
        sell_sol_volume=Decimal(0), sol_volume=Decimal(0), net_sol_flow=Decimal(0),
        buy_sell_count_ratio=None, top_holder_share=None, top5_holder_share=None,
        latest_market_cap_sol=None, peak_market_cap_sol=None, market_cap_growth=None,
        latest_bonding_curve_progress=None, creator_sold=False, creator_sell_sol=Decimal(0),
        last_trade_at=None,
    )
    a = compute_alpha_score(creator=creator(score=50, band="limited_evidence"),
                            trade_state=empty, structural_risk_score=0)
    assert a.score < 80
    assert a.alert_eligible is False


def test_market_cap_too_high_blocks_alert() -> None:
    a = compute_alpha_score(
        creator=creator(), trade_state=state(), structural_risk_score=0,
        sniper_buyers=0, market_cap_sol=500.0,
    )
    assert a.alert_eligible is False  # ran too far to chase
