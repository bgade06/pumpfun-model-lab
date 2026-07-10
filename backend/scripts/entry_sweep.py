"""Entry-gate sweep: backtest the FUNNEL, not just the exits.

For every token that got near the bonding-gate zone in the last 9 days, walk
its recorded trade history in 30s decision steps using the PRODUCTION scoring
path (aggregate_trades -> creator reputation -> structural risk ->
compute_alpha_score -> evaluate_entry), enter on the first decision that
clears a gate config, and simulate tight_scalp_v3 exits with exact
bonding-curve costs on the remaining recorded path.

Answers: which gate settings maximize total PnL (funnel width x per-trade
edge)? The expected-return gate is deliberately absent — it was trained on
zombie-era outcomes and is being re-evaluated separately.

Known approximations (same for every config, so ranking is fair):
- creator stats are as-of-now, not as-of-decision (slight hindsight)
- sniper_buyers=0 (production's cache is often cold too)
- graduation model trained on all current labels (shared by all configs)
- price paths truncate when the watcher stopped following a token; positions
  still open at truncation are force-closed and flagged censored.
"""

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import func, select

from pumpfun_intelligence.alpha import compute_alpha_score
from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import Token, TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.modeling import (
    build_training_rows,
    extract_features,
    train_graduation_model,
)
from pumpfun_intelligence.paper_trading import PaperTradingConfig, evaluate_entry
from pumpfun_intelligence.screening import assess_structural_risk
from pumpfun_intelligence.token_state import aggregate_trades
from pumpfun_intelligence.wallets import score_creator_wallet

WINDOW_DAYS = 9
DECISION_STEP_SECONDS = 30
MAX_DECISIONS = 25
MAX_HOLD_SECONDS = 21600
FEE_BPS = 100
PRIORITY_FEE_SOL = 0.0001
SIZE_SOL = 0.05
TP_LADDER = ((1.15, 0.34), (1.3, 0.33), (1.5, 0.33))
STOP = 0.30

# name -> (min_alpha, min_net_flow, min_model_score, min_bonding)
GRID = {
    "a80_f20_m50 (live minus return gate)": (80, 20.0, 0.50, 0.6),
    "a80_f10_m50": (80, 10.0, 0.50, 0.6),
    "a80_f20_m40": (80, 20.0, 0.40, 0.6),
    "a80_f10_m40": (80, 10.0, 0.40, 0.6),
    "a75_f20_m50": (75, 20.0, 0.50, 0.6),
    "a75_f10_m40": (75, 10.0, 0.40, 0.6),
    "a80_f10_m50_bond50": (80, 10.0, 0.50, 0.5),
    "a85_f20_m50": (85, 20.0, 0.50, 0.6),
    "a80_f15_m45": (80, 15.0, 0.45, 0.6),
}
MIN_GRID_ALPHA = min(cfg[0] for cfg in GRID.values())


def vsol_of(mc: float) -> float:
    return (mc * 32.19) ** 0.5 if mc > 0 else 1e9


def simulate_exit(prices, entry_idx):
    """tight_scalp_v3 with exact costs, next-tick fills. prices: list[(ts, mc)]."""
    entry_mc = prices[entry_idx][1]
    effective_entry = entry_mc * (1 + FEE_BPS / 10_000) * (1 + SIZE_SOL / vsol_of(entry_mc))
    quantity = SIZE_SOL / effective_entry
    entry_ts = prices[entry_idx][0]

    ladder_index = 0
    fraction_remaining = 1.0
    proceeds = 0.0
    n_exits = 0
    status = "open"

    def fill(idx, fraction):
        nonlocal proceeds, fraction_remaining, n_exits
        mc = prices[min(idx + 1, len(prices) - 1)][1]
        value = fraction * quantity * mc
        sell = mc * (1 - FEE_BPS / 10_000) * (1 - value / vsol_of(mc))
        proceeds += fraction * quantity * sell
        fraction_remaining -= fraction
        n_exits += 1

    for i in range(entry_idx + 1, len(prices)):
        ts, price = prices[i]
        if (ts - entry_ts).total_seconds() > MAX_HOLD_SECONDS:
            break
        multiple = price / effective_entry
        if multiple <= (1 - STOP) and fraction_remaining > 1e-9:
            fill(i, fraction_remaining)
            status = "stopped"
            break
        while ladder_index < len(TP_LADDER) and multiple >= TP_LADDER[ladder_index][0]:
            fill(i, TP_LADDER[ladder_index][1])
            ladder_index += 1
        if ladder_index >= len(TP_LADDER) and fraction_remaining <= 1e-9:
            status = "closed"
            break

    censored = False
    if fraction_remaining > 1e-9:
        # Path ended (watcher truncation or 6h cap) with position open.
        last_idx = len(prices) - 1
        censored = status == "open"
        fill(last_idx - 1 if last_idx > entry_idx else entry_idx, fraction_remaining)
        status = "closed" if status == "open" else status

    cost = SIZE_SOL  # fraction_remaining is 0 by here
    pnl = proceeds - cost - PRIORITY_FEE_SOL * (1 + n_exits)
    return pnl, status, censored


async def main():
    settings = Settings()
    db = Database(settings)
    t0 = time.time()
    async with db.sessions() as session:
        since = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)

        print("training graduation model...", flush=True)
        rows = await build_training_rows(session)
        model = train_graduation_model(rows)
        print(f"model on {len(rows)} rows", flush=True)

        print("selecting universe...", flush=True)
        universe = [
            r[0]
            for r in (
                await session.execute(
                    select(TokenEvent.mint)
                    .where(
                        TokenEvent.event_type == EventType.TRADE.value,
                        TokenEvent.received_at >= since,
                        TokenEvent.bonding_curve_progress >= 0.5,
                        TokenEvent.bonding_curve_progress <= 0.92,
                        TokenEvent.market_cap_sol <= 220,
                    )
                    .group_by(TokenEvent.mint)
                    .having(func.count() >= 5)
                )
            ).all()
            if r[0]
        ]
        print(f"universe: {len(universe)} mints", flush=True)

        tokens = {
            t.mint: t
            for t in (
                await session.execute(select(Token).where(Token.mint.in_(universe)))
            ).scalars().all()
        }

        creator_rows = (
            await session.execute(
                select(
                    Token.creator_wallet,
                    func.count(Token.mint).label("launch_count"),
                    func.count().filter(Token.migrated.is_(True)).label("graduated_count"),
                    func.min(Token.first_seen_at).label("first_seen_at"),
                    func.max(Token.first_seen_at).label("last_seen_at"),
                )
                .where(Token.creator_wallet.is_not(None))
                .group_by(Token.creator_wallet)
            )
        ).all()
        creators = {row.creator_wallet: row for row in creator_rows}
        print(f"creators: {len(creators)}", flush=True)

        # latest feature vector per mint per computed_at (for model scores)
        feature_map: dict[str, list] = {}
        for start in range(0, len(universe), 5000):
            chunk = universe[start : start + 5000]
            from pumpfun_intelligence.db.models import TokenFeature

            for mint, computed_at, features in (
                await session.execute(
                    select(
                        TokenFeature.mint, TokenFeature.computed_at, TokenFeature.features
                    )
                    .where(TokenFeature.mint.in_(chunk))
                    .order_by(TokenFeature.mint, TokenFeature.computed_at)
                )
            ).all():
                feature_map.setdefault(mint, []).append(
                    (computed_at, extract_features(features))
                )
        print(f"feature rows for {len(feature_map)} mints", flush=True)

        results = {
            name: {"n": 0, "wins": 0, "pnl": 0.0, "censored": 0, "censored_pnl": 0.0}
            for name in GRID
        }

        for i, mint in enumerate(universe):
            token = tokens.get(mint)
            creator = creators.get(token.creator_wallet) if token else None
            if token is None or creator is None:
                continue
            raw = (
                await session.execute(
                    select(
                        TokenEvent.wallet,
                        TokenEvent.side,
                        TokenEvent.sol_amount,
                        TokenEvent.token_amount,
                        TokenEvent.market_cap_sol,
                        TokenEvent.bonding_curve_progress,
                        TokenEvent.event_timestamp,
                    )
                    .where(
                        TokenEvent.mint == mint,
                        TokenEvent.event_type == EventType.TRADE.value,
                        TokenEvent.event_timestamp.is_not(None),
                    )
                    .order_by(TokenEvent.event_timestamp.asc())
                )
            ).all()
            trades = [
                SimpleNamespace(
                    wallet=r[0],
                    side=r[1],
                    sol_amount=r[2],
                    token_amount=r[3],
                    market_cap_sol=r[4],
                    bonding_curve_progress=r[5],
                    event_timestamp=r[6],
                )
                for r in raw
            ]
            if len(trades) < 10:
                continue
            prices = [
                (t.event_timestamp, float(t.market_cap_sol))
                for t in trades
                if t.market_cap_sol is not None and float(t.market_cap_sol) > 0
            ]
            if len(prices) < 10:
                continue

            span = (creator.last_seen_at - creator.first_seen_at).total_seconds()
            reputation = score_creator_wallet(
                launch_count=int(creator.launch_count),
                graduated_count=int(creator.graduated_count),
                activity_span_seconds=span,
            )
            feats = feature_map.get(mint, [])

            pending = set(GRID)
            decisions = 0
            next_decision = None
            running_bonding = 0.0
            for _idx, trade in enumerate(trades):
                if not pending or decisions >= MAX_DECISIONS:
                    break
                if trade.bonding_curve_progress is not None:
                    running_bonding = float(trade.bonding_curve_progress)
                ts = trade.event_timestamp
                if running_bonding < 0.5:
                    continue
                if next_decision is not None and ts < next_decision:
                    continue
                next_decision = ts + timedelta(seconds=DECISION_STEP_SECONDS)
                decisions += 1

                state = aggregate_trades(
                    trades,
                    creator_wallet=token.creator_wallet,
                    initial_market_cap_sol=token.initial_market_cap_sol,
                    as_of=ts,
                )
                risk = assess_structural_risk(
                    creator_launch_count=int(creator.launch_count),
                    creator_graduated_count=int(creator.graduated_count),
                    identical_launch_count=1,
                    creator_activity_span_seconds=span,
                    trade_state=state,
                )
                mc = state.latest_market_cap_sol or token.initial_market_cap_sol
                alpha = compute_alpha_score(
                    creator=reputation,
                    trade_state=state,
                    structural_risk_score=risk.score,
                    market_cap_sol=float(mc) if mc is not None else None,
                    feed_healthy=True,
                    alert_min_score=MIN_GRID_ALPHA,
                )
                if not alpha.alert_eligible:
                    continue
                model_score = None
                if model is not None and feats:
                    vec = None
                    for computed_at, candidate in feats:
                        if computed_at <= ts:
                            vec = candidate
                        else:
                            break
                    if vec is not None:
                        model_score = model.predict_proba(vec)

                # entry price index: first price strictly after decision ts
                entry_idx = next(
                    (k for k, (pts, _) in enumerate(prices) if pts > ts), None
                )
                if entry_idx is None or entry_idx >= len(prices) - 1:
                    continue

                for name in list(pending):
                    min_alpha, min_flow, min_model, min_bond = GRID[name]
                    if alpha.score < min_alpha:
                        continue
                    entry = evaluate_entry(
                        trade_eligible=risk.trade_eligible,
                        model_score=model_score,
                        creator_sold=state.creator_sold,
                        top_holder_share=state.top_holder_share,
                        net_sol_flow=state.net_sol_flow,
                        bonding_curve_progress=state.latest_bonding_curve_progress,
                        expected_return_score=None,
                        config=PaperTradingConfig(
                            min_alpha_score=min_alpha,
                            min_net_sol_flow=min_flow,
                            min_model_score=min_model,
                            min_bonding_curve_progress=min_bond,
                            require_expected_return_score=False,
                        ),
                    )
                    if not entry.enter:
                        continue
                    pnl, _status, censored = simulate_exit(prices, entry_idx)
                    bucket = results[name]
                    bucket["n"] += 1
                    bucket["wins"] += 1 if pnl > 0 else 0
                    bucket["pnl"] += pnl
                    if censored:
                        bucket["censored"] += 1
                        bucket["censored_pnl"] += pnl
                    pending.discard(name)

            if (i + 1) % 250 == 0:
                print(f"  {i + 1}/{len(universe)} mints ({time.time() - t0:.0f}s)", flush=True)

    await db.close()
    out = {}
    for name, r in results.items():
        n = r["n"]
        out[name] = {
            "trades": n,
            "trades_per_day": round(n / WINDOW_DAYS, 1),
            "win_rate": round(r["wins"] / n, 3) if n else None,
            "total_pnl_sol": round(r["pnl"], 4),
            "avg_pnl_pct": round(r["pnl"] / n / SIZE_SOL * 100, 2) if n else None,
            "censored": r["censored"],
            "censored_pnl_sol": round(r["censored_pnl"], 4),
        }
    print("===JSON===")
    print(json.dumps(out, indent=1))


asyncio.run(main())
