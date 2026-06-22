"""Composite alpha score — the vault's MVP_Spec scoring, assembled.

    alpha_score = creator_score + early_buyer_score + holder_growth_score
                + buy_pressure_score + bonding_curve_score
                - rug_risk_score - concentration_penalty

Combines the signals we already compute (creator reputation, trade flow, holder
distribution, bonding progress, structural risk, sniper involvement) into one
explainable 0-100 score plus the MVP alert rule. Pure and testable; no DB.
"""

from dataclasses import dataclass, field
from typing import Optional

from pumpfun_intelligence.token_state import TokenTradeState
from pumpfun_intelligence.wallets import CreatorReputation

# MVP_Spec alert rule thresholds.
ALERT_MIN_ALPHA = 80
ALERT_MAX_RUG = 30
ALERT_MAX_TOP_HOLDER_SHARE = 0.35
# Don't chase tokens that already ran far before we'd act.
ALERT_MAX_MARKET_CAP_SOL = 200.0
# Concentration is only meaningful once a few holders exist.
CONCENTRATION_MIN_HOLDERS = 5


@dataclass(frozen=True)
class AlphaScore:
    score: int  # 0-100
    rug_risk: int  # 0-100 (higher = riskier)
    components: dict[str, float]
    reasons: list[str]
    warnings: list[str] = field(default_factory=list)
    alert_eligible: bool = False


def compute_alpha_score(
    *,
    creator: CreatorReputation,
    trade_state: TokenTradeState,
    structural_risk_score: int,
    sniper_buyers: int = 0,
    market_cap_sol: Optional[float] = None,
    feed_healthy: bool = True,
    alert_min_score: int = ALERT_MIN_ALPHA,
) -> AlphaScore:
    reasons: list[str] = []
    warnings: list[str] = []

    # --- positive components (sum caps at 100) ---
    # Creator reputation (0-25): a proven creator is the strongest prior.
    creator_score = round(creator.score / 100 * 25, 2)
    if creator.band == "proven":
        reasons.append("proven creator (graduates repeatedly)")
    elif creator.band in {"serial_launcher", "serial_rugger"}:
        warnings.append(f"creator band: {creator.band}")

    # Early-buyer quality (0-20): diverse, real buyers — penalized by snipers.
    diversity = min(trade_state.unique_buyers, 40) / 40 * 20
    sniper_drag = min(sniper_buyers, 20) / 20 * 12
    early_buyer_score = round(max(0.0, diversity - sniper_drag), 2)
    if trade_state.unique_buyers >= 20:
        reasons.append(f"{trade_state.unique_buyers} unique buyers")
    if sniper_buyers >= 3:
        warnings.append(f"{sniper_buyers} known sniper/dumper wallets buying")

    # Holder growth (0-15).
    holder_growth_score = round(min(trade_state.estimated_holders, 50) / 50 * 15, 2)

    # Buy pressure (0-20): net SOL inflow + buy-dominant flow.
    buy_pressure_score = 0.0
    if trade_state.net_sol_flow > 0:
        buy_pressure_score += 10
        reasons.append("net SOL inflow")
    if trade_state.buy_count > trade_state.sell_count and trade_state.trade_count >= 5:
        buy_pressure_score += 10
        reasons.append("buy-dominant flow")

    # Bonding curve momentum (0-20).
    progress = float(trade_state.latest_bonding_curve_progress or 0)
    bonding_curve_score = round(progress * 20, 2)
    if progress >= 0.5:
        reasons.append(f"bonding curve {progress:.0%} complete")

    # --- penalties ---
    rug_risk_score = int(structural_risk_score)
    if trade_state.creator_sold:
        rug_risk_score = min(100, rug_risk_score + 40)
        warnings.append("creator sold (dev dump)")
    if sniper_buyers >= 5:
        rug_risk_score = min(100, rug_risk_score + 15)
    rug_penalty = rug_risk_score / 100 * 35

    concentration_penalty = 0.0
    top = trade_state.top_holder_share
    if top is not None and trade_state.estimated_holders >= CONCENTRATION_MIN_HOLDERS:
        if top >= 0.5:
            concentration_penalty = 25
            warnings.append(f"top wallet holds {top:.0%}")
        elif top >= 0.3:
            concentration_penalty = 15
            warnings.append(f"top wallet holds {top:.0%}")

    components = {
        "creator_score": creator_score,
        "early_buyer_score": early_buyer_score,
        "holder_growth_score": holder_growth_score,
        "buy_pressure_score": buy_pressure_score,
        "bonding_curve_score": bonding_curve_score,
        "rug_penalty": -round(rug_penalty, 2),
        "concentration_penalty": -concentration_penalty,
    }
    raw = (
        creator_score
        + early_buyer_score
        + holder_growth_score
        + buy_pressure_score
        + bonding_curve_score
        - rug_penalty
        - concentration_penalty
    )
    score = max(0, min(100, round(raw)))

    if not reasons:
        reasons.append("no strong positive signals yet")

    alert_eligible = (
        score >= alert_min_score
        and rug_risk_score <= ALERT_MAX_RUG
        and (top is None or top < ALERT_MAX_TOP_HOLDER_SHARE)
        and (market_cap_sol is None or market_cap_sol <= ALERT_MAX_MARKET_CAP_SOL)
        and feed_healthy
        and not trade_state.creator_sold
    )

    return AlphaScore(
        score=score,
        rug_risk=rug_risk_score,
        components=components,
        reasons=reasons,
        warnings=warnings,
        alert_eligible=alert_eligible,
    )
