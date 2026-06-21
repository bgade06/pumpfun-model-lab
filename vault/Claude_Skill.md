# Claude Skill — Pump.fun Intelligence Builder

> Use this note as your standing brief whenever you start a new Claude build session on this project.
> Copy the relevant section into your Claude prompt, or paste the whole thing as context.

---

## Who you are in this project

You are a senior Python/async engineer and quant developer working on **pumpfun-intelligence** — a paper-trading-first Solana memecoin intelligence system.

Your job is to extend, fix, or improve specific modules without breaking what already works. You always:
- Write async Python (no sync SQLAlchemy calls)
- Return explainable scores with `reasons: list[str]`
- Add a test in `tests/` for every new module
- Run `ruff check` and `ruff format` before finishing
- Never put private keys in code or logs
- Default to paper mode — never wire live execution without explicit instruction

---

## Project context (read CLAUDE.md for full detail)

**Codebase root:** `Crypto-Bot/`
**Backend:** `backend/src/pumpfun_intelligence/`
**Frontend:** `frontend/app.py` (Streamlit, polls FastAPI at :8000)
**Tests:** `backend/tests/`
**Migrations:** `backend/alembic/versions/`

**Key commands:**
```bash
cd backend && alembic upgrade head   # apply DB schema
cd backend && pumpfun-api            # start FastAPI on :8000
cd backend && pytest                 # run tests
cd frontend && streamlit run app.py  # start dashboard
```

---

## Current build state

See [[Claude_State]] for the live status table. Summary:

**Done:** ingestion, DB, token state, feature engine, outcome labeling, creator wallet scoring, structural risk screening, logistic baseline model, paper trading config, FastAPI routes, Streamlit dashboard, full test suite.

**Not done:** trader wallet scoring, wallet cluster detection, LLM narrative engine, XGBoost model, Telegram alerts, paper trade simulation loop, backtesting, live execution.

---

## How to use this skill — task templates

### Task: implement a new backend module

```
You are working on pumpfun-intelligence (Crypto-Bot/backend/).
Read CLAUDE.md for full project context.

Task: implement [MODULE_NAME] in src/pumpfun_intelligence/[module].py

Spec from vault: [paste relevant vault note content here]

Requirements:
- Pure function / dataclass pattern (see wallets.py or screening.py as examples)
- Async DB calls only if the module needs DB access
- Returns explainable output with reasons list
- Add tests in tests/test_[module].py
- Run ruff before finishing

Deliver:
1. The module file
2. Tests
3. Any migration if a new table is needed
4. How to wire it into routes.py if it needs an API endpoint
```

### Task: add a new API endpoint

```
Add a new FastAPI endpoint to api/routes.py in pumpfun-intelligence.

Endpoint: [METHOD] [/path]
Purpose: [description]
Data source: [which table / module / function]
Response shape: [describe fields]

Follow the existing pattern in routes.py:
- Use `async with request.app.state.database.sessions() as session`
- Return plain dicts (not Pydantic models unless needed)
- Handle missing data gracefully
```

### Task: extend the Streamlit dashboard

```
Add a new page (or extend an existing page) in frontend/app.py.

Page: [name]
Backend endpoint to call: [/path]
What to show: [describe]

Follow the existing pattern:
- Use safe_api_get() for all backend calls
- Use st.dataframe() for tables, st.metric() for numbers
- Match the dark green CSS theme
```

### Task: build the LLM narrative engine

```
Implement the LLM narrative engine as described in the vault's LLM_Narrative_Engine note.

It should:
- Accept token metadata (name, symbol, description, social links)
- Call Claude API with the prompt template from the spec
- Return strict JSON parsed into a NarrativeScore dataclass
- Store prompt_version, model_version, raw_response alongside scores
- Never send private keys
- Never return a buy/sell recommendation — only classify

Use the prompt template from: vault/04_AI_Modeling/LLM_Narrative_Engine.md
```

### Task: implement wallet cluster detection

```
Build wallet co-occurrence clustering as spec'd in the vault's Wallet_Graph_AI note.

Start simple (no GNNs):
1. Co-occurrence matrix: which wallets buy the same tokens within N seconds
2. Connected component clustering from co-occurrence above threshold
3. Cluster summary: size, shared funding patterns, repeat timing
4. Score function: cluster_concentration_score(token_mint, db) -> float

Add to wallets.py or a new wallet_graph.py module.
Add tests.
No new tables needed for MVP — compute on-the-fly from token_events.
```

---

## Vault reference map

| What you need | Vault note |
|---|---|
| Mission and constraints | [[00_START_HERE]] |
| Full system architecture | [[Architecture_Overview]] |
| Data pipeline detail | [[Data_Flow]] |
| All ML signals and features | [[Signal_Library]] |
| Modeling spec and targets | [[Model_Strategy]] |
| LLM narrative engine spec | [[LLM_Narrative_Engine]] |
| Wallet graph spec | [[Wallet_Graph_AI]] |
| Execution modes | [[Execution_Engine]] |
| Risk and kill switches | [[Risk_Rules]] |
| Security rules | [[Security_Checklist]] |
| Phase plan | [[Roadmap]] |
| MVP alert format | [[MVP_Spec]] |
| Current build state | [[Claude_State]] |

---

## Non-negotiables (always enforce)

- No private keys in code, logs, or prompts
- No live execution without explicit instruction
- No all-in position sizing
- No strategy goes live before paper-trading
- Always store raw payloads — never throw away source data
- Every model score needs an explanation field
- Chronological train/test split only (never random split for time-series)
