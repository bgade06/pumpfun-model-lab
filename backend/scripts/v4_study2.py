"""v4 early-entry study: does buying BEFORE confirmation have an edge?

Late-entry scalping (v3.x) failed its forward test. Every sweep said the
same thing: earlier is better. This study evaluates early entry (fixed
decision at T+180s from first trade, bonding 0.10-0.50, mc <= 100 SOL)
using ONLY data that is free of the censoring that plagued path backtests:

- The watcher fully observes every token's first ~8 minutes -> entry-time
  features and entry fills are real.
- Graduation labels exist for ALL tokens (migration feed is universal),
  so the outcome variable is never censored.

Two arms per entry cohort (bucketed by graduation-model score and creator
band):
  A) HOLD-TO-GRADUATION: win = exit at curve-implied graduation mc
     (estimated empirically from observed bonding>=0.95 prices); loss
     scenarios for non-graduates: -100% (hard lower bound), -70%, -50%.
  B) SCALP: tight_scalp_v3 ladder simulated inside the observed window
     (censored fraction reported honestly).

Output: per-bucket graduation rate, payoff multiple, EV per trade under
each loss assumption, plus volume (entries/day).
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import func, select

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import Outcome, Token, TokenEvent, TokenFeature
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.modeling import (
    build_training_rows,
    extract_features,
    train_graduation_model,
)
from pumpfun_intelligence.wallets import score_creator_wallet

SINCE_DAYS = 10          # clean-era data only
DECISION_SECONDS = 180   # enter at T+3min from first trade
MIN_EARLY_TRADES = 15    # require real early flow
MIN_BONDING = 0.10
MAX_BONDING = 0.50
MAX_MC = 100.0
FEE_BPS = 100
SIZE_SOL = 0.05
TP_LADDER = ((1.15, 0.34), (1.3, 0.33), (1.5, 0.33))
STOP = 0.30
LOSS_SCENARIOS = (1.0, 0.7, 0.5)  # fraction lost on non-graduation


def vsol_of(mc: float) -> float:
    return (mc * 32.19) ** 0.5 if mc > 0 else 1e9


def buy_cost_multiple(mc: float) -> float:
    return (1 + FEE_BPS / 10_000) * (1 + SIZE_SOL / vsol_of(mc))


def sell_cost_multiple(mc: float, value: float) -> float:
    return (1 - FEE_BPS / 10_000) * (1 - value / vsol_of(mc))


def scalp_sim(prices, entry_idx):
    entry_mc = prices[entry_idx][1]
    eff = entry_mc * buy_cost_multiple(entry_mc)
    qty = SIZE_SOL / eff
    ladder_i, rem, proceeds = 0, 1.0, 0.0
    status = "open"
    for i in range(entry_idx + 1, len(prices)):
        mc = prices[i][1]
        mult = mc / eff
        if mult <= 1 - STOP and rem > 1e-9:
            v = rem * qty * mc
            proceeds += rem * qty * mc * sell_cost_multiple(mc, v)
            rem = 0.0
            status = "stopped"
            break
        while ladder_i < len(TP_LADDER) and mult >= TP_LADDER[ladder_i][0]:
            f = TP_LADDER[ladder_i][1]
            v = f * qty * mc
            proceeds += f * qty * mc * sell_cost_multiple(mc, v)
            rem -= f
            ladder_i += 1
        if ladder_i >= len(TP_LADDER) and rem <= 1e-9:
            status = "closed"
            break
    censored = rem > 1e-9
    if censored:
        mc = prices[-1][1]
        v = rem * qty * mc
        proceeds += rem * qty * mc * sell_cost_multiple(mc, v)
    return proceeds - SIZE_SOL - 0.0002, status, censored


async def main():
    settings = Settings()
    db = Database(settings)
    async with db.sessions() as session:
        since = datetime.now(timezone.utc) - timedelta(days=SINCE_DAYS)

        rows = await build_training_rows(session)
        model = train_graduation_model(rows)
        print(f"model on {len(rows)} rows", flush=True)

        # Empirical graduation market cap: mean of observed mc at bonding>=0.95.
        grad_mc = (
            await session.execute(
                select(func.percentile_cont(0.5).within_group(TokenEvent.market_cap_sol.asc())).where(
                    TokenEvent.event_type == EventType.TRADE.value,
                    TokenEvent.bonding_curve_progress >= 0.95,
                    TokenEvent.received_at >= since,
                )
            )
        ).scalar()
        grad_mc = float(grad_mc)
        print(f"empirical graduation mc: {grad_mc:.1f} SOL", flush=True)

        # Universe: clean-era tokens old enough to have a finalized label.
        label_cutoff = datetime.now(timezone.utc) - timedelta(hours=7)
        universe = [
            r[0]
            for r in (
                await session.execute(
                    select(Token.mint).where(
                        Token.first_seen_at >= since,
                        Token.first_seen_at <= label_cutoff,
                    )
                )
            ).all()
        ]
        print(f"universe: {len(universe)} tokens", flush=True)

        outcomes = {}
        for start in range(0, len(universe), 10000):
            chunk = universe[start : start + 10000]
            for mint, grad in (
                await session.execute(
                    select(Outcome.mint, Outcome.graduated).where(Outcome.mint.in_(chunk))
                )
            ).all():
                outcomes[mint] = bool(grad)

        # Full launch history per creator so stats can be computed AS-OF each
        # decision (no hindsight: the evaluated token's own outcome and any
        # later launches/graduations are excluded).
        creator_history: dict[str, list] = {}
        for wallet, first_seen, migrated_at in (
            await session.execute(
                select(Token.creator_wallet, Token.first_seen_at, Token.migrated_at)
                .where(Token.creator_wallet.is_not(None))
            )
        ).all():
            creator_history.setdefault(wallet, []).append((first_seen, migrated_at))
        for h in creator_history.values():
            h.sort()
        print(f"creator histories: {len(creator_history)}", flush=True)

        tokens = {}
        for start in range(0, len(universe), 10000):
            chunk = universe[start : start + 10000]
            for t in (
                await session.execute(select(Token).where(Token.mint.in_(chunk)))
            ).scalars().all():
                tokens[t.mint] = t

        # buckets: (model_decile_or_band) -> stats
        buckets = {}

        def bucket(key):
            return buckets.setdefault(
                key,
                {
                    "n": 0, "grads": 0, "entry_mc_sum": 0.0,
                    "scalp_pnl": 0.0, "scalp_wins": 0, "scalp_censored": 0,
                },
            )

        evaluated = 0
        for i, mint in enumerate(universe):
            token = tokens.get(mint)
            if token is None or mint not in outcomes:
                continue
            history = creator_history.get(token.creator_wallet)
            if history is None:
                continue
            raw = (
                await session.execute(
                    select(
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
                    .limit(3000)
                )
            ).all()
            if len(raw) < MIN_EARLY_TRADES:
                continue
            t0 = raw[0][2]
            decision_ts = t0 + timedelta(seconds=DECISION_SECONDS)
            pre = [r for r in raw if r[2] <= decision_ts]
            if len(pre) < MIN_EARLY_TRADES:
                continue
            bonding = next(
                (float(r[1]) for r in reversed(pre) if r[1] is not None), None
            )
            mc = next(
                (float(r[0]) for r in reversed(pre) if r[0] is not None), None
            )
            if (
                bonding is None or mc is None
                or not (MIN_BONDING <= bonding <= MAX_BONDING)
                or mc > MAX_MC
            ):
                continue

            # model score from latest live feature row at/before decision
            frows = (
                await session.execute(
                    select(TokenFeature.features)
                    .where(
                        TokenFeature.mint == mint,
                        TokenFeature.computed_at <= decision_ts,
                    )
                    .order_by(TokenFeature.computed_at.desc())
                    .limit(1)
                )
            ).all()
            score = (
                model.predict_proba(extract_features(frows[0][0]))
                if model is not None and frows
                else None
            )
            if score is None:
                continue

            prior = [h for h in history if h[0] < decision_ts]
            launches_before = len(prior)
            grads_before = sum(
                1 for _fs, mig in prior if mig is not None and mig < decision_ts
            )
            span = (
                (max(fs for fs, _ in prior) - min(fs for fs, _ in prior)).total_seconds()
                if prior
                else 0.0
            )
            band = score_creator_wallet(
                launch_count=launches_before,
                graduated_count=grads_before,
                activity_span_seconds=span,
            ).band

            prices = [
                (r[2], float(r[0])) for r in raw if r[0] is not None and float(r[0]) > 0
            ]
            entry_idx = next((k for k, (ts, _) in enumerate(prices) if ts > decision_ts), None)
            if entry_idx is None or entry_idx >= len(prices) - 1:
                continue
            entry_mc = prices[entry_idx][1]

            evaluated += 1
            graduated = outcomes[mint]
            decile = min(9, int(score * 10))
            spnl, _s, cens = scalp_sim(prices, entry_idx)

            for key in (f"score_{decile}", f"band_{band}",
                        f"score_{decile}|band_{band}" if decile >= 6 else None):
                if key is None:
                    continue
                b = bucket(key)
                b["n"] += 1
                b["grads"] += 1 if graduated else 0
                b["entry_mc_sum"] += entry_mc
                b["scalp_pnl"] += spnl
                b["scalp_wins"] += 1 if spnl > 0 else 0
                b["scalp_censored"] += 1 if cens else 0

            if (i + 1) % 2000 == 0:
                print(f"  {i + 1}/{len(universe)} scanned, {evaluated} entries", flush=True)

    await db.close()

    out = {"evaluated_entries": evaluated, "grad_mc": round(grad_mc, 1), "buckets": {}}
    for key in sorted(buckets):
        b = buckets[key]
        n = b["n"]
        if n < 5:
            continue
        p = b["grads"] / n
        avg_entry = b["entry_mc_sum"] / n
        # win multiple net of costs, entering at avg_entry, exiting at grad_mc
        gross = grad_mc / avg_entry
        net_win = gross * (1 - FEE_BPS / 10_000) ** 2 * (
            1 - SIZE_SOL / vsol_of(avg_entry)
        ) * (1 - SIZE_SOL * gross / vsol_of(grad_mc)) - 1
        evs = {
            f"ev_loss{int(loss*100)}": round(p * net_win - (1 - p) * loss, 3)
            for loss in LOSS_SCENARIOS
        }
        out["buckets"][key] = {
            "n": n,
            "grad_rate": round(p, 4),
            "avg_entry_mc": round(avg_entry, 1),
            "net_win_multiple": round(net_win + 1, 2),
            **evs,
            "scalp_avg_pnl_pct": round(b["scalp_pnl"] / n / SIZE_SOL * 100, 2),
            "scalp_win_rate": round(b["scalp_wins"] / n, 3),
            "scalp_censored_frac": round(b["scalp_censored"] / n, 3),
        }
    print("===JSON===")
    print(json.dumps(out, indent=1))


asyncio.run(main())
