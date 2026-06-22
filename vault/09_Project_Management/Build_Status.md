# Build Status — 2026-06-21

Single source of truth for where the system actually is. See [[Roadmap]] for the phase plan.

## Live deployment

- Running 24/7 on a **DigitalOcean droplet** (Ubuntu 24.04, 2 GB RAM + 2 GB swap), NYC1.
- Full stack in Docker (`docker compose`): `postgres`, `redis`, `backend`, `frontend`, all `restart: unless-stopped`.
- Collecting from a **fresh DB** as of this date; laptop is no longer the host.
- Dashboard via SSH tunnel: `ssh -i ~/.ssh/do_collector -L 8501:127.0.0.1:8501 root@<IP>` → http://localhost:8501.
- Deploy/update steps: [[../../DEPLOY.md]] (repo is private — code copied via tar+scp, not git clone).

## What's built (verified)

- **Phase 1 — Ingestion:** PumpPortal WebSocket (new-token + migration, free), reconnect/backoff, feed health.
- **Phase 2 — Token state + features:** `token_state.aggregate_trades` (buy/sell flow, holders, concentration, market cap, bonding progress), `feature_engine` time-windowed rows with dynamic `data_completeness`; `bonding_curve_progress` persisted.
- **Phase 3 — Wallet intelligence:** creator reputation (`score_creator_wallet`) + trader smart-money/sniper scoring (`score_trader_wallet`), `/wallet/traders`, `/tokens/{mint}/traders`, sniper-domination flag on `/opportunities`. Clustering NOT built (needs transfer data).
- **Phase 5 — Labeling:** `labeling.finalize_due_outcomes` (graduation + movement/rug/dev-sell labels) with scheduler.
- **Phase 6 — Model:** dependency-free logistic graduation baseline + evaluation (AUC / top-bucket lift), `/model/evaluation`, and the **model-edge tracker** (`model_evaluations` table, periodic retrain snapshots, `/model/history`, dashboard "Edge over time").
- **Phase 7 — Paper trading:** engine with staged exits (25% @ 2x/3x/5x), trailing stop, stop-loss, entry filters (`/paper/strategy`). Backtest over real price paths NOT yet possible (see limitation below).
- **Infra:** Alembic migrations, 81 passing tests, ruff clean, containerized, disk-bounded.

## The data source decision (important)

- PumpPortal **trade** stream is metered (costs SOL + needs key) → not used.
- **Trades come free from on-chain:** `ingestion/solana_rpc.py` `logsSubscribe`s to the pump.fun program and decodes the Anchor TradeEvent in pure Python. No key, no fees. See [[Current_Data_Source_Notes]].
- **Helius free tier is NOT viable** for this volume: measured ~5–6 days to burn 1M credits even with selective streaming (pump volume is concentrated in the early window we watch). Default = free public Solana RPC.
- **Selective streaming**: only watches each token's first ~8 min (capped concurrency) — keeps volume/cost bounded.

## Current limitation / what to watch

- Because we only watch the first ~8 min, we get **graduation labels + early features** (the validatable target) but **NOT full price paths** → return/exit/paper-trading PnL validation needs longer watch windows (future work).
- **Bottleneck = positive examples with trade features.** Graduations arrive ~8/hr → ~3 days of uptime → a few hundred gold positives → enough to judge real edge.
- **Next step:** let it collect, watch the "Edge over time" trend; when AUC + top-bucket lift hold steady at a meaningful positive count, the graduation model has real edge. Only then tighten screening/entry around it.

## Not built / deferred

Wallet clustering, LLM narrative engine, XGBoost/LightGBM, Telegram alerts, live execution (intentionally — paper only).
