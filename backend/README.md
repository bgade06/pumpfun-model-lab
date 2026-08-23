# Backend

Python/FastAPI application package plus independent ingestion and worker entrypoints. PostgreSQL is
the durable control plane and Alembic exclusively owns schema changes.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.lock
pip install --no-deps -e .
alembic upgrade head
pumpfun-api
```

Run `pumpfun-worker` and `pumpfun-ingestion` in separate terminals when needed. Ingestion is off by
default. The available console commands are declared in `pyproject.toml`.

Checks:

```bash
ruff check src tests
ruff format --check src tests
pytest -q
alembic check
```

See [the onboarding guide](../docs/onboarding.md), [API guide](../docs/api.md), and
[operations runbook](../docs/operations.md).
