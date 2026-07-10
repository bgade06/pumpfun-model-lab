"""Paper-trading engine.

Implements the vault's Risk_Rules / Prompt_05 spec as pure, testable logic:
configurable position sizing, entry filters, slippage + priority-fee assumptions,
staged take-profit exits (25% at 2x / 3x / 5x) with a trailing stop on the final
tranche, and a hard stop-loss. No real orders are ever placed — this mirrors the
execution path so strategies can be validated before any capital is risked.

Prices use the bonding-curve market cap as a proxy. The engine is dependency-free
and activates fully once trade ingestion supplies a real price series; until then
backtests simply find no closable positions.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional


@dataclass(frozen=True)
class PaperTradingConfig:
    # Strategy identity for dashboards and future A/B paper experiments.
    # v3 (2026-07-01): tight ladder from the realistic-cost exit sweep — the
    # only config ~breakeven whole-sample and net-positive in the recent half
    # (see vault 05_Trading_Logs/2026-07-01_Exit_Sweep.md).
    # v3.1 (2026-07-07): entry-gate sweep over 12,383 tokens — alpha floor 75
    # (same tokens entered EARLIER beat waiting for 80; buckets self-measure),
    # return-score floor 0.45 (gate trained on zombie-era data, loosened not
    # removed), net-flow/model gates confirmed and kept.
    # v3.2 (2026-07-10): expected-return gate demoted to OBSERVATIONAL. It is
    # self-referential (trains on our own closed trades), so a losing streak
    # tightens it until the funnel chokes shut (14->4->1 entries/day), and its
    # strict band underperformed its loose band live. Scores are still
    # computed and recorded per entry for a post-hoc verdict at n>=100.
    strategy_name: str = "tight_scalp_v3_2"
    # Position sizing starts tiny per the vault's progression (paper first).
    max_position_sol: float = 0.05
    # Per-side execution cost: 1% pump.fun fee + bonding-curve impact
    # (~size/vSol, ≈0.1% at 0.05 SOL) + latency-drift allowance. The old flat
    # 300 bps overstated measured costs ~3x at this position size.
    slippage_bps: int = 150
    priority_fee_sol: float = 0.0001
    stop_loss_drawdown: float = 0.3  # exit remainder if down 30% from entry
    # (multiple, fraction_of_position) staged take-profits. Rungs sit inside
    # the observed ~1.3-1.4x average peak so winners actually get harvested.
    take_profit_ladder: tuple[tuple[float, float], ...] = (
        (1.15, 0.34),
        (1.3, 0.33),
        (1.5, 0.33),
    )
    trailing_stop_drawdown: float = 0.2  # final tranche trails 20% off peak
    min_alpha_score: int = 75
    min_net_sol_flow: float = 20.0
    min_bonding_curve_progress: float = 0.6
    min_model_score: float = 0.5  # graduation-probability entry threshold
    require_model_score: bool = True
    min_expected_return_score: float = 0.0  # observational only, see v3.2 note
    require_expected_return_score: bool = False
    max_top_holder_share: float = 0.35


# Immutable default shared across calls (frozen dataclass).
DEFAULT_CONFIG = PaperTradingConfig()


@dataclass(frozen=True)
class EntryDecision:
    enter: bool
    reasons: list[str]


def evaluate_entry(
    *,
    trade_eligible: bool,
    model_score: Optional[float],
    creator_sold: bool = False,
    top_holder_share: Optional[float] = None,
    net_sol_flow: Optional[float | Decimal] = None,
    bonding_curve_progress: Optional[float | Decimal] = None,
    expected_return_score: Optional[float] = None,
    config: Optional[PaperTradingConfig] = None,
) -> EntryDecision:
    """Apply the vault's entry filters. All must pass to enter."""
    config = config or DEFAULT_CONFIG
    reasons: list[str] = []
    if not trade_eligible:
        reasons.append("token not trade-eligible from screening")
    if creator_sold:
        reasons.append("dev sold early")
    if top_holder_share is not None and top_holder_share >= config.max_top_holder_share:
        reasons.append(f"top holder concentration {top_holder_share:.0%} too high")
    if net_sol_flow is None or float(net_sol_flow) < config.min_net_sol_flow:
        value = "missing" if net_sol_flow is None else f"{float(net_sol_flow):.2f}"
        reasons.append(
            f"net SOL flow {value} below {config.min_net_sol_flow:.2f}"
        )
    if (
        bonding_curve_progress is None
        or float(bonding_curve_progress) < config.min_bonding_curve_progress
    ):
        value = (
            "missing"
            if bonding_curve_progress is None
            else f"{float(bonding_curve_progress):.0%}"
        )
        reasons.append(
            f"bonding curve progress {value} below "
            f"{config.min_bonding_curve_progress:.0%}"
        )
    if model_score is not None and model_score < config.min_model_score:
        reasons.append(f"model score {model_score:.2f} below {config.min_model_score:.2f}")
    if config.require_model_score and model_score is None:
        reasons.append("no model score available")
    if (
        expected_return_score is not None
        and expected_return_score < config.min_expected_return_score
    ):
        reasons.append(
            f"expected return score {expected_return_score:.2f} below "
            f"{config.min_expected_return_score:.2f}"
        )
    if config.require_expected_return_score and expected_return_score is None:
        reasons.append("no expected return score available")
    enter = not reasons
    if enter:
        reasons.append("passed all entry filters")
    return EntryDecision(enter=enter, reasons=reasons)


@dataclass(frozen=True)
class SimulatedTrade:
    position_sol: float
    realized_pnl_sol: float
    realized_multiple: Optional[float]
    fraction_sold: float
    max_unrealized_multiple: float
    max_drawdown: float
    status: str  # "stopped" | "trailing_exit" | "closed" | "open"
    exits: list[dict] = field(default_factory=list)


def _sell_price(price: float, slippage_bps: int) -> float:
    return price * (1 - slippage_bps / 10_000)


def _buy_price(price: float, slippage_bps: int) -> float:
    return price * (1 + slippage_bps / 10_000)


def simulate_position(
    entry_price: float,
    price_series: list[float],
    config: Optional[PaperTradingConfig] = None,
    force_close: bool = False,
) -> SimulatedTrade:
    """Simulate one position over a forward price series and return realized PnL.

    Staged take-profits fire as multiples are reached; the final tranche rides
    behind a trailing stop; a hard stop-loss closes everything on a deep drawdown.
    ``force_close`` sells any remainder at the last observed price (used when a
    paper position exceeds its max hold).
    """
    config = config or DEFAULT_CONFIG
    effective_entry = _buy_price(entry_price, config.slippage_bps)
    position = config.max_position_sol
    quantity = position / effective_entry if effective_entry > 0 else 0.0

    fraction_remaining = 1.0
    proceeds = 0.0
    exits: list[dict] = []
    ladder = list(config.take_profit_ladder)
    ladder_index = 0
    peak = entry_price
    max_unrealized = 1.0
    max_drawdown = 0.0
    status = "open"

    def record_exit(reason: str, fraction: float, price: float) -> None:
        nonlocal proceeds, fraction_remaining
        sell = _sell_price(price, config.slippage_bps)
        proceeds += fraction * quantity * sell
        fraction_remaining -= fraction
        exits.append(
            {
                "reason": reason,
                "fraction": round(fraction, 4),
                "multiple": round(price / effective_entry, 4),
            }
        )

    for price in price_series:
        peak = max(peak, price)
        multiple = price / effective_entry if effective_entry > 0 else 0.0
        max_unrealized = max(max_unrealized, multiple)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - price) / peak)

        # Hard stop-loss closes the whole remaining position.
        if multiple <= (1 - config.stop_loss_drawdown) and fraction_remaining > 0:
            record_exit("stop_loss", fraction_remaining, price)
            status = "stopped"
            break

        # Staged take-profits.
        while ladder_index < len(ladder) and multiple >= ladder[ladder_index][0]:
            _, fraction = ladder[ladder_index]
            record_exit(f"take_profit_{ladder[ladder_index][0]:g}x", fraction, price)
            ladder_index += 1

        # Trailing stop on the final tranche once the ladder is exhausted.
        if ladder_index >= len(ladder) and fraction_remaining > 0:
            if price <= peak * (1 - config.trailing_stop_drawdown):
                record_exit("trailing_stop", fraction_remaining, price)
                status = "trailing_exit"
                break

    if force_close and status == "open" and fraction_remaining > 1e-9 and price_series:
        record_exit("max_hold", fraction_remaining, price_series[-1])
        status = "closed"

    if status == "open" and fraction_remaining <= 1e-9:
        status = "closed"

    cost_sold = (1 - fraction_remaining) * position
    realized_pnl = proceeds - cost_sold - (config.priority_fee_sol if exits else 0.0)
    realized_multiple = (proceeds / cost_sold) if cost_sold > 1e-12 else None

    return SimulatedTrade(
        position_sol=position,
        realized_pnl_sol=round(realized_pnl, 8),
        realized_multiple=round(realized_multiple, 4) if realized_multiple is not None else None,
        fraction_sold=round(1 - fraction_remaining, 4),
        max_unrealized_multiple=round(max_unrealized, 4),
        max_drawdown=round(max_drawdown, 4),
        status=status,
        exits=exits,
    )


def expectancy_by_alpha_bucket(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group closed paper trades into 10-point alpha buckets with expectancy stats.

    The decision instrument: does a higher entry alpha actually produce better
    realized outcomes, and is any bucket net-positive? If every bucket is negative
    (or higher alpha isn't better), the entry signal has no tradeable edge.
    """
    closed = [r for r in records if r.get("status") in ("closed", "stopped")]
    buckets: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for record in closed:
        score = int(record.get("entry_alpha_score", 0))
        buckets[(score // 10) * 10].append(record)

    out: list[dict[str, Any]] = []
    for start in sorted(buckets):
        group = buckets[start]
        pnls = [float(r.get("realized_pnl_sol") or 0) for r in group]
        mults = [
            float(r["realized_multiple"])
            for r in group
            if r.get("realized_multiple") is not None
        ]
        peaks = [
            float(r["max_unrealized_multiple"])
            for r in group
            if r.get("max_unrealized_multiple") is not None
        ]
        wins = sum(1 for p in pnls if p > 0)
        n = len(group)
        out.append(
            {
                "alpha_bucket": f"{start}-{start + 9}",
                "trades": n,
                "win_rate": round(wins / n, 4),
                "total_pnl_sol": round(sum(pnls), 6),
                "avg_pnl_sol": round(sum(pnls) / n, 6),
                "avg_realized_multiple": round(sum(mults) / len(mults), 4) if mults else None,
                "avg_peak_multiple": round(sum(peaks) / len(peaks), 4) if peaks else None,
            }
        )
    return out


def backtest(trades: list[SimulatedTrade]) -> dict:
    """Aggregate simulated trades into a performance report."""
    closed = [t for t in trades if t.fraction_sold > 0]
    n = len(closed)
    if not n:
        return {
            "trades": 0,
            "note": "no closable simulated positions yet (needs a price series)",
        }
    total_pnl = sum(t.realized_pnl_sol for t in closed)
    wins = [t for t in closed if t.realized_pnl_sol > 0]
    return {
        "trades": n,
        "total_pnl_sol": round(total_pnl, 6),
        "win_rate": round(len(wins) / n, 4),
        "avg_pnl_sol": round(total_pnl / n, 8),
        "avg_realized_multiple": round(
            sum(t.realized_multiple for t in closed if t.realized_multiple is not None)
            / max(1, sum(1 for t in closed if t.realized_multiple is not None)),
            4,
        ),
        "best_multiple": round(max(t.max_unrealized_multiple for t in closed), 4),
    }
