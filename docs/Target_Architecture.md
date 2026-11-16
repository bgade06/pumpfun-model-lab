# Accepted product architecture

## Product boundary

The repository is a configurable model and forward-paper-trading lab over observed Pump.fun/Solana
data. The project supplies ingestion, causal dataset construction, a closed trainer framework,
paper execution, evidence, and UI. It does not supply a privileged house strategy or live execution.

```text
                         +------------------+
PumpPortal / RPC / Jup ->| ingestion leader |---+
                         +------------------+   |
                                                v
Streamlit -> FastAPI v1 --------------------> PostgreSQL
                                                ^
                         +------------------+   |
                         | leased workers   |---+
                         +------------------+
```

## Ownership rules

- PostgreSQL owns events, coverage, identity, lifecycle, datasets, artifacts, strategies, paper
  accounting, decisions, analytics evidence, leases, and service heartbeats.
- FastAPI owns validation, authorization, resource commands, and read contracts. It performs no
  provider ingestion, model fitting, or paper execution.
- The ingestion process owns external connections and time-based materialization. One advisory-lock
  leader is active across replicas.
- Workers own asynchronous training and paper execution. Expiring fenced leases support concurrent
  replicas without an external queue.
- Streamlit owns only unsaved form state, current selections, and navigation. It imports no backend
  implementation or database package.

## Bounded contexts

| Context | Responsibility |
|---|---|
| `ingestion` | Provider adapters, coverage intervals, health, provider-to-event boundary |
| `features` | Catalog, observed-trade aggregation, point-in-time materialization |
| `experiments` | Strict specs, validation, durable runs, frozen causal datasets |
| `training` | Closed trainers, portable artifacts, predictions, evaluation evidence |
| `paper` | Immutable strategies, deployments, gates, execution assumptions, ledger |
| `analytics` | Historical diagnostics and forward outcome projections |
| `auth` | Users, API keys, workspaces, membership roles, actor audit |
| `operations` | Leadership, leases, process identity, heartbeats, logs, metrics |

The current package keeps feature modules at the package root and all ORM mappings in one registry.
This reduces import and Alembic complexity; domain services remain isolated by context.

## Accepted correctness decisions

### Input and causal time

- Raw normalized events are append-only and content-fingerprinted.
- `received_at` is the availability boundary. A provider timestamp cannot move information backward
  in time.
- Features require both effective time and receipt time to be inside the observation cutoff.
- Training-run creation freezes normalized spec, data cutoff, committed event-ID prefix, receipt
  watermark, and a copy of provider coverage.
- Missing migration means a negative label only when coverage spans the full label horizon or later
  evidence conclusively rules it in. Gaps produce persisted exclusions.
- Included and excluded candidate rows are immutable, hashed evidence.
- Raw-event retention stays disabled until archive and deterministic restore exist.

### Training and artifacts

- API requests enqueue work; a standalone worker fits models.
- The trainer registry is closed and code-owned. MVP supports deterministic logistic regression.
- Zero imputation, means, scales, and class weights are fitted on the train partition only.
- Chronological validation/test partitions are scored without refitting.
- The worker repeats fitting/evaluation before persistence; exact payload, prediction, metric, and
  fingerprint equality is required.
- Artifacts store ordered feature identity and hexadecimal floats so later catalog order or JSON
  number formatting cannot change scoring.
- Artifact evidence and training success commit atomically under a fencing token.

### Strategy and paper execution

- Strategy versions are immutable and pin exactly one artifact.
- Score threshold, feature predicates, sizing, exit, portfolio risk, and execution assumptions are
  separate contract sections.
- Activation freezes an event cutoff; only later-received and later-ID launches are candidates.
- Missing features, stale data, absent quotes, and failed risk limits reject an entry with evidence.
- Every candidate stores inputs, cutoffs, score, gates, decision, and reasons.
- Accounts, orders, fills, fill costs, cash entries, positions, exposure, and equity are run-scoped.
- Append-only financial evidence uses `NUMERIC(38,18)`/`Decimal`; mutable positions are replayable
  projections checked against fills.
- Hard stop, ordered partial take profit, trailing remainder, and max hold have deterministic
  precedence. Costs apply to every simulated fill.
- Provider prices are reference observations, not executable quotes or profitability claims.

### Identity and operations

- API-key digests, not plaintext keys, are persisted.
- Production cannot start with authentication disabled.
- User resources and idempotency keys are scoped to a workspace; cross-workspace reads do not reveal
  resource existence.
- Worker ID plus generation/attempt is a fencing token. `SKIP LOCKED` prevents duplicate claims.
- Paper claims are ordered by least-recently processed time to prevent run starvation.
- Ingestion uses PostgreSQL advisory leadership and workers use PostgreSQL leases; no broker-backed
  queue is justified for MVP.
- Redis carries only the ephemeral live event stream (pub/sub, no persistence). It is published to
  after the PostgreSQL commit through a bounded buffer, so its failure cannot lose or delay evidence.
- API, worker, and ingestion roles write durable heartbeats. Logs are structured and HTTP metric
  labels are bounded.
- Migrations are a one-shot deployment role. Images run non-root with read-only filesystems.

### Analytics and presentation

- Historical evaluation and forward paper evidence are different contracts and visual sections.
- Undefined or censored metrics are null with an explanation, never silently zero.
- Every result links to dataset cutoff, run, artifact, strategy, and activation identity.
- Capability endpoints own UI choices and numeric bounds.
- Only active/live page fragments poll; completed evidence is stable.

## Final runtime repository

```text
Crypto-Bot/
├── README.md
├── CONTRIBUTING.md
├── compose.yaml
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── requirements.lock
│   ├── alembic.ini
│   ├── alembic/versions/
│   ├── src/pumpfun_intelligence/
│   │   ├── main.py, config.py, logging.py
│   │   ├── events.py, feature_catalog.py, feature_engine.py
│   │   ├── labeling.py, token_state.py, maintenance.py
│   │   ├── api/
│   │   ├── auth/
│   │   ├── db/
│   │   ├── ingestion/
│   │   ├── experiments/
│   │   ├── training/
│   │   ├── paper/
│   │   ├── analytics/
│   │   ├── workers/
│   │   └── operations/
│   └── tests/
├── frontend/
│   ├── Dockerfile
│   ├── requirements.lock
│   ├── app.py, api_client.py, navigation.py, styles.py
│   ├── components/
│   ├── pages/
│   └── tests/
├── docs/
│   ├── onboarding.md
│   ├── providers.md
│   ├── api.md
│   ├── operations.md
│   ├── MVP_Roadmap.md
│   └── Target_Architecture.md
├── ops/
│   ├── backup_postgres.sh
│   └── restore_drill.sh
└── vault/                    historical, non-runtime source material
```

The retired autonomous bot modules, routes, pages, one-off scripts, duplicate Compose file, and empty
placeholder directories are removed. Applied Alembic revisions are always retained. Legacy database
tables with possible existing evidence remain mapped but have no runtime path; removing them requires
a separately reviewed migration and retention decision.

## Explicitly outside the MVP

- real-money execution, wallets, signing, custody, or provider transaction APIs;
- arbitrary user code, SQL, dynamic plugins, or unregistered model families;
- user-configured data providers;
- claims of edge, profitability, or production fill realism;
- non-SOL-quoted Pump.fun experiment support;
- raw-event deletion without tested archive and restore;
- Kubernetes, Celery, Kafka, a separate feature store, or durable state in Redis without measured
  need.

## Comment policy

Modules get a one-line purpose docstring. Inline comments are reserved for durable invariants,
provider limitations, fencing/accounting reasoning, or deliberately temporary compatibility. Design
narrative belongs in this document and [onboarding.md](onboarding.md).
