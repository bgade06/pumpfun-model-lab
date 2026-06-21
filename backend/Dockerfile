# Backend collector + API. Multi-arch base works on Oracle's free ARM VMs.
FROM python:3.11-slim

WORKDIR /app

# Install dependencies first for better layer caching.
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

COPY alembic ./alembic
COPY alembic.ini ./

EXPOSE 8000

# Apply migrations, then run the API + all ingestion/scheduler tasks.
CMD ["sh", "-c", "alembic upgrade head && uvicorn pumpfun_intelligence.main:app --host 0.0.0.0 --port 8000"]
