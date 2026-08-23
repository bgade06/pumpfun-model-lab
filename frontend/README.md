# Streamlit frontend

HTTP-only presentation layer for experiment authoring, training/artifact evidence, immutable
strategies, forward paper runs, outcome comparison, live market evidence, and operations health.
FastAPI owns validation and PostgreSQL owns durable state.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.lock
streamlit run app.py
```

Set `PUMPFUN_API_URL`, `PUMPFUN_API_KEY`, and `PUMPFUN_WORKSPACE_ID` for the target backend. Only
active runs and live/health pages poll; completed evidence does not.

Checks:

```bash
ruff check .
ruff format --check .
pytest -q
```

See [the onboarding guide](../docs/onboarding.md) and [API guide](../docs/api.md).
