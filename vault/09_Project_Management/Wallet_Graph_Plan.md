# Wallet-Graph Intelligence Plan (Option 1, $0 budget)

**Thesis.** v5 proved the bot networks are the informed players and that
per-wallet reputation fails because operators rotate wallets. But rotation
has a cost: new wallets must be FUNDED, and funding leaves an on-chain
edge. Funding lineage + same-slot bundle signatures reconstruct the
OPERATOR behind the wallets — the entity whose track record persists across
rotations. That is information the current dataset cannot see and the
informed players actually use.

**Budget.** $0: existing droplet (covered by DO credits), existing free
websocket stream, Helius free tier (1M credits/mo) for targeted lookups,
public RPC fallback. The plan is shaped by the credit budget — everything
is targeted, cached, and rate-limited.

---

## Phase A — Slot capture + bundle signatures (Days 1–2, zero API cost)

The logsSubscribe notifications we ALREADY receive carry the slot number;
we throw it away. Store it.

- Migration: add `slot BIGINT` to `token_events`; populate from the
  existing stream (no new connections, no credits).
- New pure fn in `token_state.py`: bundle signature per token —
  distinct-buyer count in the same slot as the first trade, share of first
  N buys landing in ≤2 slots, funded-buy burstiness.
- Hypothesis to test later: professionally bundled launches (operators who
  pay for same-slot execution) have different graduation odds than
  stragglers. v5 already hints at this (high-sniper 3.2% vs organic 0%).
- No backfill possible (past events lack slot) → accumulation starts on
  deploy day. This is why Phase A ships FIRST.

## Phase B — Funding-lineage service (Days 2–4)

New table `wallet_lineage`: wallet, funded_by, funded_at, tx_signature,
depth, source ('helius'|'public'), fetched_at. New module
`ingestion/lineage.py`:

- For a target wallet: oldest `getSignaturesForAddress` page → first
  incoming SOL transfer via `getTransaction` → funding parent. Walk up to
  2 hops. Aggressive caching (operators reuse funders — the whole point);
  never refetch a known wallet.
- TARGETING (the credit discipline): only
  (a) creator wallets of tokens that reach bonding ≥10% (~1–2k/day),
  (b) first 10 buyers of tokens reaching bonding ≥30% (~3–5k/day).
  ≈ 6–10k lookups/day worst case, most cache-hit after week one.
  Helius 1M credits/mo ≈ ~15k credit-calls/day budget → fits; overflow
  routes to the public RPC pool at low priority.
- Known-exchange hot wallets (Binance/Coinbase/etc.) terminate the walk
  and are themselves a label: "CEX-funded fresh wallet" vs
  "operator-funded" is a feature.

## Phase C — Operator clustering + reputation (Days 4–6)

- Union–find over edges: shared funding parent (≤2 hops), plus
  co-occurrence edges we already have for free (creators whose tokens share
  early-buyer sets; wallets that co-buy within the same slot repeatedly).
- `operator_id` per creator wallet → **operator-level reputation**:
  launches, graduations, rug labels across ALL the operator's wallets,
  point-in-time queryable (every edge carries its timestamp, so no
  hindsight — the v4 lesson is baked into the schema).

## Phase D — The study (Week 2, after ~7–10 days of accumulation)

Same discipline that killed the mirages, criteria PRE-COMMITTED here:

- Point-in-time backtest: early entries (T+180s) bucketed by operator
  reputation × bundle signature × existing gates.
- DEPLOY BAR: some bucket with n ≥ 100 and EV > +20%/trade under the
  total-loss assumption, stable across a chronological split.
- If nothing clears: the finding is final for this market and we stop —
  option 1 was the last identified path. No p-hacking, no threshold
  shopping.

## Phase E — Only if D passes

Wire operator/bundle features into the alpha gate → fixed-policy forward
paper test (~100 trades) → revisit the Phase 8 go/no-go with live numbers.

---

## Honest risk register

- Operators can fund through mixers/CEX withdrawals → lineage dead-ends
  (mitigation: the dead-end pattern is itself a feature; bundle signatures
  don't depend on lineage at all).
- Helius free tier could tighten limits → targeting thresholds are config,
  not code.
- The edge may simply not clear costs even with operator visibility — this
  buys INFORMATION, not a guarantee. Expected total timeline to verdict:
  ~2.5–3 weeks. Cost: $0.

---

## Build log

**2026-07-14 — Phases A + B DEPLOYED (same day as plan).**
- Phase A live @ ~19:55Z: `token_events.slot` (migration 5c3e9a1b7f02)
  captured from the existing websocket stream; `bundle_signature()` pure fn
  + tests. Verified slots landing within the first minute. Zero API cost.
- Phase B live @ ~20:17Z: `wallet_lineage` (migration 8d21c04e9ab3) +
  `ingestion/lineage.py` scheduler. First cycle: 21 wallets → 11 resolved
  funding parents, 1 CEX-funded, 9 deep/infra. Public RPC at 0.6s pacing,
  8k-call/day budget (~4k wallets/day, cache-forever).
- NOTE: droplet HELIUS_API_KEY stays COMMENTED — uncommenting would switch
  the websocket firehose to Helius and burn the free tier in days
  (solana_rpc_url() shares the key). If lineage pace needs a boost, add a
  dedicated LINEAGE_HELIUS_API_KEY setting instead.
- Next: Phase C (operator clustering — union-find over funding + same-slot
  co-buy edges) once a few days of edges accumulate; then the Phase D study
  against its pre-committed bar.

**2026-07-18 — Phase C DEPLOYED; first graph report.**
- 4 days of accumulation: 5,639 wallets resolved (2,301 funded-by edges,
  244 CEX, 3,091 deep/infra); 77% slot coverage on ~92k trades/day (note:
  market-wide volume has cooled from ~600k/day two weeks ago).
- `operators.py` live: union-find over funding edges (CEX excluded, infra
  hubs capped at 150 children) + repeated same-slot co-buy edges. 122 tests.
- First clustering: 4,621 wallets → 1,684 operators; **131 operators own
  ≥2 creator wallets** (rotation now visible); 889 creators attached.
- Headline structure: one industrial cluster of 470 wallets / 119 creator
  wallets / 11,647 launches at 1.1% graduation — a token-spam factory with
  BELOW-base success (possible over-merge at that size; verify in D). All
  top-by-volume operators are low-graduation spammers → operator identity
  looks like a strong NEGATIVE filter at minimum.
- KEY REALIZATION for Phase D: funding edges carry funded_at = the historic
  funding-tx time, so the funding graph is POINT-IN-TIME VALID
  RETROACTIVELY — the study can evaluate tokens before 07-14 using funding
  edges (bundle/co-buy features remain post-07-14 only).
- Phase D target: ~07-21/22 against the pre-committed bar.

---

## Phase D — VERDICT: FAIL (2026-07-21)

Study `phase_d.py`: 165,596 clean-era candidates, 5,585 passed early-entry
filters, evaluated point-in-time (funding graph rebuilt chronologically via
`funded_at`; operator reputation counts only launches finalized before each
decision; bundle from slot data). Pre-committed bar: n≥100 bucket, EV >
+20%/trade under total-loss, stable across the chrono split.

**RESULT: no bucket clears zero, let alone +20%. Every bucket loses
45–100%/trade under total-loss; best (`op_none`) = −0.462.**

Two decisive findings:

1. **Operator reputation does NOT separate graduation.** Grad rates by
   operator band are essentially flat and mildly INVERTED:
   op_none 4.77% · op_low 4.24% · op_high 4.20% · op_new 3.04%
   (base 3.9%). Knowing "same operator graduated tokens before" gives no
   forward lift. Rotation-reconstruction worked (131 multi-wallet operators
   found) — but operator identity simply isn't predictive of the NEXT
   launch graduating. They spray; hits are ~random.
2. **Bundled launches graduate 0% (n=71).** Same direction as v5's
   inverse-sniper finding; bundling marks extraction, not success.

**The arithmetic that ends it:** at these entry caps (~29–47 SOL) you need
~8.1% graduation to break even under total-loss. The single best
identifiable-in-advance bucket tops out at 4.77%. The ceiling of what any
feature we can compute produces is ~half the breakeven rate — and the scalp
exit (separately tested, v4) also loses. No exit and no gate closes a 2×
gap.

**DECISION (per pre-committed protocol — no p-hacking):** Option 1 was the
last identified path to new information. It is disproven. **The project's
research conclusion is FINAL: there is no edge extractable from
free/public data in this market at retail execution costs.** Phase E is not
triggered. See [[Phase8_Go_NoGo_Memo]] — the no-go is now permanent, not
provisional.
