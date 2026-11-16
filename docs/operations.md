# Operations

## Local container deployment

Requirements: Docker with Compose v2.

```bash
cp .env.example .env
cp backend/.env.example backend/.env
```

Set a strong URL-safe `POSTGRES_PASSWORD` in `.env`. For a production-like deployment, set these in
`backend/.env`:

```dotenv
APP_ENV=production
AUTH_REQUIRED=true
INGESTION_ENABLED=true
RPC_TRADE_INGESTION_ENABLED=true
MODEL_CODE_VERSION=<git-commit-sha>
```

Use a reliable `SOLANA_RPC_WS_URL` or `HELIUS_API_KEY`. Review [providers.md](providers.md) before
enabling PumpPortal's metered trade stream. Set `JUPITER_API_KEY` for sustained price polling.

Start the stack:

```bash
docker compose up -d --build
docker compose ps
```

`POSTGRES_PASSWORD` initializes only a new PostgreSQL volume. If an existing volume reports an
invalid password, restore the password originally used for that volume or rotate the database role
deliberately; do not delete the volume unless its data is disposable.

`migrate` must complete before the API, worker, and ingestion roles start. The API and Streamlit
ports bind only to `127.0.0.1` by default.

## First production identity

Run the one-time bootstrap inside the backend container:

```bash
docker compose exec backend pumpfun-auth-bootstrap \
  --email owner@example.com \
  --display-name "Owner" \
  --workspace-slug default \
  --workspace-name "Default workspace"
```

The command prints the workspace UUID and API key once. Put them in root `.env` as
`PUMPFUN_WORKSPACE_ID` and `PUMPFUN_API_KEY`, then recreate the frontend. Store the key in a secret
manager; the database retains only its digest.

## Native developer loop

Start PostgreSQL, then from `backend/`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
pip install --no-deps -e .
alembic upgrade head
pumpfun-api
```

Run `pumpfun-worker` and `pumpfun-ingestion` in separate terminals. From `frontend/`, install its
lock file and run `streamlit run app.py`.

## Health and observability

| Endpoint | Meaning |
|---|---|
| `GET /health/live` | API process responds; no dependency check |
| `GET /health/ready` | API can reach PostgreSQL |
| `GET /metrics` | bounded Prometheus-format HTTP counters and durations |
| `GET /api/v1/operations/status` | authenticated role heartbeats and idempotency anomalies |
| `GET /api/v1/market/summary` | durable ingestion/provider heartbeat plus market counts |
| `GET /api/v1/stream/status` | live-stream hub connection, client count, and drop counters |

Application logs are one-line JSON with timestamp, severity, logger, message, request ID, and any
bounded contextual fields. Send stdout/stderr to the deployment's log collector. Alert on:

- missing/stale `api`, `worker`, or `ingestion` heartbeat;
- repeated lease expiration or max-attempt training failure;
- provider disconnect/rejection growth;
- cross-provider fingerprint anomalies;
- readiness failures, HTTP 5xx rate, disk growth, and backup/restore failure.

The repository exposes metrics but does not deploy Prometheus, log storage, or a paging vendor.
Those are environment-owned choices.

## Scaling and failure recovery

- API replicas are stateless.
- Worker replicas coordinate through row locks, leases, and fencing tokens.
- Ingestion replicas coordinate through one PostgreSQL advisory-lock leader.
- Streamlit sessions own only drafts and selected IDs.
- A crashed worker's lease expires and another replica can reclaim its job.
- A crashed ingestion leader releases its database-session advisory lock.

Do not run ingestion without the advisory leadership path. Do not bypass lease checks when adding
worker writes.

## Migration release procedure

Before deployment:

```bash
cd backend
alembic upgrade head
alembic check
alembic downgrade -1
alembic upgrade head
```

Run this against a disposable copy, not the live production database. In deployment, take a verified
backup, run the one-shot `migrate` role, then roll application roles. Never let every API replica run
migrations at startup and never edit an applied migration file.

Rollback means rolling application images back only when their schema is backward-compatible.
Otherwise follow the reviewed migration's downgrade procedure after taking another backup. Raw-event
or audit deletion requires separate approval and restore evidence.

## Backup and restore drill

Create a PostgreSQL custom-format backup and validate its catalog:

```bash
./ops/backup_postgres.sh backups/pumpfun-$(date +%F).dump
```

Restore it into a disposable `pumpfun_restore_drill` database, query the Alembic revision and raw
event table, then remove the drill database:

```bash
./ops/restore_drill.sh backups/pumpfun-2026-08-22.dump
```

Schedule backups outside application containers and copy them off-host. A backup is not accepted
until a restore drill succeeds using the production PostgreSQL major version.

## Security boundary

- The application has no wallet-custody or transaction-signing code.
- Never supply a private key or seed phrase to any environment variable in this project.
- Containers run as non-root, drop Linux capabilities, use read-only filesystems, and receive only
  a temporary writable `/tmp`.
- PostgreSQL is not published to the host in the production Compose file.
- API and Streamlit bind to localhost; use a reverse proxy with TLS or an SSH tunnel.
- Rotate API/provider keys and database credentials after exposure; revoke application keys through
  the API.
