# Claude State — Current Project Status

> This note tracks what is built, what is in progress, and what comes next.
> Update it whenever a phase completes or the plan changes.
> Last updated: 2026-07-18 — **authoritative current state lives in
> [[09_Project_Management/Build_Status]]**; this table is the summary.

---

## Build phases

| Phase | Goal | Status |
|---|---|---|
| 0 — Setup | Repo, env, DB, Redis, logging | ✅ Complete |
| 1 — Data capture | WebSocket ingestion, raw event DB | ✅ Complete |
| 2 — Token state | Live token cache, trade aggregation | ✅ Complete |
| 3 — Wallet intelligence | Creator/trader scoring + operator clustering | ✅ Complete (wallet-graph Phases A–C live 07-18) |
| 4 — Feature engine | Time-windowed ML features | ✅ Complete |
| 5 — Outcome labeling | Graduation / rug labels | ✅ Complete |
| 6 — First model | Logistic baseline + evaluation | ✅ Complete (edge tracker live) |
| 7 — Paper trading | Simulated entries/exits, expectancy | ✅ Complete — full loop live since 06-21; strategy `tight_scalp_v3_2` |
| 8 — Limited live trading | Real execution with caps | ⛔ **NO-GO 2026-07-14** ([[09_Project_Management/Phase8_Go_NoGo_Memo]]) — reopens only if wallet-graph Phase D clears its pre-committed bar (~07-21/22) |
| 9 — Productization | Paid dashboard, alert tiers | ❌ Not started |

---

## What is built (Crypto-Bot/)

### Backend — `backend/src/pumpfun_intelligence/`

- **Ingestion** — PumpPortal WebSocket + free Solana RPC trade stream. Both off by default; enable via `.env`.
- **DB layer** — PostgreSQL + asyncpg + SQLAlchemy async ORM. 4 tables: `tokens`, `token_events`, `token_features`, `outcomes`. Alembic migrations.
- **Token state** — `token_state.py` aggregates raw trade events into `TokenTradeState` (holders, buy/sell ratio, volume, market cap).
- **Feature engine** — `feature_engine.py` computes features at 5 / 15 / 30 / 60 / 300 s windows. Runs as a background scheduler. Historical backfill on startup.
- **Outcome labeling** — `labeling.py` finalizes graduation labels after `graduation_label_horizon_seconds` (default 6 h). Runs as background scheduler.
- **Creator wallet scoring** — `wallets.py → score_creator_wallet()`. Explainable 0–100 reputation score with band (trusted / neutral / caution / limited_evidence). Requires ≥ 3 launches for signal.
- **Structural risk screening** — `screening.py → assess_structural_risk()`. Eligibility gate: needs ≥ 10 trades and ≥ 10 holders. Scores creator repeat launches, identical names, high velocity.
- **Graduation model** — `modeling.py`. Logistic regression baseline with chronological train/test split. AUC, top-bucket lift, calibrated probabilities. Training gated on minimum sample requirements.
- **Paper trading config** — `paper_trading.py`. Staged take-profit ladder (25% @ 2x, 25% @ 3x, 25% @ 5x, 25% trailing). Stop-loss. Entry filters. Simulated trade recording not yet live.
- **API** — FastAPI at `:8000`. Routes: `/tokens`, `/tokens/{mint}`, `/opportunities`, `/wallet/{address}`, `/wallet/creators`, `/paper/strategy`, `/model/readiness`, `/model/evaluation`, `/dashboard/summary`, `/feed/status`.

### Frontend — `frontend/app.py`

Streamlit, 6 pages. Polls backend every 5 s. Dark green theme.
- Live scanner (token table + drill-down)
- Opportunities / research queue
- Wallet intelligence (creator reputation table + detail)
- Paper trading strategy view
- Model readiness + baseline evaluation
- System health

---

## What is NOT yet built

| Module | Vault spec | Notes |
|---|---|---|
| Trader/smart-money wallet scoring | [[Wallet_Graph_AI]] | Stub in `wallets.py`; needs trade data |
| Wallet co-occurrence / cluster detection | [[Wallet_Graph_AI]] | Phase 3 |
| LLM narrative engine | [[LLM_Narrative_Engine]] | Calls Claude API to classify token names/descriptions |
| XGBoost / LightGBM model | [[Model_Strategy]] | Logistic baseline works; upgrade for Phase 6 |
| Telegram / Discord alerts | [[MVP_Spec]] | Config keys exist (`TELEGRAM_BOT_TOKEN`); sending not wired |
| Paper trade simulation (live) | [[Prompt_05_Paper_Trading]] | Config done; entry signal → simulated order loop not built |
| Backtesting pipeline | [[Model_Strategy]] | Phase after paper trading proves positive expectancy |
| Live execution | [[Execution_Engine]] | Intentionally last |

---

## Immediate next steps

1. Turn on ingestion (`INGESTION_ENABLED=true` or `RPC_TRADE_INGESTION_ENABLED=true`) and let data accumulate for ≥ 24 h.
2. Once trade events exist, implement `score_trader_wallet()` in `wallets.py`.
3. Build wallet co-occurrence matrix and connected-component clustering.
4. Wire Telegram alerts to the existing screening/scoring output.
5. Build the paper trade simulation loop: model signal → simulated entry → position monitor → staged exit.

Use [[Claude_Master_Prompt]] and the [[Prompt_02_Wallet_Intelligence]] prompt to drive the next Claude build sessions.

---

## Known data gaps

- Trade ingestion is disabled by default — no buy/sell events yet in most setups.
- Trader wallet scoring requires trade history; returns empty until ingestion is on.
- Graduation labels require 6 h of runtime minimum before any positives accumulate.
- LLM narrative features are all zero / absent until the narrative engine is built.

---

## File locations

| Thing | Path |
|---|---|
| CLAUDE.md (project context) | `Crypto-Bot/CLAUDE.md` |
| Backend entrypoint | `Crypto-Bot/backend/src/pumpfun_intelligence/main.py` |
| Config | `Crypto-Bot/backend/src/pumpfun_intelligence/config.py` |
| ORM models | `Crypto-Bot/backend/src/pumpfun_intelligence/db/models.py` |
| All API routes | `Crypto-Bot/backend/src/pumpfun_intelligence/api/routes.py` |
| Streamlit dashboard | `Crypto-Bot/frontend/app.py` |
| Alembic migrations | `Crypto-Bot/backend/alembic/versions/` |
| Tests | `Crypto-Bot/backend/tests/` |
| `.env` template | `Crypto-Bot/backend/.env.example` |

---

## Related Notes

- [[00_START_HERE]] — Mission and build order
- [[Architecture_Overview]] — Full system map
- [[Roadmap]] — Phase-by-phase plan
- [[MVP_Spec]] — MVP scope and alert format
- [[Wallet_Graph_AI]] — Next major module to build
- [[LLM_Narrative_Engine]] — Narrative scoring (Phase 4+)
- [[Model_Strategy]] — ML pipeline spec
- [[Execution_Engine]] — Live execution (last phase)
- [[Risk_Rules]] — Hard limits in effect
- [[Claude_Master_Prompt]] — Master build prompt
