# Pump.fun Intelligence

Paper-trading-first Pump.fun/Solana intelligence system. The Obsidian vault next to this
project is the product and research specification; application code lives here separately.

## Milestone 1

- One multiplexed PumpPortal WebSocket connection
- New-token, trade, and migration event normalization
- Optional dynamic trade subscriptions on the same socket
- Immutable raw payload storage in PostgreSQL
- Reconnect with bounded exponential backoff
- Feed health and readiness API endpoints
- Unit tests for payload normalization

Live execution is intentionally not implemented. `TRADING_MODE` must remain `paper`.

## Setup

Requires Python 3.9+ and Docker.

```bash
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
docker compose up -d
alembic upgrade head
uvicorn pumpfun_intelligence.main:app --reload
```

The database schema is managed by Alembic, not created at startup. Run
`alembic upgrade head` after `docker compose up -d`, and again after pulling
changes that add migrations. Create a new migration with
`alembic revision --autogenerate -m "describe change"`.

Ingestion defaults to off so local development does not contact an external feed
unexpectedly. Set `INGESTION_ENABLED=true` in `.env` to start it. Trade streaming is separately
disabled because PumpPortal meters trade events; add an API key and set
`TRADE_INGESTION_ENABLED=true` only after reviewing the provider's current fees.

## API

- `GET /health/live` — process liveness
- `GET /health/ready` — database and feed readiness
- `GET /feed/status` — connection state and event counters

## Checks

```bash
pytest
ruff check .
```

## Data safety

Raw source payloads are retained. Secrets belong only in `.env`; wallet private keys and seed
phrases must never be placed in this project. Milestone 1 performs no transactions.
