"""Phase D — the wallet-graph study (pre-committed bar).

Question: does OPERATOR-LEVEL reputation (track record across a creator's
rotating wallets, reconstructed from funding lineage) + BUNDLE signature
separate graduation outcomes enough to clear costs where per-wallet
signals failed?

Discipline (same as every prior honest test):
- Point-in-time operator reputation: for each candidate token seen at
  decision time T, the operator's prior track record counts ONLY launches
  whose outcome finalized before T, clustered using ONLY funding edges
  whose funding tx (funded_at) predates T. Funding graph is retroactively
  valid because funded_at is the historic on-chain time.
- Outcome = finalized graduation label (universal, never censored).
- Bucketed by operator prior-graduation-rate band x bundle flag.
- PRE-COMMITTED BAR: any n>=100 bucket with EV > +20%/trade under the
  total-loss assumption, stable across a chronological split (first vs
  second half). Nothing else counts.

EV model matches v4/v5: win = exit at median graduation mc (340.8 SOL) net
of costs; loss = total (-100%) as the hard lower bound (also report -70%).
"""

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import Outcome, Token, TokenEvent, WalletLineage
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.operators import INFRA_CHILD_CAP, UnionFind
from pumpfun_intelligence.token_state import bundle_signature

DECISION_SECONDS = 180
MIN_EARLY_TRADES = 15
MIN_BONDING, MAX_BONDING = 0.10, 0.50
MAX_MC = 100.0
GRAD_MC = 340.8
FEE_BPS = 100
SIZE_SOL = 0.05

KNOWN_CEX = {
    "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM",
    "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9",
    "2AQdpHJ2JpcEgPiATUXjQxA8QmafFegfQwSLWSprPicm",
    "H8sMJSCQxfKiFTCfDR3DUMLPwcRbM61LGFJ8N4dK3WjS",
    "AC5RDfQFmDS1deWZos921JfqscXdByf8BKHs5ACWjtW2",
    "5VCwKtCXgCJ6kit5FybXjvriW3xELsFDhYrPSqtJNmcD",
}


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
        # --- funding edges with timestamps (point-in-time union-find) ---
        # Each edge (funder, child) becomes active at funded_at.
        lineage = (
            await session.execute(
                select(
                    WalletLineage.wallet,
                    WalletLineage.funded_by,
                    WalletLineage.funded_at,
                ).where(WalletLineage.status == "resolved")
            )
        ).all()
        children = defaultdict(list)
        for wallet, funder, funded_at in lineage:
            if funder and funder not in KNOWN_CEX and funded_at is not None:
                children[funder].append((wallet, funded_at))
        # (funder, child, active_at) edges, dropping infra hubs
        timed_edges = []
        for funder, kids in children.items():
            if len(kids) > INFRA_CHILD_CAP:
                continue
            for wallet, funded_at in kids:
                timed_edges.append((funder, wallet, funded_at))
        timed_edges.sort(key=lambda e: e[2])
        print(f"timed funding edges: {len(timed_edges)}", flush=True)

        # --- creator launch history with finalize times (point-in-time rep) ---
        launch_rows = (
            await session.execute(
                text("""
        SELECT t.creator_wallet, t.first_seen_at, o.graduated, o.label_finalized_at
        FROM tokens t JOIN outcomes o ON o.mint = t.mint
        WHERE t.creator_wallet IS NOT NULL
        """)
            )
        ).all()
        # per creator: list of (finalized_at, graduated)
        creator_events = defaultdict(list)
        for creator, _seen, grad, finalized in launch_rows:
            if finalized is not None:
                creator_events[creator].append((finalized, bool(grad)))
        for lst in creator_events.values():
            lst.sort()
        print(f"creators with finalized launches: {len(creator_events)}", flush=True)

        # --- candidate universe (clean era, labeled) ---
        label_cutoff = datetime.now(timezone.utc) - timedelta(hours=7)
        since = datetime(2026, 7, 4, tzinfo=timezone.utc)
        universe = [
            r[0]
            for r in (
                await session.execute(
                    select(Token.mint, Token.creator_wallet, Token.first_seen_at).where(
                        Token.first_seen_at >= since,
                        Token.first_seen_at <= label_cutoff,
                        Token.creator_wallet.is_not(None),
                    )
                )
            ).all()
        ]
        # reload with fields
        cand = (
            await session.execute(
                select(
                    Token.mint, Token.creator_wallet, Token.first_seen_at
                ).where(
                    Token.first_seen_at >= since,
                    Token.first_seen_at <= label_cutoff,
                    Token.creator_wallet.is_not(None),
                )
            )
        ).all()
        outcomes = dict(
            (m, bool(g))
            for m, g in (
                await session.execute(select(Outcome.mint, Outcome.graduated))
            ).all()
        )
        print(f"candidates: {len(cand)}", flush=True)

        # Precompute a single union-find at "now" is WRONG (hindsight). Instead,
        # process candidates in chronological order, adding funding edges as they
        # become active, so each candidate sees only earlier edges.
        cand = [c for c in cand if c[0] in outcomes]
        cand.sort(key=lambda c: c[2])

        uf = UnionFind()
        edge_idx = 0

        buckets = defaultdict(lambda: {"n": 0, "grads": 0, "mc": 0.0, "half": []})
        first_half_cut = cand[len(cand) // 2][2] if cand else None

        evaluated = 0
        for mint, creator, first_seen in cand:
            decision_ts = first_seen + timedelta(seconds=DECISION_SECONDS)
            # advance union-find to include all edges active before decision_ts
            while edge_idx < len(timed_edges) and timed_edges[edge_idx][2] <= decision_ts:
                f, w, _at = timed_edges[edge_idx]
                uf.union(f, w)
                edge_idx += 1

            # early trades for this token (entry filters + bundle)
            raw = (
                await session.execute(
                    select(
                        TokenEvent.wallet,
                        TokenEvent.side,
                        TokenEvent.market_cap_sol,
                        TokenEvent.bonding_curve_progress,
                        TokenEvent.event_timestamp,
                        TokenEvent.slot,
                    )
                    .where(
                        TokenEvent.mint == mint,
                        TokenEvent.event_type == EventType.TRADE.value,
                        TokenEvent.event_timestamp.is_not(None),
                    )
                    .order_by(TokenEvent.event_timestamp.asc())
                    .limit(400)
                )
            ).all()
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

            # point-in-time operator reputation: all creator wallets in the same
            # cluster, counting only launches finalized before decision_ts.
            # Build cluster membership by grouping current roots (rebuilt each
            # candidate since edges are added incrementally; parent set is small
            # -- only funded wallets, not all traders).
            if creator in uf.parent:
                op = uf.find(creator)
                cluster = [w for w in uf.parent if uf.find(w) == op]
            else:
                cluster = [creator]
            prior_launches = prior_grads = 0
            for w in cluster:
                for finalized, grad in creator_events.get(w, ()):
                    if finalized < decision_ts:
                        prior_launches += 1
                        prior_grads += 1 if grad else 0
            if prior_launches >= 3:
                rate = prior_grads / prior_launches
                op_band = "op_none" if rate == 0 else ("op_low" if rate < 0.1 else "op_high")
            else:
                op_band = "op_new"

            sig = bundle_signature(
                type("E", (), {"side": r[1], "slot": r[5], "wallet": r[0]})()
                for r in pre
            )
            b_flag = "bundled" if sig.bundled else "organic"

            graduated = outcomes[mint]
            evaluated += 1
            half = "H1" if first_half_cut and first_seen < first_half_cut else "H2"

            for key in (op_band, b_flag, f"{op_band}|{b_flag}",
                        f"cluster>=2|{b_flag}" if len(cluster) >= 2 else None):
                if key is None:
                    continue
                bk = buckets[key]
                bk["n"] += 1
                bk["grads"] += 1 if graduated else 0
                bk["mc"] += mc
                bk["half"].append((half, graduated, mc))

            if evaluated % 1000 == 0:
                print(f"  evaluated {evaluated} ...", flush=True)

    await db.close()

    out = {"evaluated": evaluated, "buckets": {}}
    for key in sorted(buckets):
        bk = buckets[key]
        n = bk["n"]
        if n < 30:
            continue
        p = bk["grads"] / n
        avg_mc = bk["mc"] / n
        w = net_win_multiple(avg_mc)
        # chronological split
        def ev_of(rows, loss):
            if not rows:
                return None
            g = sum(1 for _h, gr, _m in rows if gr)
            pp = g / len(rows)
            return round(pp * w - (1 - pp) * loss, 3)
        h1 = [r for r in bk["half"] if r[0] == "H1"]
        h2 = [r for r in bk["half"] if r[0] == "H2"]
        out["buckets"][key] = {
            "n": n,
            "grad_rate": round(p, 4),
            "avg_entry_mc": round(avg_mc, 1),
            "net_win_multiple": round(w + 1, 2),
            "ev_loss100": round(p * w - (1 - p), 3),
            "ev_loss70": round(p * w - (1 - p) * 0.7, 3),
            "ev_h1_loss100": ev_of(h1, 1.0),
            "ev_h2_loss100": ev_of(h2, 1.0),
            "n_h1": len(h1), "n_h2": len(h2),
        }
    print("===JSON===")
    print(json.dumps(out, indent=1))


asyncio.run(main())
