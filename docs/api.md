# Application API

FastAPI publishes the authoritative interactive contract when the backend is running:

- Swagger UI: <http://127.0.0.1:8000/docs>
- ReDoc: <http://127.0.0.1:8000/redoc>
- OpenAPI JSON: <http://127.0.0.1:8000/openapi.json>

All product resources use `/api/v1`. `/health/live`, `/health/ready`, and `/metrics` are operational
endpoints outside the versioned product contract.

## Authentication and tenancy

Production requires both headers:

```http
X-API-Key: pfmvp_...
X-Workspace-ID: 00000000-0000-0000-0000-000000000000
```

API keys are shown once and only SHA-256 digests are stored. Roles are `owner`, `admin`, `member`,
and `viewer`; viewers cannot mutate resources. Training runs, artifacts, strategies, paper runs,
analytics, and audit events are workspace-scoped. Market evidence is shared read-only data but
still requires an authenticated principal in production.

Development may run with `AUTH_REQUIRED=false`; that mode resolves only to the seeded development
workspace and is rejected when `APP_ENV=production`.

## Resource groups

| Group | Main endpoints |
|---|---|
| Identity | `/api/v1/me`, `/workspaces`, `/api-keys`, `/audit-events` |
| Market | `/api/v1/market/summary`, `/market/tokens`, `/market/tokens/{mint}` |
| Experiments | `/api/v1/experiment-capabilities`, `/experiment-specs/validate` |
| Training | `/api/v1/training-runs`, `/{run_id}`, `/{run_id}/cancel`, `/{run_id}/dataset` |
| Artifacts | `/api/v1/model-artifacts`, evaluations, predictions, diagnostics |
| Strategies | `/api/v1/strategy-capabilities`, validation, strategies, immutable versions |
| Paper runs | `/api/v1/paper-runs`, lifecycle commands, candidates, decisions, outcomes |
| Comparisons | `/api/v1/paper-run-comparisons` |
| Live stream | `WS /api/v1/stream/events`, `/api/v1/stream/status` |
| Operations | `/api/v1/operations/status` |

## Contract rules

- Capability endpoints own selectable choices, defaults, limits, and feature caveats. The UI must
  not duplicate those values.
- Create requests carry a caller-owned `client_request_id`. Replaying the same ID and normalized
  payload returns the original resource; changing the payload returns `409`.
- Specifications and strategy versions are strict (`extra="forbid"`) and immutable after creation.
- Accepted training work returns `202`; clients read durable lifecycle state rather than holding an
  HTTP request open.
- Expected domain errors use a structured `detail.code`; validation errors use FastAPI's `422`
  format or a resource-specific issue list.
- List endpoints use bounded `limit` and `offset` parameters.
- Historical model evidence and forward paper evidence have different response contracts and are
  never blended into one performance claim.
