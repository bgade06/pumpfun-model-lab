# Roadmap

## Status (2026-06-21) — see [[Build_Status]]

- **Phase 0 Setup:** ✅ done (repo, env, Postgres, Redis, logging, tests, Alembic, Docker, deployed to a DigitalOcean droplet).
- **Phase 1 Data Capture:** ✅ done (PumpPortal launches/migrations + free on-chain Solana RPC trade decoding).
- **Phase 2 Token State / Features:** ✅ done (trade aggregation, time-windowed features, dynamic completeness).
- **Phase 3 Wallet Intelligence:** 🟡 partial (creator + trader/sniper scoring done; co-occurrence clustering not built).
- **Phase 4 Feature Engine:** ✅ done (windows 5/15/30/60/300s, live + backfill).
- **Phase 5 Outcome Labeling:** ✅ done (graduation + movement/rug/dev-sell; scheduler).
- **Phase 6 First Model:** 🟡 baseline + evaluation + edge-tracker built; **awaiting data** (~hundreds of graduated-with-trade positives, ~3 days) to confirm real edge. XGBoost not yet.
- **Phase 7 Paper Trading:** 🟡 engine done (staged exits, stop-loss, filters); PnL backtest blocked on full price paths (we only watch first ~8 min).
- **Phases 8–9 Live / Productization:** ⛔ not started (live execution intentionally deferred; paper only).

## Phase 0 — Setup

- Create GitHub repo.
- Create Python environment.
- Set up PostgreSQL.
- Set up Redis.
- Create `.env`.
- Add logging.
- Add tests.

## Phase 1 — Data Capture

Goal:
Collect every launch and trade event.

Deliverables:
- WebSocket ingestion.
- Raw event database.
- Basic token table.
- Reconnect logic.
- Feed health monitoring.

Success:
- 24 hours of stable collection.
- No major gaps.
- Raw payloads stored.

## Phase 2 — Token State

Goal:
Maintain live state for each token.

Deliverables:
- Token cache.
- Trade aggregation.
- Holder estimates.
- Market cap tracking.
- Migration tracking.

Success:
- Dashboard can show live tokens.

## Phase 3 — Wallet Intelligence

Goal:
Track wallets as the main edge.

Deliverables:
- Wallet history.
- Creator stats.
- Smart wallet scoring.
- Rug wallet scoring.
- Connected wallet clustering.

Success:
- Can identify top/bad wallets from history.

## Phase 4 — Feature Engine

Goal:
Generate machine learning features.

Deliverables:
- Feature windows.
- Historical backfill.
- Live feature computation.
- Feature storage.

Success:
- Feature rows generated for all tokens.

## Phase 5 — Outcome Labeling

Goal:
Create labels.

Deliverables:
- Graduated label.
- Peak market cap.
- Max drawdown.
- Rug/dev dump labels.
- Return multiple labels.

Success:
- Training dataset ready.

## Phase 6 — First Model

Goal:
Predict graduation.

Deliverables:
- Baseline model.
- XGBoost/LightGBM model.
- Calibration.
- Evaluation report.

Success:
- Top-score bucket materially outperforms baseline.

## Phase 7 — Paper Trading

Goal:
Validate live decisions without money.

Deliverables:
- Signal engine.
- Simulated entries/exits.
- Daily PnL.
- Error analysis.

Success:
- Positive expectancy over meaningful sample.

## Phase 8 — Limited Live Trading

Goal:
Small capital deployment.

Deliverables:
- Local signing or controlled API execution.
- Risk limits.
- Kill switches.
- Live monitoring.

Success:
- Stable execution and controlled losses.

## Phase 9 — Productization

Goal:
Turn into a trader tool.

Deliverables:
- Paid dashboard.
- Alert tiers.
- Wallet intelligence API.
- Backtest reports.
- User accounts.

---

## Related Notes

- [[MVP_Spec]] — Phase 1–2 scope in detail
- [[00_START_HERE]] — Build order this roadmap expands
- [[Architecture_Overview]] — Full system being built
- [[Claude_Master_Prompt]] — Master prompt to start building
- [[Prompt_01_Data_Ingestion]] — Phase 1 build
- [[Prompt_02_Wallet_Intelligence]] — Phase 3 build
- [[Prompt_03_Feature_Engine]] — Phase 4 build
- [[Prompt_04_Modeling]] — Phase 6 build
- [[Prompt_05_Paper_Trading]] — Phase 7 build
- [[Prompt_06_Dashboard]] — Phase 2 build
- [[Risk_Rules]] — Phase 8 constraints
- [[Security_Checklist]] — Phase 8 safety
- [[Claude_State]] — Live status of each phase
