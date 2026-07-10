# Exit-policy sweep — 2026-07-01

Replayed all **2,133 closed paper trades** (droplet DB, real recorded price paths)
under 8 exit policies × 2 slippage assumptions. Script: `exit_sweep.py` (run in
backend container); raw output `/root/exit_sweep_out.json` on droplet.

## Headline findings

1. **At the assumed 300 bps/side slippage, every config × every alpha bucket is
   net-negative.** The current live config loses the least but still loses.
2. **At 100 bps/side, the 80–89 alpha bucket turns net-positive under several
   exit policies.** Best performers (n=220 trades in bucket):
   - `scalp_all_at_1.15x` (sell 100% at 1.15×, stop 25%): **+0.419 SOL, 69.1% win**
   - `tight_ladder 1.15/1.3/1.5`: +0.370 SOL, 57.3% win
   - `trail_only_15`: +0.278 SOL, 47.3% win
   - `scalp_all_at_1.2x`: +0.196 SOL, 64.5% win
3. Alpha remains monotonically predictive in every config (60s < 70s < 80s).
4. The 2× first take-profit (v1) was indeed the worst family, but exit tuning
   alone does NOT rescue the system at 300 bps — **the entire edge lives inside
   the execution-cost assumption.**

## Interpretation

The strategy's gross edge in the 80+ bucket is roughly **2–6% per trade** —
smaller than the 6% round-trip cost we were assuming, larger than an optimistic
~2% round trip. Which one is real is now THE question. Real pump.fun costs =
1% protocol fee each way + bonding-curve price impact (computable exactly from
virtual reserves we already store) + priority fee + entry latency drift.

## Caveats

- n=220 in the deciding bucket → still noise-prone; needs walk-forward check.
- Simulated entries fill at signal-time price; real entries land seconds later
  (adverse drift not yet modeled).
- Capacity: 0.05 SOL positions. Bigger size → bigger curve impact → edge decays.

## Next actions (agreed 7-day direction)

Replace assumed slippage with exact bonding-curve cost model + latency-lagged
fills, re-run sweep; if 80+ bucket survives → deploy scalp-style exits + alpha 80
gate to live paper loop and validate forward. See [[Roadmap]] Phase 7→8 gate.

---

# Day 1 result — realistic-execution re-run (same day)

`exit_sweep2.py`: exact costs (1% pump.fun fee/side + curve impact
`size/vSol`, `vSol = sqrt(mc·32.19)` from the shared constant product) +
entry fills lagged 5s/15s to the first actual trade + exits filled at the
NEXT tick. Grid: 5 exit configs × lag {5,15}s × size {0.05, 0.5, 2} SOL,
plus chronological walk-forward halves.

**Findings (raw: `/root/exit_sweep2_out.json` on droplet):**

1. **Whole sample, realistic costs, 0.05 SOL:** alpha 80–89 is ~breakeven at
   best (tight_ladder +0.004 SOL / +0.04%/trade; scalp1.15 −0.9%/trade).
   Everything below alpha 80 loses under every config. The earlier 100 bps
   flat assumption was slightly optimistic (real round trip ≈ 2.1–2.4% at
   0.05 SOL incl. next-tick fills).
2. **Walk-forward second half (n=121, alpha 80–89): POSITIVE across all four
   scalp/tight configs** — scalp1.2 +3.45%/trade (63.6% win), tight_ladder
   +3.63%/trade (58.7% win), scalp1.15 +1.5% (66.1% win). First half was
   negative. Plausible cause: model+return-score entry gating and tighter
   ladder deployed mid-sample (@ 64692eb) improved entry quality — but
   regime noise can't be excluded. This is THE hypothesis to validate forward.
3. **Capacity is tiny.** At 0.5 SOL all buckets negative (impact ~0.7–0.9%/side
   at typical vSol 57–70); at 2 SOL deeply negative (~3%/side). Viable size
   ceiling ≈ 0.1–0.25 SOL/trade at current edge. Real-money ceiling at current
   funnel (~12–20 alpha-80 trades/day): roughly 0.1–0.5 SOL/day gross IF the
   second-half edge is real. Widening the alpha-80+ funnel matters more than
   size.
4. Entry latency 5s→15s degrades scalp1.2 from −1.1% to −1.1%→ (mixed, small);
   speed matters but isn't the main story at these sizes.

**Decision:** proceed to Day 3 — deploy `tight_ladder 1.15/1.3/1.5 (trail 20%,
stop 30%)` or `scalp 1.2` exits + alpha-80 min entry to the live paper loop;
validate on ~100+ fresh closed trades before any Phase 8 talk.

---

# DEPLOYED — strategy cutover

**Cutover: 2026-07-01T23:42Z** (commit `7229776`, droplet backend rebuilt,
health ok, RPC feed reconnected, strategy `tight_scalp_v3` confirmed via
`/paper/strategy`): ladder 1.15/1.3/1.5 (0.34/0.33/0.33), stop 30%, trail 20%,
slippage 150 bps/side (realistic: 1% fee + curve impact + latency allowance;
old 300 bps overstated ~3x), alpha-80 entry gate unchanged.

**Forward-validation protocol:** judge ONLY trades with `opened_at >= cutover`
(the ~246 positions open at cutover get v3 exits applied retroactively to
their price history — excluded from the test). Success bar: after ~100+ fresh
closed trades, 80+ bucket avg PnL > 0 with win rate consistent with the
backtest (~55-65%). If it holds → write Phase 8 go/no-go memo. If negative →
the second-half edge was regime noise; stop and rethink entry signal.

---

# 2026-07-02 00:20Z — zombie-position bug found & fixed

Telegram went quiet → investigation found 245/246 "open" positions could
never close: tokens that die instantly or **graduate off the bonding curve**
stop emitting pump-program trade events, so the monitor's empty-series check
skipped them forever (oldest stuck since 06-22; 23 were graduated tokens —
our predicted winners, unobservable after migration). Losses/outcomes were
never booked → track record silently overstated.

**Fix (deployed, verified 245→2 open):** past max hold with no observable
prices → force-close at entry minus round-trip costs, reason-tagged, one
Telegram summary instead of 245 pings. `/paper/expectancy?since=` added for
clean post-cutover reads.

**Structural finding for the roadmap:** entry requires bonding ≥60%, so real
winners graduate minutes after entry and leave our feed. The forward test is
therefore biased AGAINST the strategy (winner upside censored at ~breakeven;
on-curve dumps fully counted). **Next build item: post-graduation price
ingestion (PumpSwap/Raydium pools) so the payoff we're predicting is actually
measured.** Until then, treat forward results as a LOWER BOUND on edge.

---

# 2026-07-02 ~01:0xZ — post-graduation price feed LIVE

`ingestion/graduated_prices.py`: every 30s, one batched GET to Jupiter's free
price API (`lite-api.jup.ag/price/v3`, no key, zero cost) for open paper
positions on migrated tokens → SOL market cap stored as `price_snapshot`
TokenEvents (mc = usdPrice/SOL_usd × 1B supply). Paper monitor's series now
includes snapshots, so graduated winners ride the staged exits instead of
being censored at ~breakeven. Feature engine / token state / wallet scoring
still filter `trade` only; retention pruning covers snapshots; outcome
labeling gains the extra observations (by design). Gotcha: Cloudflare 403s
Python-urllib's UA — send a curl UA. Verified end-to-end in the container
(fetch → 288 SOL mc for a fresh migration). Config:
`GRADUATED_PRICE_POLL_ENABLED` (default true) / `GRADUATED_PRICE_POLL_SECONDS`.

The graduation blind spot is CLOSED for all positions opened from now on.
Forward test remains judged from cutover 2026-07-01T23:42Z; winners that
graduate are now measured, so results are no longer a lower bound after this
point.

---

# 2026-07-04 — forward test RESET after two systemic bugs found

3-day check-in found only 4 post-cutover trades, all zombie-swept. Two causes:

1. **Paper loop dead since 07-03T11:03Z**: `build_training_rows`' uncapped
   `mint IN (...)` crossed asyncpg's 32767-bind-param limit at ~363k labeled
   outcomes → every 20s cycle raised → no entries, no monitoring. Fixed:
   positives capped 6000 / negatives 24000 (seeded), IN list chunked at 10k,
   and entry/monitor halves now fail independently.
2. **Held tokens were never price-watched (root cause of ALL zombies):**
   `_recent_candidates` appended open positions at the TAIL of the subscribe
   list; fresh launches saturate the 150 slots every reconcile, so held mints
   never got subscriptions → zero post-entry prices → 245 pre-cutover zombies
   + 4/4 forward sweeps. Fixed: held mints take slots first.

Also added: per-cycle log of which entry filter blocks alpha-eligible
candidates (first sample: net-flow/model-score/return-score all near-miss —
gates stack tightly; tune with data, not vibes).

**NEW FORWARD-TEST CUTOVER: 2026-07-04T22:45Z** (all prior forward data
invalid — unobservable positions). Same success bar: ~100+ closed trades,
80+ bucket net-positive. Judge via
`/paper/expectancy?since=2026-07-04T22:45:00Z`.

---

# 2026-07-07 — entry-gate sweep + tight_scalp_v3_1 deployed

3-day clean forward read: 9 trades, 6W/3L, +0.046 SOL (+10%/trade), ZERO
zombies/crashes — machinery fully sound, but ~3 entries/day = month to verdict.
Blocked-log showed net-flow≥20 as top blocker + return-score gate smearing
(model trained on zombie-era outcomes).

**Entry-gate sweep** (`entry_sweep.py`, 12,383 near-graduation mints / 9 days,
production scoring at 30s decision steps, tight_scalp_v3 exits, exact costs):

| config | tr/day | win% | avg% |
|---|---|---|---|
| a80_f20_m50 | 23 | 48.8 | −2.61 |
| a75_f20_m50 | 26 | 51.7 | **−0.63** |
| a80_f20_m40 | 23 | 49.0 | −2.58 |
| a80_f10_m50 | 64 | 50.0 | −3.15 |
| a75_f10_m40 | 76 | 49.3 | −2.77 |
| a85_f20_m50 | n=1 | — | — |

**CENSORING CAVEAT: absolute PnL here is biased DOWN** — 42-44% of paths
truncate at the old watcher bug's window, and censored trades were net
POSITIVE at truncation (winners cut short, dumps fully observed). Only
relative comparisons are valid; the clean live forward test is the only
unbiased absolute number.

**Findings:** (1) net-flow≥20 is real signal — halving it makes every trade
~0.6% worse; KEEP. (2) model 0.5 vs 0.4 indistinguishable; KEEP 0.5.
(3) alpha 75 > alpha 80 — same tokens entered EARLIER (score crosses 75
before 80) outperform; waiting for 80 buys the top of the mini-run.
(4) alpha 85 kills the funnel (1 trade/9d).

**Deployed v3.1 (cutover 2026-07-07T~19:35Z):** min_alpha 75, return floor
0.45 (loosened not removed — trained on dirty data but passed 9/9 profitable
clean trades; recorded per-entry so its value is measurable post-hoc). All
else unchanged. Master forward filter stays since=2026-07-04T22:45Z; the
expectancy buckets now measure 75-79 vs 80-89 separately (self-testing).
Expect ~12-20 entries/day → ~100-trade verdict in ~1 week.

---

# 2026-07-10 — v3.2: return gate demoted to observational; regime read

2-day v3.1 read: 19 closed, 26% win, −0.238 SOL; entries collapsed 14→4→1/day.
Diagnosis in two cuts:

1. **Band split acquitted the v3.1 loosening**: trades scoring ≥0.55 (would
   have passed v3) went 1/8 wins −0.202; the newly admitted 0.45–0.55 band
   went 4/11 −0.036. The strict band did WORSE → the return model is
   anti-selective so far, and the losses were regime-wide (avg peak fell
   1.47→1.24 — candidates stopped running for 2 days).
2. **Doom-loop confirmed**: the return model trains on our own closed trades;
   the cold streak dragged emitted scores to avg 0.31 (zero ≥0.45 in 6h),
   choking the funnel shut. Self-referential gate + losing streak = frozen
   test.

**v3.2 (cutover 2026-07-10T~03:1xZ):** require_expected_return_score=False,
min 0.0 — scores still computed + recorded per entry; verdict on the signal
at n≥100 clean trades via reasons-based band split. Fixed policy now has no
self-referential feedback. Alpha 75 floor kept (harmless; all entries land
80+ anyway). Cumulative clean-era: 28 closed, −0.21 SOL — inside noise for
n=28; the 100-trade bar stands. Watch: entry rate should recover to
~15-25/day with the choke removed.
