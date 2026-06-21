from dataclasses import dataclass
from typing import Optional

from pumpfun_intelligence.token_state import TokenTradeState

# Eligibility gate is deliberately conservative: paper-trading-first, strict filters.
MIN_TRADES_FOR_ELIGIBILITY = 10
MIN_HOLDERS_FOR_ELIGIBILITY = 10
MAX_TOP_HOLDER_SHARE = 0.35
# Concentration is only informative once a few holders exist; at launch the first
# buyer trivially holds ~100% of supply, which is not a risk signal.
CONCENTRATION_RISK_MIN_HOLDERS = 5


@dataclass(frozen=True)
class StructuralRiskAssessment:
    score: int
    band: str
    reasons: list[str]
    missing_signals: list[str]
    data_completeness: float
    trade_eligible: bool = False


def assess_structural_risk(
    creator_launch_count: int,
    creator_graduated_count: int,
    identical_launch_count: int,
    creator_activity_span_seconds: float,
    trade_state: Optional[TokenTradeState] = None,
) -> StructuralRiskAssessment:
    score = 0
    reasons: list[str] = []

    if creator_launch_count >= 10:
        score += 35
        reasons.append(f"creator has {creator_launch_count} observed launches")
    elif creator_launch_count >= 5:
        score += 25
        reasons.append(f"creator has {creator_launch_count} observed launches")
    elif creator_launch_count >= 3:
        score += 15
        reasons.append(f"creator has {creator_launch_count} observed launches")

    if creator_launch_count >= 5 and creator_graduated_count == 0:
        score += 25
        reasons.append("no observed graduation across repeat launches")

    if identical_launch_count >= 5:
        score += 25
        reasons.append(f"same creator repeated this name/symbol {identical_launch_count} times")
    elif identical_launch_count >= 3:
        score += 15
        reasons.append(f"same creator repeated this name/symbol {identical_launch_count} times")

    if creator_launch_count >= 5 and creator_activity_span_seconds <= 3600:
        score += 15
        reasons.append("high creator launch velocity within one hour")

    # Trade-derived signals are only available once trade ingestion is on and a
    # window of activity has been observed. Without them we keep the original
    # structural-only behaviour (data_completeness 0.35, no trade eligibility).
    missing_signals = [
        "buy/sell flow",
        "holder concentration",
        "dev sell behavior",
        "wallet clusters",
        "realized outcomes",
    ]
    data_completeness = 0.35
    has_trade_signals = trade_state is not None and trade_state.has_trades

    if has_trade_signals:
        assert trade_state is not None  # narrowed by has_trade_signals
        data_completeness = 0.65
        missing_signals = ["wallet clusters", "realized outcomes"]

        if trade_state.creator_sold:
            score += 40
            reasons.append("creator wallet sold during window (dev dump signal)")

        if (
            trade_state.estimated_holders >= CONCENTRATION_RISK_MIN_HOLDERS
            and trade_state.top_holder_share is not None
        ):
            if trade_state.top_holder_share >= 0.5:
                score += 25
                reasons.append(
                    f"top wallet holds {trade_state.top_holder_share:.0%} of net supply"
                )
            elif trade_state.top_holder_share >= 0.3:
                score += 15
                reasons.append(
                    f"top wallet holds {trade_state.top_holder_share:.0%} of net supply"
                )

        if trade_state.net_sol_flow < 0:
            score += 15
            reasons.append("net SOL outflow over observation window")

        if trade_state.sell_count > trade_state.buy_count and trade_state.trade_count >= 5:
            score += 10
            reasons.append("sell-dominant trade flow")

    score = min(score, 100)
    if score >= 60:
        band = "high_structural_risk"
    elif score >= 30:
        band = "caution"
    else:
        band = "limited_evidence"

    if not reasons:
        reasons.append("no repeat-creator structural warning observed yet")

    trade_eligible = False
    if has_trade_signals:
        assert trade_state is not None
        trade_eligible = (
            band == "limited_evidence"
            and trade_state.trade_count >= MIN_TRADES_FOR_ELIGIBILITY
            and trade_state.estimated_holders >= MIN_HOLDERS_FOR_ELIGIBILITY
            and not trade_state.creator_sold
            and trade_state.top_holder_share is not None
            and trade_state.top_holder_share < MAX_TOP_HOLDER_SHARE
            and trade_state.net_sol_flow > 0
        )

    return StructuralRiskAssessment(
        score=score,
        band=band,
        reasons=reasons,
        missing_signals=missing_signals,
        data_completeness=data_completeness,
        trade_eligible=trade_eligible,
    )
