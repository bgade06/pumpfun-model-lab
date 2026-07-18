# Build Status — 2026-07-18

Single source of truth for where the system actually is. History of every
experiment: [[../05_Trading_Logs/2026-07-01_Exit_Sweep|the trading log]].
Verdict + rationale: [[Phase8_Go_NoGo_Memo]]. Active research line:
[[Wallet_Graph_Plan]].

## Headline state

- **Phase 8 (live trading): NO-GO** (2026-07-14). Every strategy family —
  late-entry scalp (measured live), early scalp, hold-to-graduation,
  post-graduation continuation, buyer-composition — tested point-in-time
  with realistic costs; none clears. $0 real money lost; paper-first rule
  held throughout.
- **Active line: wallet-graph intelligence** (the one identified path to
  new information). Phases A–C deployed 07-14→07-18; Phase D study due
  ~07-21/22 against a PRE-COMMITTED bar (n≥100 bucket, EV > +20%/trade
  under total-loss, chrono-stable). Fail → final stop for this market.
- Paper loop still runs (`tight_scalp_v3_2`, alpha-75 gate, tight ladder
  1.15/1.3/1.5, stop 30%, observational return score, realistic 150 bps
  costs) — kept as the measurement harness, not as a money-maker.

## Live deployment

- DigitalOcean droplet (NYC1, 2 GB + swap), 4 containers via compose,
  `restart: unless-stopped`; DO credits currently cover the cost.
- Dashboard: `ssh -i ~/.ssh/do_collector -L 8501:127.0.0.1:8501 root@<IP>`
  → http://localhost:8501. Deploys via tar+scp + `docker compose up -d
  --build backend` (private repo; strip macOS `._*` files).
- Data feeds (all free): PumpPortal launches/migrations, public Solana RPC
  trade firehose (selective, held-positions-first), Jupiter price polling
  for graduated held tokens, targeted funding-lineage RPC (8k calls/day
  budget). ⚠️ Never uncomment HELIUS_API_KEY on the droplet — it would
  switch the trade websocket to Helius and burn the free tier in days.

## What's built beyond the 06-21 state

- **Strategy iterations (all logged in the trading log):** realistic
  cost model (fee + curve impact), exit sweep → tight ladder; entry-gate
  sweep (12,383 tokens); v3 → v3.1 → v3.2 (return gate demoted to
  observational after its self-referential doom loop).
- **Observability fixes that made measurement honest:** zombie-position
  sweep; held-token subscription priority (root cause of ALL unobservable
  positions); post-graduation Jupiter price feed; asyncpg 32767-param fix;
  independent entry/monitor failure domains; blocked-entry reasons log;
  `/paper/expectancy?since=`.
- **Wallet-graph layer:** `token_events.slot` + `bundle_signature()`
  (Phase A); `wallet_lineage` + `ingestion/lineage.py` funding resolver
  (Phase B); `operators.py` union-find clustering with CEX/infra guards
  (Phase C). First graph: 4,621 wallets → 1,684 operators, 131 operators
  holding ≥2 creator wallets; one 470-wallet spam factory (119 creators,
  11.6k launches, 1.1% graduation — below base).
- 122 passing tests; Alembic head `8d21c04e9ab3`.

## Key research findings (what we know that most people don't)

1. Alpha ranks tokens correctly but the edge (~2–6% gross) does not clear
   ~2.3% round-trip costs at any tested gate/exit combination.
2. Proven-creator lift is real (~2.4×) but insufficient — and per-wallet
   reputation is defeated by rotation (operators hold many wallets).
3. Graduates DUMP post-migration (median at 0.05× graduation cap within
   days) — no payoff beyond the curve.
4. The sniper/bundler networks are the informed players (organic-looking
   tokens graduate ~0%); public trade flow shows their footprints only
   after the fact.
5. Methodology is the moat: point-in-time discipline killed three
   +100%-EV mirages (hindsight-leaked creator stats, censored backtests,
   self-referential gates).

## Watch / limitations

- Market regime: pump.fun volume cooled ~600k → ~90k trades/day over two
  weeks (reduces study power and candidate flow).
- Bundle/slot features exist only from 07-14 (no backfill possible);
  funding edges are retroactively point-in-time valid via `funded_at`.
- Chronic-but-harmless: public-RPC subscription rate-limit reconnects
  (~100/day), occasional DB-pool blips on the 1 vCPU box.

## Not built / deferred

LLM narrative engine, XGBoost/LightGBM (premature until an edge exists),
live execution (gated on Phase D passing + forward validation).
