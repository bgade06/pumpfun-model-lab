# Contributing

Read [docs/onboarding.md](docs/onboarding.md) before changing a domain contract and
[docs/providers.md](docs/providers.md) before changing ingestion.

## Setup and checks

Backend:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.lock
pip install --no-deps -e .
ruff check src tests
ruff format --check src tests
pytest -q
```

Frontend:

```bash
cd frontend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.lock
ruff check .
ruff format --check .
pytest -q
```

PostgreSQL integration tests use `TEST_DATABASE_URL`. Apply all migrations before running them.

## Change rules

- Keep raw provider events, lifecycle events, model evidence, decisions, orders, fills, costs, cash
  entries, and equity snapshots append-only.
- Use `received_at` as the availability boundary; never introduce lookahead through provider time.
- Add selectable inputs through the feature/capability contract, not UI constants.
- Keep fitting and paper execution out of FastAPI request paths.
- Scope durable user resources by workspace in the repository query itself.
- Preserve Decimal accounting through persistence; do not insert float conversions into the ledger.
- Add an Alembic revision for schema changes. Never edit an applied revision.
- Keep modules focused and comments concise. Comment invariants, non-obvious provider limitations,
  and fencing/accounting decisions rather than narrating syntax.
- Do not add live execution, wallet keys, arbitrary user code, or a new external service without an
  explicit product/security decision.

## Migration checks

Against disposable PostgreSQL:

```bash
alembic upgrade head
alembic check
alembic downgrade -1
alembic upgrade head
```

For changes spanning ingestion, training, or paper execution, extend the relevant integration test
and keep `tests/integration/test_mvp_e2e_postgres.py` passing.
