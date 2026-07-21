# Phase 8 Go/No-Go Memo — 2026-07-14

**Verdict: NO-GO for live capital.** No deployable edge was found in any
tested strategy family under realistic execution costs. The hard rule held:
no private keys, no live trades, $0 real money lost across the entire
research program.

## What was tested (the complete map)

Every major strategy family on pump.fun was evaluated rigorously — live
forward tests where possible, point-in-time backtests where not:

1. **Late-entry momentum scalp** (v3/v3.1/v3.2 — enter at bonding ≥60% on
   alpha/model/flow signals, tight TP ladder):
   LIVE forward test, n=57 fully-observed clean-era trades:
   **40% win, −0.42 SOL (≈ −15%/trade).** Exit and entry-gate sweeps
   (2,133-trade exit replay; 12,383-token entry replay) found no config
   family that flips it net of ~2.3% round-trip costs.
2. **Early-entry scalp** (enter T+3min, bonding 10–50%): backtest arm,
   negative in every bucket (−1.7% to −3.8%/trade).
3. **Early-entry hold-to-graduation** (the graduation lottery): leak-free
   point-in-time study over 1,957 entries: best honest bucket (proven
   creators) is ~breakeven under generous loss assumptions; every other
   bucket EV −18% to −69% per trade. The initially spectacular numbers
   (25% grad rate, +497% EV) were a HINDSIGHT LEAK — creator stats computed
   as-of-today included each token's own outcome. Point-in-time discipline
   evaporated the mirage.
4. **Post-graduation continuation** (hold winners through migration):
   measured all 2,347 clean-era graduates via Jupiter — median now trades
   at **0.05×** its graduation cap; 97.4% below 1×; 1.4% above 2×.
   Graduates dump after migration. No payoff beyond the curve.

## Real signals found (they exist — they just don't pay)

- **Alpha score ranks correctly** — win rate rises monotonically with
  alpha in every configuration ever tested.
- **Proven-creator lift is real**: 9.0% graduation vs 3.8% base (~2.4×),
  point-in-time. Insufficient: 9% × ~9× net payoff ≈ 0.78 < 1.
- **Net SOL inflow ≥20 is real signal** (halving it degrades every trade).
- The graduation model (AUC 0.83 on late windows) does NOT rank
  early-window graduation — its predictive power arrives after the price
  has already moved.

## Why there is no edge (the economic read)

Round-trip costs are ~2.3% at even trivial size while gross per-trade edge
from public trade-flow features is ~2–6% at best and unstable across
regimes. The players who profit here (snipers, bundlers, insiders) hold
information advantages invisible in public trade flow — wallet funding
graphs, deployer networks, off-chain coordination. Free data + honest
execution assumptions = the edge rounds to zero.

## What it would take to reopen this

New INFORMATION, not new tuning: wallet-funding/cluster graphs (bundler
detection), deployer-network intelligence, or social/off-chain signals —
each a meaningful data-engineering project with uncertain payoff. Parameter
tuning on current data is exhausted; further sweeps would be overfitting.

## Disciplines that made this a $0 loss instead of a five-figure one

Paper-first hard rule; point-in-time feature discipline (killed the leak);
censoring awareness (killed two false backtests); fixed-policy forward
tests; self-referential gates banned; every decision logged in this vault.

## Standing assets

A deployed, self-measuring paper-trading research platform (ingestion,
feature engine, labeling, models, simulation, alerts, dashboards) and a
clean labeled dataset (~400k outcomes, ~5M trade events) on the droplet.
Droplet costs ~$14/mo to keep alive; the code is preserved on GitHub
regardless.

---

## Addendum 2026-07-14 — v5 buyer-composition study (final test, negative)

The last untested information source in our data: WHO buys early
(`v5_buyers.py`, strict temporal split — profiles from pre-07-09 events:
89,414 wallets, 11,598 snipers, 12,105 smart-money; evaluated 997
post-split early entries against finalized graduation labels).

Pre-committed deploy rule (set before results): any n>=100 bucket with
EV > +20%/trade under total-loss → deploy same day. RESULT: no bucket
clears zero. Smart-money presence does not separate (2.7% vs 2.3% grad).
Fresh-wallet share does not separate. **Sniper share separates INVERSELY:
low-sniper "organic" tokens graduated 0/64; high-sniper 3.2%** — the bot
networks are the informed players, and public trade flow only shows their
footprints after the fact. We are structurally last in the information
queue.

**This dataset is now exhausted: flow, timing, creator history, and buyer
identity have all been tested point-in-time and none clears costs. Any
further analysis on this data would be p-hacking.** The no-go stands.
Reopening requires acquiring information the bots act on (wallet-funding
graphs, deployer clustering, mempool/bundle visibility) — a materially
larger data-engineering effort with uncertain payoff.

---

## Addendum 2026-07-21 — Wallet-graph Phase D (the reopening attempt): FAIL

We DID pursue the reopening path. Built the funding-lineage graph + bundle
signatures + operator clustering ([[Wallet_Graph_Plan]]), accumulated 7
days of edges (3,800 funding edges, 131 multi-wallet operators
reconstructed), and ran the point-in-time study (`scripts/phase_d.py`,
5,585 candidates) against a bar pre-committed before results: n≥100 bucket,
EV > +20%/trade under total-loss, chrono-stable.

**No bucket cleared zero.** Operator reputation is flat/inverted across
bands (op_none 4.8% vs op_high 4.2% graduation — knowing the operator's
prior record gives no forward lift); bundled launches graduate 0%. The
killing arithmetic: breakeven needs ~8.1% graduation at these entry caps;
the best identifiable-in-advance bucket tops out at 4.8%, and the scalp
exit (tested separately) also loses. Operator identity — the last piece of
information we could extract from free data that the bots use — does not
predict the next launch.

**FINAL CONCLUSION: no edge is extractable from free/public data in this
market at retail execution costs.** The no-go is permanent. Every
identified path is now closed; continuing would be p-hacking or paying for
data/infrastructure with no evidence the edge survives. The disciplined
answer is to stop trading research on pump.fun. $0 real money lost across
the entire program.
