# CLAUDE.md — Pump.fun Intelligence

Paper-trading-first Solana memecoin intelligence system. Listens to Pump.fun token
launches, scores them for graduation probability and structural risk, and simulates
trades. **Live execution is disabled.** All modes default to paper.

---

## Project layout

```
Crypto-Bot/
├── backend/                    # Python service (the real system)
│   ├── src/pumpfun_intelligence/
│   │   ├── main.py             # FastAPI app + lifespan (startup tasks)
│   │   ├── config.py           # Pydantic Settings, reads .env
│   │   ├── events.py           # Event normalisation (new_token, trade, migration)
│   │   ├── db/
│   │   │   ├── models.py       # SQLAlchemy ORM: Token, TokenEvent, TokenFeature, Outcome
│   │   │   ├── repository.py   # DB query helpers
│   │   │   ├── session.py      # Async session factory (Database class)
│   │   │   └── base.py         # DeclarativeBase
│   │   ├── ingestion/
│   │   │   ├── pumpportal.py   # PumpPortal WebSocket ingestor
│   │   │   ├── solana_rpc.py   # Direct Solana RPC trade ingestor (free, no key)
│   │   │   └── health.py       # FeedHealth (connected, last_event_at)
│   │   ├── token_state.py      # TokenTradeState aggregate from raw events
│   │   ├── feature_engine.py   # Time-windowed feature rows (5s/15s/30s/60s/300s)
│   │   ├── wallets.py          # CreatorReputation + TraderReputation scoring
│   │   ├── screening.py        # StructuralRiskAssessment (eligibility gate)
│   │   ├── labeling.py         # Outcome labeling (graduated/not after horizon)
│   │   ├── modeling.py         # Logistic baseline, dataset_readiness, train/eval
│   │   ├── paper_trading.py    # PaperTradingConfig + staged exit logic
│   │   ├── api/routes.py       # All FastAPI endpoints
│   │   └── logging.py          # Structured logging setup
│   ├── alembic/                # DB migrations (run `alembic upgrade head`)
│   ├── tests/                  # pytest-asyncio test suite
│   └── pyproject.toml          # deps: fastapi, sqlalchemy[asyncio], asyncpg, pydantic-settings
├── frontend/
│   └── app.py                  # Streamlit dashboard (6 pages, polls FastAPI at :8000)
├── vault/                      # Obsidian planning vault (mirrored from Cryto Trading/)
└── docs/                       # Architecture.md, Roadmap.md
```

---

## Key commands

```bash
# From backend/
alembic upgrade head                    # apply migrations (required before first run)
pip install -e ".[dev]"                 # install with dev deps
pumpfun-api                             # start FastAPI on :8000
pytest                                  # run all tests
ruff check src tests && ruff format src tests   # lint + format

# From frontend/
streamlit run app.py                    # dashboard (needs API at :8000)
```

---

## Architecture in one pass

```
PumpPortal / Solana RPC WebSocket
        │
        ▼
pumpportal.py / solana_rpc.py    — normalise → TokenEvent rows (raw_payload kept)
        │
        ▼
feature_engine.py                — compute features at 5/15/30/60/300s windows
        │                          stored in token_features (JSONB + numeric scores)
        ▼
wallets.py                       — CreatorReputation (score 0–100, explainable band)
screening.py                     — StructuralRiskAssessment (risk score + eligibility gate)
modeling.py                      — logistic baseline → graduation_probability
        │
        ▼
api/routes.py                    — /tokens, /opportunities, /wallet/creators,
                                   /paper/strategy, /model/readiness, /model/evaluation
        │
        ▼
frontend/app.py (Streamlit)      — polls every 5s, 6-page dashboard
```

---

## Data models (ORM — db/models.py)

| Table | Purpose |
|---|---|
| `tokens` | One row per mint; status: bonding → migrated |
| `token_events` | Raw immutable event log (new_token / trade / migration) |
| `token_features` | Time-windowed feature JSONB rows, one per (mint, window_seconds) |
| `outcomes` | Finalized labels: graduated, rugged, dev_sold_early, return multiples |

Migrations are in `alembic/versions/`. Never edit the schema manually — always add a migration.

---

## Config (.env keys)

| Key | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://pumpfun:pumpfun@localhost:5432/pumpfun` | asyncpg driver required |
| `REDIS_URL` | `redis://localhost:6379/0` | not yet used in hot path |
| `INGESTION_ENABLED` | `false` | set true to start PumpPortal WebSocket |
| `RPC_TRADE_INGESTION_ENABLED` | `false` | free Solana RPC trade stream |
| `HELIUS_API_KEY` | unset | overrides solana_rpc_ws_url if provided |
| `PUMPPORTAL_API_KEY` | unset | required only for paid trade stream |
| `TRADING_MODE` | `paper` | only valid value; live execution not implemented |
| `GRADUATION_LABEL_HORIZON_SECONDS` | `21600` | 6 h; tokens not migrated by then → negative label |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | unset | alert plumbing not yet built |

---

## Coding conventions

- **Async everywhere** — all DB calls use `async with session` from `db/session.py`. Never use sync SQLAlchemy calls.
- **Pure scoring functions** — `wallets.py`, `screening.py`, `modeling.py` are stateless dataclass-returning functions. They take plain Python values, not ORM objects. Unit-testable without a DB.
- **Raw payloads are immutable** — `token_events.raw_payload` is never modified after insert. Features are recomputed from events, not patched.
- **Model versions** — `token_features.model_version` must be set on every feature row. Never overwrite existing rows; insert a new one.
- **Explainability required** — every score must carry a `reasons: list[str]` or equivalent. No black-box scores.
- **No private keys in code or logs** — env vars only. The `.env` file is gitignored.
- **Ruff** — linter and formatter. Run before committing. Config in `pyproject.toml`.
- **Tests** — add a test in `tests/` for every new module. `pytest-asyncio` with `asyncio_mode = "auto"`.

---

## What is and isn't built

### Built ✅
- PostgreSQL schema + Alembic migrations
- PumpPortal WebSocket ingestor (new token, trade, migration events)
- Solana RPC trade ingestor (free, no API key)
- Token state aggregation (`token_state.py`)
- Time-windowed feature engine (5 / 15 / 30 / 60 / 300 s)
- Outcome labeling (graduation horizon, finalize_due_outcomes scheduler)
- Creator wallet reputation scoring (explainable 0–100 bands)
- Structural risk screening (eligibility gate)
- Logistic regression graduation baseline (`modeling.py`)
- Paper trading config + staged-exit ladder (`paper_trading.py`)
- Full FastAPI route layer
- Streamlit dashboard (6 pages: scanner, opportunities, wallet intelligence, paper trading, model performance, system health)
- Full pytest suite

### Not yet built ❌
- Trader/smart-money wallet scoring (stub exists in `wallets.py`)
- LLM narrative engine (classified in vault as `LLM_Narrative_Engine`)
- Wallet graph / cluster detection (`Wallet_Graph_AI`)
- Telegram / Discord alert sending
- XGBoost / LightGBM model (only logistic baseline exists)
- Live execution (intentionally deferred)
- Backtesting pipeline

---

## What to work on next (from Roadmap Phase 3–4)

1. Enable trade ingestion (`RPC_TRADE_INGESTION_ENABLED=true`) and collect data.
2. Implement `score_trader_wallet()` in `wallets.py` once trade events accumulate.
3. Build the wallet co-occurrence / cluster detection module.
4. Add XGBoost model path in `modeling.py` alongside the logistic baseline.
5. Wire up Telegram alerts via the existing config keys.

See `vault/09_Project_Management/Roadmap.md` for full phase plan.
