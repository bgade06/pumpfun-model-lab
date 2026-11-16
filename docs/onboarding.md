# Senior engineer onboarding

## What this product is

Pump.fun Model Lab is a paper-only research platform. It collects live token-launch evidence,
lets a user define a fixed-horizon graduation experiment from a closed feature catalog, trains a
reproducible baseline asynchronously, and deploys an immutable artifact plus strategy against only
future observations. The dashboard explains both historical evaluation and forward paper outcomes.

It is not an autonomous alpha bot anymore. It does not execute transactions, hold keys, accept
arbitrary Python/SQL, or claim a strategy is profitable. The retired hand-authored alpha,
screening, wallet-scoring, global-model, notification, and global paper-loop modules were removed
after the versioned training and paper workflows reached parity.

The most important mental model is:

```text
PumpPortal / Solana RPC / Jupiter
              |
        ingestion process
              |
       append-only events + coverage
              |
      fixed causal dataset snapshot
              |
       training worker -> immutable artifact
              |
 artifact + strategy -> forward paper run
              |
    decisions + accounting ledger -> analytics
              |
        FastAPI -> Streamlit
```

PostgreSQL, not a browser session or Python process, owns every durable fact and lifecycle state.

## Technology stack

| Layer | Technology | Why it is here |
|---|---|---|
| API | Python 3.12, FastAPI, Pydantic v2 | Strict versioned contracts, OpenAPI, async HTTP boundary |
| Persistence | PostgreSQL 16, SQLAlchemy 2 async, asyncpg, Alembic | Transactions, JSONB evidence, constraints, row locks, migrations |
| Workers | asyncio processes backed by PostgreSQL leases | Durable MVP queue without a broker or another control plane |
| Live stream | Redis pub/sub, FastAPI WebSocket | Ephemeral fan-out of committed events to connected clients |
| Ingestion | `websockets`, Solana JSON-RPC, `urllib` for bounded HTTP polls | Small dependency surface and explicit provider adapters |
| Model | deterministic pure-Python logistic regression | Auditable, portable baseline rather than a claimed trading edge |
| UI | Streamlit | Fast MVP workflow UI; HTTP-only and replaceable later |
| Packaging | Docker Compose, locked requirements, non-root images | Repeatable local/single-host deployment |
| Quality | pytest, pytest-asyncio, Ruff, GitHub Actions | Unit, contract, PostgreSQL integration, migration, and E2E checks |

Celery, Kafka, Kubernetes, a JavaScript frontend, and an ORM service framework are deliberately
absent. PostgreSQL already supplies the durability, locking, and scale needed for the MVP. Redis is
used for exactly one thing: pub/sub fan-out of the live event stream. It holds no durable state,
runs without persistence, and every other feature works when it is down or unconfigured. Add
infrastructure only after a measured bottleneck and an architecture decision record.

## Runtime processes

One backend image runs four independent roles:

1. `pumpfun-api` serves contracts and commands. It never ingests or fits models.
2. `pumpfun-ingestion` owns provider connections, feature snapshots, labels, and price polling. A
   PostgreSQL advisory lock allows one active leader across replicas.
3. `pumpfun-worker` runs independent training and paper loops. PostgreSQL row leases allow multiple
   replicas to claim work with `FOR UPDATE SKIP LOCKED`.
4. `alembic upgrade head` is a one-shot deployment role. The API never mutates schema at startup.

Streamlit is a fifth container and talks only to FastAPI. PostgreSQL is the sixth service and
Redis, the optional live-stream broker, is the seventh.

## Live event stream

`WS /api/v1/stream/events` pushes normalized events to clients as they are stored:

```text
ingestor -> PostgreSQL commit -> bounded buffer -> Redis PUBLISH
                                                      |
                                API process: one SUBSCRIBE -> per-client bounded queue -> WebSocket
```

- Ingestors call the synchronous `LiveEventPublisher.offer` only after the PostgreSQL commit, so
  the stream never shows an event the durable log does not have.
- Publication is decoupled by a bounded in-memory buffer drained by a background task. If Redis is
  slow or down, the oldest pending messages are dropped and counted; ingestion is never blocked.
- Each API replica holds one Redis subscription and fans out to per-client bounded queues. A slow
  client loses only its own oldest messages.
- Delivery is best effort with no replay. Messages carry the event fingerprint so a client can
  deduplicate, and anything needing completeness reads the PostgreSQL-backed HTTP API.
- `event_type` (repeatable) and `mint` query parameters filter server-side. Authentication uses
  the same API key as HTTP, sent as `X-API-Key` or the `api_key` query parameter.

Code: `streaming/` and `api/stream_routes.py`. Publisher and hub counters are included in the
`ingestion` and `api` heartbeats and in `GET /api/v1/stream/status`.

Each long-running backend role writes a durable heartbeat. The API also emits bounded Prometheus
metrics and JSON logs with request IDs. See [operations.md](operations.md).

## Repository map

```text
backend/
  alembic/versions/       append-only schema history
  src/pumpfun_intelligence/
    main.py               stateless FastAPI composition root
    config.py             environment contract and safety validation
    events.py             provider-neutral normalized event contract
    feature_catalog.py    user-selectable feature definitions and caveats
    feature_engine.py     point-in-time feature materialization
    labeling.py           lifetime outcome enrichment
    token_state.py        pure observed-trade aggregation
    api/                  versioned HTTP routes, dependencies, response schemas
    auth/                 API keys, principals, roles, workspace bootstrap
    db/                   SQLAlchemy models, sessions, event repository
    ingestion/            process entrypoint, providers, coverage, health
    experiments/          spec validation, run lifecycle, causal datasets
    training/             deterministic trainer, artifact and evaluation contracts
    paper/                strategy contracts, execution, ledger, deployments
    analytics/            historical and forward dashboard projections
    workers/              fenced training and paper runtimes
    operations/           leadership, heartbeats, logging metrics
  tests/                  unit/contract tests plus PostgreSQL integration tests
frontend/
  app.py                  Streamlit composition root
  navigation.py           page graph
  api_client.py           explicit HTTP success/failure transport
  components/             reusable presentation helpers
  pages/                  one module per user workflow
  tests/                  client, navigation, helper, and smoke tests
docs/                     current product, provider, API, and operations guidance
ops/                      backup and restore-drill scripts
vault/                    historical planning source; not imported by runtime code
compose.yaml              hardened single-host process topology
```

`db/models.py` remains one schema registry so Alembic autogeneration sees every mapped table in a
single import. Domain behavior is already split across `experiments`, `training`, `paper`, `auth`,
and `analytics`; splitting the registry is a readability refactor, not a product boundary change.
Some legacy tables remain mapped to preserve existing installations and migration drift checks.
They have no API, scheduler, or UI path and should only be removed through a reviewed data-retention
migration.

## Ingestion and time semantics

Read [providers.md](providers.md) before changing an adapter. Three timestamps have different
meanings:

- `event_timestamp`: provider/chain time, when available.
- `received_at`: when this collector first knew the event; this controls availability.
- an experiment's observation/label cutoffs: logical times derived from the launch's observed time.

Raw `token_events` are append-only. `EventRepository` computes stable identities so provider
replays and matching cross-provider transaction events do not create duplicate evidence. PumpPortal
connect/disconnect intervals are persisted because a missing migration is a valid negative only if
the collector covered the whole label horizon or later observed a migration.

The ingestion process performs these loops:

- PumpPortal launches and migrations;
- bounded per-mint Solana RPC trade subscriptions;
- due feature snapshots and lifetime outcome enrichment;
- Jupiter marks for migrated tokens held in open paper positions;
- a durable heartbeat containing provider counters.

The adapters may reconnect, but reconnecting cannot repair an unrecorded interval. Dataset building
fails closed by excluding candidates with insufficient lifecycle coverage.

## Feature contract

`feature_catalog.py` is the single source of truth shared by ingestion, validation, training,
strategy authoring, and the UI. A feature is not selectable until the catalog declares its type,
source, unit, earliest availability, nullability, and caveat.

The current `feature_catalog_v2` exposes 15 numeric and four boolean features across:

- prior locally observed creator launches and graduations;
- launch metadata and initial market-cap estimate;
- observed trade counts, SOL flow, wallet diversity, estimated holders, and concentration;
- latest observed market-cap growth and bonding-curve progress;
- explicit data completeness and creator-sale presence.

Supported observation horizons are 5, 15, 30, 60, and 300 seconds. A snapshot includes only events
whose effective time and receipt time are both at or before its cutoff. Nullable values remain
null in the evidence row; the current trainer's explicit preprocessing contract zero-imputes them.
`data_completeness` measures signal presence, not proof that the external feed was complete.

Version identities are intentionally separate:

- catalog version: definitions offered to a user;
- feature schema version: ordered semantic input contract;
- feature row version: materializer implementation/provenance;
- model payload and artifact versions: trained result formats.

Never silently reuse one version for another kind of change.

## Experiment and causal dataset lifecycle

An `experiment_spec_v1` contains:

- an inclusive/exclusive UTC training interval;
- one observation horizon and a graduation label horizon;
- selected feature keys and a minimum-completeness gate;
- logistic hyperparameters and class-weighting choice;
- chronological validation/test fractions and a decision threshold.

Capability and validation endpoints normalize the exact contract before creation. A training run
stores the normalized spec, content hash, data cutoff, maximum committed event ID, receipt-time
watermark, and a copy of the provider-coverage manifest. A caller-owned request UUID makes creation
idempotent within a workspace.

Dataset construction creates one candidate per observed launch:

1. Feature cutoff = launch `received_at` + observation horizon.
2. Label cutoff = launch `received_at` + target horizon.
3. Feature events must be effective and received by the feature cutoff.
4. A migration is positive only when effective and received by the frozen label boundary.
5. No migration becomes negative only with continuous lifecycle coverage or later conclusive
   evidence; otherwise the row is excluded.
6. Minimum completeness and label maturity exclusions are persisted with reason codes.
7. Included rows are ordered by observed launch time, then divided chronologically into train,
   validation, and test partitions.

Included and excluded rows are immutable and individually hashed. The dataset manifest, partition
summary, class balance, baseline, and fingerprint are stored. Rebuilding from the same frozen input
must produce the same identity.

## How the model works

The MVP supports one closed trainer: full-batch binary logistic regression. This is a transparent
baseline for user-authored experiments, not a profitable model supplied by the project.

For feature vector `x`, standardized with train-only mean `mu` and population scale `s`:

```text
z = b + sum(w_i * ((x_i - mu_i) / s_i))
score = 1 / (1 + exp(-z))
```

Training minimizes class-weighted binary cross-entropy plus L2 weight penalty using deterministic
full-batch gradient descent. Defaults are 400 epochs, learning rate 0.3, L2 0.001, balanced class
weights, zero imputation, no calibration, and threshold 0.5. Only the training partition determines
means, scales, class weights, and parameters. Validation and test rows are transformed and scored
unchanged.

The returned score is explicitly `uncalibrated_logistic_score`; the UI must not label it a true
graduation probability. Calibration choices may appear in the draft schema for forward-compatible
validation, but the current trainer accepts `none` only.

Artifacts persist:

- ordered feature schema and exact preprocessing contract;
- coefficients, intercept, scales, and hyperparameters as hexadecimal floats;
- source dataset/run fingerprints, code/runtime versions, and row counts;
- every partition prediction and its input/row/prediction hashes;
- partition metrics, confusion matrices, ROC/precision-recall/calibration/lift evidence;
- an artifact fingerprint over the portable payload.

Before commit, the worker reconstructs the frozen input and repeats fitting/evaluation. The two
results must match exactly. Artifact children and run success commit atomically under a fenced run
lease.

Why logistic regression: it is small enough to audit, deterministic without a native ML stack, and
gives a meaningful baseline and signed feature effects. A new model family requires a code-owned
trainer contract, portable artifact schema, deterministic tests, capability update, and explicit
comparison to the baseline. Arbitrary uploaded model code remains out of scope.

## Strategies and forward paper execution

A strategy family owns sequential immutable `paper_strategy_v1` versions. Each version pins one
completed model artifact and independently defines:

- score threshold;
- AND-only typed feature predicates that reject missing values;
- fixed SOL notional sizing;
- hard loss, ordered partial take profits, trailing remainder, and max hold;
- max positions, gross exposure, daily loss, and cash reserve;
- latency, adverse slippage, trading fee, and priority-fee assumptions.

A paper run begins as a draft. Activation atomically captures the latest event ID and activation
time; only launches with both a later event ID and later receipt time are candidates. Pausing stops
new entries, resuming continues the same immutable deployment, and stopping drains/finalizes it.

For each due candidate the worker persists the exact feature vector, artifact inputs, score,
threshold, feature/event cutoffs, data health, every gate, decision, and rejection reasons. Entries
and exits go through the run-scoped accounting ledger:

```text
paper account -> order -> fill -> fill costs -> cash entry
                         \-> position projection -> exposure/equity snapshots
```

All monetary state uses `Decimal` and PostgreSQL `NUMERIC(38,18)`. Append-only orders, fills, costs,
cash entries, and snapshots are the source of truth; positions are checked projections. Cash plus
marked exposure must reconcile with deposits plus realized/unrealized PnL. Composite foreign keys
prevent evidence crossing run or strategy boundaries.

Reference prices are provider observations, not executable quotes. The simulation's cost and
latency rules are evidence assumptions, not a guarantee of real fill quality.

## Analytics semantics

Historical evaluation and forward paper evidence stay separate:

- artifact diagnostics show dataset health, missingness, exclusions, feature effects, ROC,
  precision-recall, calibration, lift, and confusion evidence by chronological partition;
- paper outcomes show candidate/decision state, equity, drawdown, exposure, fees, realized PnL,
  expectancy, score buckets, and censoring;
- decision drilldown reconstructs one entry or rejection from persisted inputs and gates;
- comparison accepts two to five paper runs while retaining each artifact, strategy, activation
  cutoff, and evidence status.

Empty buckets return null plus an `undefined_reason`. Open positions and active runs are censored,
not coerced to zero or presented as final outcomes.

## Identity, authorization, and concurrency

API keys authenticate users; workspace memberships authorize resources. Only key hashes are stored.
Repositories receive the principal's workspace ID and apply it to reads, creates, idempotency keys,
and composite identities. Cross-workspace lookups return no resource rather than leaking existence.

Training and paper workers claim rows with expiring leases. Worker ID plus monotonic lease/attempt
generation is a fencing token checked again before writes. Paper claims order by never/least-recently
processed so one continuously active run cannot starve others. Ingestion uses a session-level
advisory lock because there must be only one provider leader, while APIs can scale freely.

Append-only lifecycle records and actor audit events explain accepted and rejected commands.

## How to make a safe change

1. Start with the owning contract: feature catalog, experiment spec, artifact schema, strategy
   contract, API response, or database invariant.
2. Write the pure unit/contract test first when possible.
3. Add an Alembic revision for schema changes; never edit an applied revision.
4. Enforce important invariants in both service code and PostgreSQL constraints.
5. Test upgrade, `alembic check`, one-revision rollback, and re-upgrade on disposable PostgreSQL.
6. Run the relevant integration path and the full suites.
7. Update capability contracts and UI from the backend; do not hardcode a second source of truth.
8. Update these docs when a product boundary, provider contract, or operational procedure changes.

Read [CONTRIBUTING.md](../CONTRIBUTING.md), [api.md](api.md), and
[MVP_Roadmap.md](MVP_Roadmap.md) for commands and acceptance history.

## Known boundaries to revisit after the MVP walkthrough

- Validate and persist Pump.fun quote-mint identity before supporting non-SOL launches.
- Replace API keys with an interactive identity provider if this becomes a public SaaS product.
- Split the combined worker role only if independent training/paper scaling is measured.
- Decide artifact object storage before artifacts become too large for PostgreSQL JSONB.
- Establish raw-event archival and deterministic restore before enabling retention.
- Add a stronger model only through the trainer/artifact registry and baseline evaluation.
- Replace Streamlit when UI interaction, visual design, or multi-user session requirements exceed
  what a thin MVP client can support.
