"""v5 buyer-composition study: does WHO buys early predict graduation?

All prior studies used aggregate flow ("how much"). This one uses buyer
identity ("who") — the first genuinely new information source since the
no-go memo. Strict temporal split, no hindsight:

  PROFILE PERIOD  (events before SPLIT): per-wallet behavior profiles —
    tokens bought, early-entry count (buy <=60s after token first seen),
    dump ratio (sold what they bought), graduated-token hit rate.
  EVAL PERIOD     (tokens first seen after SPLIT): early-entry candidates
    at T+180s (same filters as v4); buyer-composition features from the
    profile dict; outcome = finalized graduation label.

Buckets: sniper_share and fresh_share terciles, experienced-winner share,
crossed with point-in-time creator band. Output: graduation rate + EV per
bucket (exit at median graduation mc, loss scenarios -100%/-70%).
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import Outcome, Token, TokenEvent
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.wallets import score_creator_wallet

SPLIT = datetime(2026, 7, 9, tzinfo=timezone.utc)
PROFILE_DAYS_BACK = 6          # profile window: SPLIT-6d .. SPLIT
DECISION_SECONDS = 180
MIN_EARLY_TRADES = 15
MIN_BONDING, MAX_BONDING = 0.10, 0.50
MAX_MC = 100.0
GRAD_MC = 340.8                # median graduation mc (measured 2026-07-14)
FEE_BPS = 100
SIZE_SOL = 0.05

SNIPER_MIN_EARLY = 5           # profile: early-entered >=5 tokens
SNIPER_MIN_DUMP = 0.8          # and sold >=80% of tokens bought
EXPERT_MIN_TOKENS = 3          # experienced wallet: >=3 tokens traded
EXPERT_MIN_HIT = 0.15          # and >=15% of its buys graduated


def vsol_of(mc: float) -> float:
    return (mc * 32.19) ** 0.5 if mc > 0 else 1e9


def net_win_multiple(entry_mc: float) -> float:
    gross = GRAD_MC / entry_mc
    return (
        gross
        * (1 - FEE_BPS / 10_000) ** 2
        * (1 - SIZE_SOL / vsol_of(entry_mc))
        * (1 - SIZE_SOL * gross / vsol_of(GRAD_MC))
        - 1
    )


async def main():
    settings = Settings()
    db = Database(settings)
    async with db.sessions() as session:
        profile_start = SPLIT - timedelta(days=PROFILE_DAYS_BACK)

        print("building wallet profiles (SQL)...", flush=True)
        profile_rows = (
            await session.execute(
                text("""
        WITH firsts AS (
          SELECT mint, min(event_timestamp) AS t0
          FROM token_events
          WHERE event_type='trade' AND event_timestamp >= :start
                AND event_timestamp < :split
          GROUP BY mint
        ),
        grads AS (SELECT mint FROM outcomes WHERE graduated = true)
        SELECT e.wallet,
               count(DISTINCT e.mint) FILTER (WHERE e.side='buy') AS tokens_bought,
               count(DISTINCT e.mint) FILTER (
                 WHERE e.side='buy'
                   AND e.event_timestamp <= f.t0 + interval '60 seconds'
               ) AS early_entries,
               count(DISTINCT e.mint) FILTER (WHERE e.side='sell') AS tokens_sold,
               count(DISTINCT e.mint) FILTER (
                 WHERE e.side='buy' AND e.mint IN (SELECT mint FROM grads)
               ) AS graduated_buys
        FROM token_events e
        JOIN firsts f ON f.mint = e.mint
        WHERE e.event_type='trade' AND e.wallet IS NOT NULL
              AND e.event_timestamp >= :start AND e.event_timestamp < :split
        GROUP BY e.wallet
        HAVING count(DISTINCT e.mint) FILTER (WHERE e.side='buy') >= 2
        """),
                {"start": profile_start, "split": SPLIT},
            )
        ).all()

        snipers, experts, known = set(), set(), set()
        for wallet, bought, early, sold, grad_buys in profile_rows:
            known.add(wallet)
            bought = bought or 0
            if (
                (early or 0) >= SNIPER_MIN_EARLY
                and bought > 0
                and (sold or 0) / bought >= SNIPER_MIN_DUMP
            ):
                snipers.add(wallet)
            if bought >= EXPERT_MIN_TOKENS and (grad_buys or 0) / bought >= EXPERT_MIN_HIT:
                experts.add(wallet)
        print(
            f"profiles: {len(known)} wallets | snipers: {len(snipers)} | "
            f"experts: {len(experts)}",
            flush=True,
        )

        label_cutoff = datetime.now(timezone.utc) - timedelta(hours=7)
        universe = [
            r[0]
            for r in (
                await session.execute(
                    select(Token.mint).where(
                        Token.first_seen_at >= SPLIT,
                        Token.first_seen_at <= label_cutoff,
                    )
                )
            ).all()
        ]
        print(f"eval universe: {len(universe)} tokens", flush=True)

        outcomes = {}
        for start in range(0, len(universe), 10000):
            chunk = universe[start : start + 10000]
            for mint, grad in (
                await session.execute(
                    select(Outcome.mint, Outcome.graduated).where(Outcome.mint.in_(chunk))
                )
            ).all():
                outcomes[mint] = bool(grad)

        tokens = {}
        for start in range(0, len(universe), 10000):
            chunk = universe[start : start + 10000]
            for t in (
                await session.execute(select(Token).where(Token.mint.in_(chunk)))
            ).scalars().all():
                tokens[t.mint] = t

        creator_history: dict[str, list] = {}
        for wallet, first_seen, migrated_at in (
            await session.execute(
                select(Token.creator_wallet, Token.first_seen_at, Token.migrated_at)
                .where(Token.creator_wallet.is_not(None))
            )
        ).all():
            creator_history.setdefault(wallet, []).append((first_seen, migrated_at))

        buckets: dict[str, dict] = {}

        def add(key, graduated, entry_mc):
            b = buckets.setdefault(key, {"n": 0, "grads": 0, "mc": 0.0})
            b["n"] += 1
            b["grads"] += 1 if graduated else 0
            b["mc"] += entry_mc

        evaluated = 0
        for i, mint in enumerate(universe):
            token = tokens.get(mint)
            if token is None or mint not in outcomes:
                continue
            raw = (
                await session.execute(
                    select(
                        TokenEvent.wallet,
                        TokenEvent.side,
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
                    .limit(1500)
                )
            ).all()
            if len(raw) < MIN_EARLY_TRADES:
                continue
            t0 = raw[0][4]
            decision_ts = t0 + timedelta(seconds=DECISION_SECONDS)
            pre = [r for r in raw if r[4] <= decision_ts]
            if len(pre) < MIN_EARLY_TRADES:
                continue
            bonding = next((float(r[3]) for r in reversed(pre) if r[3] is not None), None)
            mc = next((float(r[2]) for r in reversed(pre) if r[2] is not None), None)
            if (
                bonding is None or mc is None
                or not (MIN_BONDING <= bonding <= MAX_BONDING) or mc > MAX_MC
            ):
                continue

            buyers = {r[0] for r in pre if r[1] == "buy" and r[0]}
            if len(buyers) < 5:
                continue
            n_b = len(buyers)
            sniper_share = len(buyers & snipers) / n_b
            fresh_share = len(buyers - known) / n_b
            expert_hits = len(buyers & experts)

            history = creator_history.get(token.creator_wallet, [])
            prior = [h for h in history if h[0] < decision_ts]
            band = score_creator_wallet(
                launch_count=len(prior),
                graduated_count=sum(
                    1 for _fs, mg in prior if mg is not None and mg < decision_ts
                ),
                activity_span_seconds=(
                    (max(fs for fs, _ in prior) - min(fs for fs, _ in prior)).total_seconds()
                    if prior else 0.0
                ),
            ).band

            graduated = outcomes[mint]
            evaluated += 1
            s_ter = "lo" if sniper_share < 0.1 else ("mid" if sniper_share < 0.3 else "hi")
            f_ter = "lo" if fresh_share < 0.4 else ("mid" if fresh_share < 0.7 else "hi")
            e_bin = "yes" if expert_hits >= 2 else "no"

            add(f"sniper_{s_ter}", graduated, mc)
            add(f"fresh_{f_ter}", graduated, mc)
            add(f"experts_{e_bin}", graduated, mc)
            add(f"sniper_{s_ter}|experts_{e_bin}", graduated, mc)
            if band in ("proven", "promising"):
                add(f"goodcreator|sniper_{s_ter}", graduated, mc)
                add(f"goodcreator|experts_{e_bin}", graduated, mc)
            if (i + 1) % 5000 == 0:
                print(f"  {i + 1}/{len(universe)}, {evaluated} entries", flush=True)

    await db.close()
    out = {"evaluated": evaluated, "buckets": {}}
    for key in sorted(buckets):
        b = buckets[key]
        n = b["n"]
        if n < 10:
            continue
        p = b["grads"] / n
        avg_mc = b["mc"] / n
        w = net_win_multiple(avg_mc)
        out["buckets"][key] = {
            "n": n,
            "grad_rate": round(p, 4),
            "avg_entry_mc": round(avg_mc, 1),
            "ev_loss100": round(p * w - (1 - p), 3),
            "ev_loss70": round(p * w - (1 - p) * 0.7, 3),
        }
    print("===JSON===")
    print(json.dumps(out, indent=1))


asyncio.run(main())
