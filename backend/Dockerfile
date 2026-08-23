# Shared image for stateless API, ingestion, worker, and migration roles.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app --home /home/app app

COPY requirements.lock pyproject.toml ./
RUN pip install --no-cache-dir --requirement requirements.lock
COPY src ./src
RUN pip install --no-cache-dir --no-deps .

COPY alembic ./alembic
COPY alembic.ini ./
RUN chown -R app:app /app /home/app

USER app

EXPOSE 8000

CMD ["pumpfun-api"]
