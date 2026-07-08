"""Exit-policy sweep over the recorded closed paper trades.

For every closed/stopped paper trade, rebuild its post-entry price series
(trade-event market caps within the max-hold window) and re-simulate the
position under a grid of alternative exit configs. Answers: is there an exit
policy under which any alpha bucket is net-positive?
"""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import select

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import PaperTrade, TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.paper_trading import (
    DEFAULT_CONFIG,
    expectancy_by_alpha_bucket,
    simulate_position,
)

MAX_HOLD_SECONDS = 21600  # match paper_max_hold_seconds

EXIT_GRID = {
    "v1_orig_2x_first": dict(
        take_profit_ladder=((2.0, 0.25), (3.0, 0.25), (5.0, 0.25)),
        trailing_stop_drawdown=0.30, stop_loss_drawdown=0.50,
    ),
    "v2_current_125_first": dict(
        take_profit_ladder=((1.25, 0.25), (1.5, 0.25), (2.0, 0.25)),
        trailing_stop_drawdown=0.30, stop_loss_drawdown=0.50,
    ),
    "scalp_all_at_1.2x": dict(
        take_profit_ladder=((1.2, 1.0),),
        trailing_stop_drawdown=0.30, stop_loss_drawdown=0.30,
    ),
    "scalp_all_at_1.15x": dict(
        take_profit_ladder=((1.15, 1.0),),
        trailing_stop_drawdown=0.30, stop_loss_drawdown=0.25,
    ),
    "half_at_1.3_trail20": dict(
        take_profit_ladder=((1.3, 0.5),),
        trailing_stop_drawdown=0.20, stop_loss_drawdown=0.35,
    ),
    "tight_ladder_115_13_15": dict(
        take_profit_ladder=((1.15, 0.34), (1.3, 0.33), (1.5, 0.33)),
        trailing_stop_drawdown=0.20, stop_loss_drawdown=0.30,
    ),
    "trail_only_15": dict(
        take_profit_ladder=(),
        trailing_stop_drawdown=0.15, stop_loss_drawdown=0.30,
    ),
    "trail_only_25": dict(
        take_profit_ladder=(),
        trailing_stop_drawdown=0.25, stop_loss_drawdown=0.40,
    ),
}

SLIPPAGES_BPS = (300, 100)


async def load_closed_trades(session):
    rows = (
        await session.execute(
            select(
                PaperTrade.mint,
                PaperTrade.opened_at,
                PaperTrade.entry_market_cap_sol,
                PaperTrade.entry_alpha_score,
            ).where(PaperTrade.status.in_(("closed", "stopped")))
        )
    ).all()
    return [r for r in rows if r.entry_market_cap_sol is not None]


async def price_series(session, mint, opened_at):
    end = opened_at + timedelta(seconds=MAX_HOLD_SECONDS)
    rows = (
        await session.execute(
            select(TokenEvent.market_cap_sol)
            .where(
                TokenEvent.mint == mint,
                TokenEvent.event_type == EventType.TRADE.value,
                TokenEvent.market_cap_sol.is_not(None),
                TokenEvent.event_timestamp >= opened_at,
                TokenEvent.event_timestamp <= end,
            )
            .order_by(TokenEvent.event_timestamp.asc())
        )
    ).all()
    return [float(r[0]) for r in rows if r[0] is not None]


async def main():
    settings = Settings()
    db = Database(settings)
    results = {}
    async with db.sessions() as session:
        trades = await load_closed_trades(session)
        print(f"closed trades loaded: {len(trades)}", flush=True)

        # per-config accumulated records for expectancy_by_alpha_bucket
        records = {
            (name, bps): []
            for name in EXIT_GRID
            for bps in SLIPPAGES_BPS
        }
        no_series = 0
        for i, trade in enumerate(trades):
            series = await price_series(session, trade.mint, trade.opened_at)
            if not series:
                no_series += 1
                continue
            for name, overrides in EXIT_GRID.items():
                for bps in SLIPPAGES_BPS:
                    config = replace(
                        DEFAULT_CONFIG, slippage_bps=bps, **overrides
                    )
                    sim = simulate_position(
                        float(trade.entry_market_cap_sol),
                        series,
                        config,
                        force_close=True,
                    )
                    records[(name, bps)].append(
                        {
                            "status": "closed" if sim.status == "open" else sim.status,
                            "entry_alpha_score": trade.entry_alpha_score,
                            "realized_pnl_sol": sim.realized_pnl_sol,
                            "realized_multiple": sim.realized_multiple,
                            "max_unrealized_multiple": sim.max_unrealized_multiple,
                        }
                    )
            if (i + 1) % 250 == 0:
                print(f"  simulated {i + 1}/{len(trades)}", flush=True)

        print(f"trades skipped (price series pruned/empty): {no_series}", flush=True)
        for (name, bps), recs in records.items():
            # map trailing_exit -> closed for the bucketizer
            for r in recs:
                if r["status"] == "trailing_exit":
                    r["status"] = "closed"
            results[f"{name}@{bps}bps"] = expectancy_by_alpha_bucket(recs)

    await db.close()
    print(json.dumps(results, indent=1))


asyncio.run(main())
