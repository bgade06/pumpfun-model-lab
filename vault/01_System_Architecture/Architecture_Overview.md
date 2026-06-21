# Architecture Overview

## High-Level System

```text
Pump.fun / Solana Events
        |
        v
Real-Time Data Layer
        |
        v
Raw Event Database
        |
        v
Feature Engineering
        |
        v
Wallet Graph Intelligence
        |
        v
AI + ML Scoring Engine
        |
        v
Risk Filter
        |
        v
Alert / Paper Trade / Live Trade
        |
        v
Trade Journal + Outcome Labels
        |
        v
Model Improvement Loop
```

## Modules

### 1. Data Ingestion
Collect:
- New token launches.
- Token trades.
- Account/wallet trades.
- Migration events.
- Creator wallet history.
- Holder concentration.
- Bonding curve progress.
- AMM pool data after migration.
- Social metadata if available.

### 2. Storage
Use PostgreSQL for durable historical data.

Use Redis for:
- Hot token cache.
- Recently seen wallets.
- Live scores.
- Rate-limit control.
- WebSocket heartbeat status.

### 3. Feature Engine
Compute features within time windows:

- First 5 seconds.
- First 15 seconds.
- First 30 seconds.
- First 1 minute.
- First 5 minutes.
- First 15 minutes.

### 4. Wallet Intelligence
The strongest edge likely comes from wallet behavior.

Track:
- Creator history.
- Funding wallet.
- Connected wallets.
- Early buyers.
- Known smart wallets.
- Known rug wallets.
- Wallet profitability.
- Wallet timing behavior.

### 5. ML Scoring
Start simple:
- Logistic regression baseline.
- XGBoost / LightGBM.
- Calibration layer.

Then add:
- Graph features.
- LLM narrative scoring.
- Time-series features.

### 6. Decision Engine
A trade can only happen if:

- Alpha score is high.
- Rug risk is low.
- Liquidity/spread is acceptable.
- Slippage is controlled.
- Position size is within risk limits.
- Token is not blacklisted.
- Creator/wallet cluster passes filters.

### 7. Execution
Three modes:

1. Alert-only.
2. Paper trading.
3. Live trading with strict caps.

Default should be paper trading until the model proves positive expectancy.

## Recommended Stack

### Backend
- Python.
- FastAPI.
- PostgreSQL.
- Redis.
- SQLAlchemy.
- APScheduler or Celery.
- WebSockets.

### ML
- pandas.
- scikit-learn.
- XGBoost or LightGBM.
- Optuna.
- MLflow.

### Solana
- solana-py or solders.
- Helius RPC.
- PumpPortal or PumpDev WebSocket.
- Optional direct Solana program subscriptions.

### Frontend
- Streamlit for fastest MVP.
- Later: Next.js + FastAPI.

### Alerts
- Telegram bot.
- Discord webhook.
- Email fallback.

## Design Rule

Every model score must be explainable.

Bad:
> Buy because model says 93.

Good:
> Buy candidate because creator wallet has 3 prior graduates, early buyer cluster has positive ROI, holder concentration below threshold, volume growth organic, bonding curve acceleration strong, and social narrative score rising.

---

## Related Notes

- [[00_START_HERE]] — Mission and build order
- [[Data_Flow]] — Event pipeline detail
- [[Database_Schema]] — Storage schema
- [[API_Options]] — Data provider options
- [[Current_Data_Source_Notes]] — Live source notes
- [[Model_Strategy]] — ML approach and targets
- [[Wallet_Graph_AI]] — Wallet intelligence module
- [[LLM_Narrative_Engine]] — Narrative classification
- [[Execution_Engine]] — Trade execution modes
- [[Risk_Rules]] — Hard limits and kill switches
- [[Roadmap]] — Phase plan
- [[Claude_Master_Prompt]] — Master build prompt
