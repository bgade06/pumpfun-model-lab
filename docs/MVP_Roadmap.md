# Configurable Model Lab MVP Roadmap

## Product objective

Given live Pump.fun and Solana events, let a user define a causally valid dataset and model,
train it over an immutable historical interval, promote the resulting artifact into a
forward-only paper strategy, and inspect exactly how and why it performed.

The platform produces reproducible evidence. It does not promise profitable signals, execute
real-money trades, or accept arbitrary user code in the MVP.

## Architectural boundary

```text
Streamlit UI
  -> versioned FastAPI contracts
  -> PostgreSQL control-plane records
  -> background training/paper workers
  -> immutable model, decision, and result records
```

Streamlit is a thin client. Browser session state may hold an unsaved form or selected run ID,
but never owns a training job, model artifact, strategy, paper position, or result.

## Delivery steps

### Step 1 — Trustworthy inputs and versioned contracts

**Status: accepted (2026-08-21).** Strict contracts, feature provenance, and mature rich-label
finalization were re-audited before durable specifications were enabled.

Deliverables:

- Repair migration-created provisional outcomes so graduated tokens receive rich labels.
- Publish a code-owned feature catalog with definitions, sources, units, availability, and caveats.
- Give the selectable feature vector its own schema version, distinct from catalog and row versions.
- Define `experiment_spec_v1` with dataset, feature, model, and evaluation sections.
- Expose `/api/v1/experiment-capabilities` and `/api/v1/experiment-specs/validate`.
- Reject unknown, duplicate, unavailable, or unsupported choices before a run is created.
- Keep the current model feature vector derived from the same catalog to prevent drift.

Acceptance criteria:

- Existing legacy provisional outcomes are safely eligible for one-time enrichment.
- A valid draft round-trips through the API with explicit defaults.
- Invalid horizons/features return machine-readable issues.
- Catalog, modeling, and feature-snapshot windows share one source of truth.
- Catalog version, feature-row version, and trained-model version remain distinct identities.

### Step 2 — Durable training-run control plane

**Status: accepted (2026-08-21).** Ordered worker stages, monotonic progress, failure details,
and lifecycle invariants passed disposable PostgreSQL upgrade/downgrade and concurrency tests.
Apply the migration before using the API locally.

Deliverables:

- Add immutable `training_runs` records with normalized spec JSON, schema versions, dataset cutoff,
  lifecycle state, timestamps, progress, and failure details.
- Add `POST /api/v1/training-runs`, plus list/detail endpoints.
- Add cancellation and append-only lifecycle audit events.
- Make creation idempotent and return a durable run ID immediately.
- Define queued, running, succeeded, failed, and cancelled state transitions.

Acceptance criteria:

- A submitted run survives browser reload and process restart.
- A run's normalized specification cannot be mutated after submission.
- Invalid state transitions are rejected and audited.
- Running stages advance in order and persist monotonic progress or structured failure details.

### Step 3 — Fixed-horizon dataset and evaluation engine

**Status: accepted (2026-08-21).** Causal reconstruction, deterministic rebuilds, concurrent
idempotency, finalization guards, and migration rollback/re-upgrade passed unit and disposable
PostgreSQL verification.

Deliverables:

- Build one point-in-time row per token at the chosen observation horizon.
- Materialize graduation labels at the selected label horizon without target-dependent windows.
- Derive labels from launch/migration timestamps; `Outcome.graduated` is a mutable lifetime fact.
- Keep raw events append-only and reject destructive retention until archive/restore is tested.
- Deduplicate provider replays and matching cross-source transaction events.
- Enforce training cutoff, label maturity, completeness, and no-lookahead invariants.
- Freeze the committed event prefix, receipt watermark, and provider-coverage manifest per run.
- Produce chronological train/validation/test partitions and baseline comparisons.
- Record included/excluded token counts and exclusion reasons.
- Expose `GET /api/v1/training-runs/{run_id}/dataset` for immutable dataset summaries.

Acceptance criteria:

- No feature or label used by a row was knowable after that row's allowed cutoff.
- Rebuilding the same run against the same snapshot produces the same dataset identity.
- Fast-positive and negative tokens use the same observation horizon.

Implementation boundary: Step 3 materializes and exposes immutable datasets only. Durable worker
claiming, model fitting, artifacts, and evaluation metrics begin in Step 4.

### Step 4 — Asynchronous training and model artifacts

**Status: accepted (2026-08-21).** Deterministic train-only fitting, fenced PostgreSQL workers,
portable artifacts, append-only prediction evidence, read APIs, and atomic run completion passed
unit, migration, schema-drift, rollback/re-upgrade, and disposable PostgreSQL integration checks.

Deliverables:

- Move fitting/evaluation out of FastAPI request and scheduler paths into a worker.
- Train from the normalized spec and fixed dataset snapshot.
- Persist model parameters, preprocessing, feature order, training metadata, code version, and metrics.
- Store the artifact's ordered selected-feature keys; never score it using a later global catalog order.
- Add model-artifact and evaluation endpoints.
- Initially support the linear baseline through a closed, code-owned trainer contract.

Acceptance criteria:

- API requests never perform model fitting inline.
- Restarting services does not lose a completed artifact or run state.
- Deterministic retraining reproduces the stored artifact, predictions, and metrics exactly.

### Step 5 — Streamlit thin-client restructure and experiment workflow

**Status: accepted (2026-08-21).** Capability-driven submission, durable deep links, explicit
transport states, page-scoped polling, legacy-view parity, Streamlit smoke tests, the full backend
suite, disposable-PostgreSQL integration checks, compose validation, and the frontend image build
all passed.

Deliverables:

- Split `frontend/app.py` into navigation, API client, components, and page modules.
- Add explicit API success/empty/error handling and POST support.
- Add Data Catalog, Experiment Builder, Training Runs, and Model Registry pages.
- Use page-specific fragments instead of a global five-second rerun.
- Keep the existing scanner, wallet, paper, model, and health views operational during migration.

Acceptance criteria:

- A user can inspect capabilities, submit a valid spec, reload, and return to its durable run.
- Streamlit does not import training or database implementation modules.
- Completed-run pages do not continuously retrain or issue unnecessary five-second requests.

### Step 6 — Versioned strategies and a paper-execution ledger

**Status: accepted (2026-08-22).** Artifact-bound strategy authoring, exact Decimal execution,
run-scoped ledger ownership, immutable evidence, projection replay, migration rollback/re-apply,
the then-current backend suite, and seven disposable-PostgreSQL integration tests passed.

Deliverables:

- Add immutable strategy versions referencing a model artifact.
- Separate prediction thresholds from entry, sizing, exit, and portfolio-risk rules.
- Replace the one-row-per-mint paper model with accounts, orders, fills, positions, cash ledger,
  fees, exposure, and equity snapshots scoped to a paper run.
- Fix take-profit/trailing behavior and apply costs per simulated fill.

Acceptance criteria:

- Multiple strategies can independently process the same token.
- Existing open positions retain the strategy version that opened them.
- Cash, exposure, position state, and realized PnL reconcile from the ledger.

### Step 7 — Forward-only paper deployments and decision audit

**Status: accepted (2026-08-22).** Activation cutoffs, immutable candidate evidence,
risk/data-health gates, exact-once processing, and pause/resume/stop transitions passed unit and
PostgreSQL concurrency tests.

Deliverables:

- Promote a completed artifact plus strategy version into a paper run.
- Score only launches observed after deployment activation.
- Persist every candidate's feature vector, score, gates, decision, and rejection reasons.
- Add pause, resume, and stop commands with safe state transitions.

Acceptance criteria:

- No evaluation-period outcome enters the deployed artifact without creating a new version.
- Every entry and rejection can be reconstructed from persisted inputs.
- Paper runs enforce exposure, open-position, daily-loss, and data-health limits.

### Step 8 — Outcomes and comparison UI

**Status: accepted (2026-08-22).** Dataset, evaluation, paper-performance, decision-drilldown,
and comparison contracts are exposed through typed APIs and rendered by Streamlit with explicit
historical/forward, missing, incomplete, and censored states.

Deliverables:

- Dataset health, cohort, class-balance, missingness, and exclusion views.
- ROC, precision-recall, calibration, lift, confusion-matrix, and feature-effect views.
- Equity, drawdown, exposure, fee, expectancy, and score-bucket views.
- Token decision drilldown and side-by-side run comparison.

Acceptance criteria:

- Charts distinguish historical evaluation from forward paper evidence.
- All displayed metrics link to a run, artifact, strategy, and data cutoff.
- Empty, incomplete, and censored data are displayed explicitly rather than coerced to zero.

### Step 9 — Multi-user and operational hardening

**Status: accepted (2026-08-22).** Workspace-scoped API keys, actor audits, fenced worker leases,
fair paper scheduling, singleton ingestion leadership, durable heartbeats, metrics, locked
dependencies, CI, hardened containers, and migration/backup recovery procedures are in place.

Deliverables:

- Users/workspaces, authentication, backend authorization, and audit actors.
- Worker leases or a queue so API and worker roles can scale independently.
- Cross-provider idempotency audits, scheduler health, structured logs, metrics, tracing, and alerts.
- Dependency locking, CI, migration tests, backups, restore drills, and container hardening.

Acceptance criteria:

- One workspace cannot read or mutate another workspace's runs.
- Multiple API replicas do not duplicate ingestion, jobs, decisions, or fills.
- Backup restoration and migration rollback procedures are tested.

### Step 10 — MVP acceptance and packaging

**Status: accepted (2026-08-22).** The obsolete autonomous-bot surface was removed, the target
runtime was documented and packaged, and the provider-to-dashboard PostgreSQL test passed. A clean
base-to-head migration, downgrade/re-upgrade, schema-drift check, 177-test backend and 38-test
frontend suites, both production image builds, Compose validation, and backup restore drill passed.

The MVP is complete when a user can:

1. Inspect available features and their limitations.
2. Define and validate a fixed-horizon graduation experiment.
3. Submit it as a durable asynchronous training run.
4. Inspect chronological, reproducible evaluation results.
5. Promote a versioned artifact and strategy into forward-only paper trading.
6. Reload the application and recover all run, position, decision, and result state.
7. Compare paper outcomes and understand every entry or rejection.

An end-to-end test must cover provider fixture -> event -> feature -> label -> training run -> model
artifact -> forward decision -> simulated fill -> position -> result dashboard contract.

## Explicitly outside the MVP

- Real-money execution or wallet custody
- Arbitrary Python, SQL, or user-provided plugins
- Claims that a model or strategy is profitable
- Unversioned feature formulas or mutable historical runs
- User-configured data providers
