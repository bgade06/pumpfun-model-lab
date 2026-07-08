"""Realistic-execution exit sweep (Day 1 of the 7-day plan).

Differences vs exit_sweep.py:
- Exact bonding-curve execution costs instead of flat slippage:
  1% pump.fun fee per side + price impact = size / virtual_sol_reserves,
  where vSol is derived from market cap via the shared constant product
  (all curves start at 30 SOL / 1.073e9 tokens -> vSol = sqrt(mc * 32.19)).
- Latency-lagged entry: fill at the first observed trade >= LAG seconds
  after the signal, not at the signal-time price.
- Exit triggers fill at the NEXT observed trade price, not the trigger tick.
- Position-size grid (capacity read) + chronological walk-forward split.
"""

import asyncio
import json
from datetime import timedelta

from sqlalchemy import select

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import PaperTrade, TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType

MAX_HOLD_SECONDS = 21600
FEE_BPS = 100  # pump.fun protocol fee per side
PRIORITY_FEE_SOL = 0.0001  # per transaction
ENTRY_LAGS = (5.0, 15.0)
SIZES_SOL = (0.05, 0.5, 2.0)
K_CURVE = 30.0 * 1.073e9  # constant product in (SOL * whole tokens)

EXIT_GRID = {
    "v2_current_125_first": dict(
        ladder=((1.25, 0.25), (1.5, 0.25), (2.0, 0.25)), trail=0.30, stop=0.50
    ),
    "scalp_all_at_1.15x": dict(ladder=((1.15, 1.0),), trail=0.30, stop=0.25),
    "scalp_all_at_1.2x": dict(ladder=((1.2, 1.0),), trail=0.30, stop=0.30),
    "tight_ladder_115_13_15": dict(
        ladder=((1.15, 0.34), (1.3, 0.33), (1.5, 0.33)), trail=0.20, stop=0.30
    ),
    "trail_only_15": dict(ladder=(), trail=0.15, stop=0.30),
}


def vsol_of(mc: float) -> float:
    return (mc * (K_CURVE / 1e9)) ** 0.5 if mc > 0 else 1e9  # sqrt(mc*32.19)


def buy_fill(mc: float, size_sol: float) -> float:
    """Effective entry price after fee + curve impact."""
    return mc * (1 + FEE_BPS / 10_000) * (1 + size_sol / vsol_of(mc))


def sell_fill(mc: float, sell_value_sol: float) -> float:
    """Effective exit price after fee + curve impact for the SOL value sold."""
    return mc * (1 - FEE_BPS / 10_000) * (1 - sell_value_sol / vsol_of(mc))


def simulate(points, open_ts, cfg, size_sol, entry_lag):
    """points: list of (timestamp, market_cap). Returns dict or None (no fill)."""
    entry_idx = next(
        (i for i, (t, _) in enumerate(points)
         if (t - open_ts).total_seconds() >= entry_lag),
        None,
    )
    if entry_idx is None or entry_idx >= len(points) - 1:
        return None
    entry_mc = points[entry_idx][1]
    effective_entry = buy_fill(entry_mc, size_sol)
    quantity = size_sol / effective_entry

    ladder = list(cfg["ladder"])
    ladder_index = 0
    fraction_remaining = 1.0
    proceeds = 0.0
    n_exits = 0
    peak = entry_mc
    max_unrealized = 1.0
    prices = [p for _, p in points]

    def fill_exit(idx, fraction):
        nonlocal proceeds, fraction_remaining, n_exits
        fill_idx = min(idx + 1, len(prices) - 1)  # next-tick fill
        mc = prices[fill_idx]
        value = fraction * quantity * mc
        proceeds += fraction * quantity * sell_fill(mc, value)
        fraction_remaining -= fraction
        n_exits += 1

    status = "open"
    for i in range(entry_idx + 1, len(prices)):
        price = prices[i]
        peak = max(peak, price)
        multiple = price / effective_entry
        max_unrealized = max(max_unrealized, multiple)

        if multiple <= (1 - cfg["stop"]) and fraction_remaining > 0:
            fill_exit(i, fraction_remaining)
            status = "stopped"
            break
        while ladder_index < len(ladder) and multiple >= ladder[ladder_index][0]:
            fill_exit(i, ladder[ladder_index][1])
            ladder_index += 1
        if ladder_index >= len(ladder) and fraction_remaining > 1e-9:
            if price <= peak * (1 - cfg["trail"]):
                fill_exit(i, fraction_remaining)
                status = "trailing_exit"
                break

    if status == "open" and fraction_remaining > 1e-9:
        fill_exit(len(prices) - 1, fraction_remaining)  # max-hold force close
    status = "closed" if status in ("open", "trailing_exit") else status

    cost = (1 - fraction_remaining) * size_sol
    pnl = proceeds - cost - PRIORITY_FEE_SOL * (1 + n_exits)
    return {
        "status": status,
        "realized_pnl_sol": pnl,
        "pnl_pct": pnl / size_sol,
        "max_unrealized_multiple": max_unrealized,
    }


def bucketize(recs):
    from collections import defaultdict

    buckets = defaultdict(list)
    for r in recs:
        buckets[(int(r["alpha"]) // 10) * 10].append(r)
    out = []
    for start in sorted(buckets):
        g = buckets[start]
        pnls = [r["realized_pnl_sol"] for r in g]
        wins = sum(1 for p in pnls if p > 0)
        out.append(
            {
                "bucket": f"{start}-{start + 9}",
                "n": len(g),
                "win_rate": round(wins / len(g), 4),
                "total_pnl_sol": round(sum(pnls), 4),
                "avg_pnl_pct": round(
                    sum(r["pnl_pct"] for r in g) / len(g) * 100, 3
                ),
            }
        )
    return out


async def main():
    settings = Settings()
    db = Database(settings)
    async with db.sessions() as session:
        trades = (
            await session.execute(
                select(
                    PaperTrade.mint,
                    PaperTrade.opened_at,
                    PaperTrade.entry_alpha_score,
                )
                .where(PaperTrade.status.in_(("closed", "stopped")))
                .order_by(PaperTrade.opened_at.asc())
            )
        ).all()
        print(f"closed trades: {len(trades)}", flush=True)

        results = {}  # key -> list of rec
        for i, tr in enumerate(trades):
            end = tr.opened_at + timedelta(seconds=MAX_HOLD_SECONDS)
            rows = (
                await session.execute(
                    select(TokenEvent.event_timestamp, TokenEvent.market_cap_sol)
                    .where(
                        TokenEvent.mint == tr.mint,
                        TokenEvent.event_type == EventType.TRADE.value,
                        TokenEvent.market_cap_sol.is_not(None),
                        TokenEvent.event_timestamp >= tr.opened_at,
                        TokenEvent.event_timestamp <= end,
                    )
                    .order_by(TokenEvent.event_timestamp.asc())
                )
            ).all()
            points = [
                (t, float(mc)) for t, mc in rows if mc is not None and float(mc) > 0
            ]
            if len(points) < 2:
                continue
            for name, cfg in EXIT_GRID.items():
                for lag in ENTRY_LAGS:
                    for size in SIZES_SOL:
                        sim = simulate(points, tr.opened_at, cfg, size, lag)
                        if sim is None:
                            continue
                        sim["alpha"] = tr.entry_alpha_score
                        sim["seq"] = i
                        results.setdefault(
                            f"{name}|lag{lag:g}|size{size:g}", []
                        ).append(sim)
            if (i + 1) % 250 == 0:
                print(f"  {i + 1}/{len(trades)}", flush=True)

        out = {}
        for key, recs in results.items():
            out[key] = bucketize(recs)
        # walk-forward: chronological halves at size 0.05, lag 5
        half = len(trades) // 2
        for name in EXIT_GRID:
            key = f"{name}|lag5|size0.05"
            recs = results.get(key, [])
            out[f"WF_first_half|{name}"] = bucketize(
                [r for r in recs if r["seq"] < half]
            )
            out[f"WF_second_half|{name}"] = bucketize(
                [r for r in recs if r["seq"] >= half]
            )

    await db.close()
    print("===JSON===", flush=True)
    print(json.dumps(out, indent=1))


asyncio.run(main())
