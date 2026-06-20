# Crypto Bot

AI-assisted Pump.fun and Solana token intelligence system focused on explainable signals,
risk controls, and paper trading before live execution.

## Repository layout

```text
Crypto-Bot/
├── vault/       Obsidian research, requirements, and planning
├── backend/     FastAPI ingestion and data service
├── frontend/    Dashboard (planned)
├── ml/          Feature and modeling pipelines (planned)
├── database/    Database assets and migrations (planned)
├── docker/      Deployment assets (planned)
├── scripts/     Operational scripts (planned)
├── docs/        Project-level architecture and roadmap
└── tests/       Cross-service tests (planned)
```

Application code must stay outside `vault/`. The vault is the project command center and
source of product requirements.

## Current milestone

Milestone 1 lives in [`backend/`](backend/):

- PumpPortal launch and migration ingestion
- Optional mint-specific trade subscriptions over one WebSocket
- Typed event normalization
- PostgreSQL raw-event and token storage
- Feed-health endpoints and reconnect handling
- Paper-only mode enforcement

See [`backend/README.md`](backend/README.md) for setup and verification commands.

## Safety

This project defaults to paper trading. Never commit wallet private keys, seed phrases, API
keys, or `.env` files. Trade streaming may carry provider fees and is disabled by default.
