"""Wallet intelligence: reputation scoring for creators and traders.

Wallet behaviour is the core edge of the system (see the vault's Wallet_Graph_AI
note). Two complementary scorers live here:

* ``score_creator_wallet`` — reputation of a token *creator*, from launch history
  and realized graduation / rug outcomes. Computable today from launches + labels.
* ``score_trader_wallet`` — smart-money vs dumper reputation of a *trader*, from
  how the wallet's buys perform and how it exits. Activates once trade ingestion
  populates buy/sell events; until then trader profiles are simply empty.

Both are pure functions returning explainable scores, so they unit-test without a
database and stay readable next to the screening/feature modules.
"""

from dataclasses import dataclass
from typing import Optional

# Minimum launches before a creator's graduation rate is treated as signal.
CREATOR_MIN_SAMPLE = 3
# Minimum tokens traded before a wallet's win rate is treated as signal.
TRADER_MIN_SAMPLE = 5


@dataclass(frozen=True)
class CreatorReputation:
    score: int  # 0-100, higher is more trustworthy
    band: str
    reasons: list[str]
    sample_size: int
    graduation_rate: Optional[float]
    rug_rate: Optional[float]


def score_creator_wallet(
    launch_count: int,
    graduated_count: int,
    rugged_count: int = 0,
    activity_span_seconds: float = 0.0,
) -> CreatorReputation:
    """Reputation for a creator wallet. Neutral 50 baseline; graduations raise it,
    rugs and high-velocity serial launching lower it."""
    reasons: list[str] = []

    if launch_count < CREATOR_MIN_SAMPLE:
        return CreatorReputation(
            score=50,
            band="limited_evidence",
            reasons=[f"only {launch_count} observed launch(es)"],
            sample_size=launch_count,
            graduation_rate=(graduated_count / launch_count) if launch_count else None,
            rug_rate=(rugged_count / launch_count) if launch_count else None,
        )

    graduation_rate = graduated_count / launch_count
    rug_rate = rugged_count / launch_count

    score = 50.0
    score += 45 * graduation_rate
    score -= 45 * rug_rate

    if graduated_count == 0:
        score -= 15
        reasons.append(f"no graduation across {launch_count} launches")
    else:
        reasons.append(f"{graduated_count}/{launch_count} launches graduated")

    if rugged_count > 0:
        reasons.append(f"{rugged_count}/{launch_count} launches rugged")

    # Launch velocity: many launches packed into a short span is spam-like.
    if launch_count >= 5 and 0 < activity_span_seconds <= 3600:
        score -= 15
        reasons.append("high launch velocity within one hour")

    score_int = max(0, min(100, round(score)))

    if rug_rate >= 0.3:
        band = "serial_rugger"
    elif graduation_rate >= 0.2:
        band = "proven"
    elif graduated_count >= 1:
        band = "promising"
    else:
        band = "serial_launcher"

    return CreatorReputation(
        score=score_int,
        band=band,
        reasons=reasons,
        sample_size=launch_count,
        graduation_rate=round(graduation_rate, 6),
        rug_rate=round(rug_rate, 6),
    )


@dataclass(frozen=True)
class TraderReputation:
    smart_money_score: int  # 0-100, picks winners early
    rug_score: int  # 0-100, dumps on holders
    band: str
    reasons: list[str]
    tokens_traded: int
    winners_bought: int
    early_entries: int
    dumps: int


def score_trader_wallet(
    tokens_traded: int,
    winners_bought: int,
    early_entries: int,
    dumps: int,
) -> TraderReputation:
    """Smart-money vs dumper reputation for a trading wallet.

    ``winners_bought`` = tokens bought that later graduated; ``early_entries`` =
    tokens entered in their early window; ``dumps`` = tokens the wallet exited
    sharply (sell-heavy / pre-peak).
    """
    if tokens_traded < TRADER_MIN_SAMPLE:
        return TraderReputation(
            smart_money_score=50,
            rug_score=0,
            band="limited_evidence",
            reasons=[f"only {tokens_traded} token(s) traded"],
            tokens_traded=tokens_traded,
            winners_bought=winners_bought,
            early_entries=early_entries,
            dumps=dumps,
        )

    win_rate = winners_bought / tokens_traded
    early_rate = early_entries / tokens_traded
    dump_rate = dumps / tokens_traded

    smart = 50.0 + 35 * win_rate + 15 * early_rate
    smart_int = max(0, min(100, round(smart)))
    rug_int = max(0, min(100, round(100 * dump_rate)))

    reasons = [
        f"{winners_bought}/{tokens_traded} buys graduated",
        f"{early_entries}/{tokens_traded} early entries",
    ]
    if dumps:
        reasons.append(f"{dumps}/{tokens_traded} sharp exits")

    if dump_rate >= 0.5:
        band = "dumper"
    elif win_rate >= 0.25 and early_rate >= 0.25:
        band = "smart_money"
    elif win_rate >= 0.15:
        band = "profitable"
    else:
        band = "neutral"

    return TraderReputation(
        smart_money_score=smart_int,
        rug_score=rug_int,
        band=band,
        reasons=reasons,
        tokens_traded=tokens_traded,
        winners_bought=winners_bought,
        early_entries=early_entries,
        dumps=dumps,
    )
