# Pump.fun Model Lab

Paper-only platform for user-defined, fixed-horizon graduation experiments and forward paper
strategies over live Pump.fun/Solana evidence. It provides reproducible research infrastructure;
it does not provide a house trading model, execute real-money trades, or accept arbitrary code.

```text
providers -> ingestion -> PostgreSQL <- training + paper workers
                 |            ^
                 v            |
        Redis pub/sub -> FastAPI v1 <- Streamlit
                              |
                    WebSocket live stream
```

The MVP supports the complete path from normalized provider events through causal datasets,
asynchronous deterministic training, immutable artifacts and strategies, forward-only paper
decisions, reconciled accounting, and outcome dashboards. PostgreSQL owns all durable state;
Redis only fans out the best-effort live event stream, and Streamlit is an HTTP-only presentation
layer.

## Start here

- [Senior engineer onboarding](docs/onboarding.md)
- [MVP roadmap and acceptance criteria](docs/MVP_Roadmap.md)
- [Accepted architecture](docs/Target_Architecture.md)
- [External provider APIs and limitations](docs/providers.md)
- [Application API](docs/api.md)
- [Operations and deployment](docs/operations.md)
- [Contributing](CONTRIBUTING.md)

## Repository

```text
backend/       FastAPI, ingestion, datasets, training, paper ledger/workers, Alembic, tests
frontend/      Streamlit pages, shared HTTP client, presentation components, tests
docs/          current product, API, provider, architecture, and operations guidance
ops/           PostgreSQL backup and restore-drill scripts
vault/         historical planning source; not imported by the product runtime
compose.yaml   hardened single-host process topology
```

## Quick start

```bash
cp .env.example .env
cp backend/.env.example backend/.env
# Set POSTGRES_PASSWORD in .env.
docker compose up -d --build
```

Open <http://127.0.0.1:8501>. FastAPI documentation is at
<http://127.0.0.1:8000/docs>. Ingestion is disabled by default; review
[provider fees and limitations](docs/providers.md) before enabling it.

## Safety

Execution is structurally paper-only: `TRADING_MODE` accepts only `paper`, and this repository has
no transaction-signing or wallet-custody path. Never place a private key, seed phrase, provider key,
or committed `.env` file in the repository.
