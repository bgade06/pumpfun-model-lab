from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.dialects import postgresql

from pumpfun_intelligence.api.dependencies import get_training_run_service
from pumpfun_intelligence.api.training_run_routes import router
from pumpfun_intelligence.auth.constants import DEFAULT_USER_ID, DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.auth.dependencies import get_principal
from pumpfun_intelligence.auth.service import Principal
from pumpfun_intelligence.db.models import TrainingRun, TrainingRunEvent
from pumpfun_intelligence.experiments.domain import TrainingRunStage, TrainingRunStatus
from pumpfun_intelligence.experiments.lease import TrainingRunLease
from pumpfun_intelligence.experiments.repository import (
    IdempotencyConflictError,
    SourceSnapshot,
    TrainingRunCreateResult,
    TrainingRunRepository,
)
from pumpfun_intelligence.experiments.run_schemas import TrainingRunCreateRequest
from pumpfun_intelligence.experiments.service import (
    InvalidTrainingRunTransitionError,
    TrainingRunLeaseLostError,
    TrainingRunService,
)

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)


class _StatementResult:
    def scalar_one_or_none(self):
        return None


class _WatermarkResult:
    def one(self):
        return 42, NOW


class _CoverageResult:
    def __init__(self, rows) -> None:
        self.rows = rows

    def all(self):
        return self.rows


class _SourceSnapshotSession:
    def __init__(self) -> None:
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return _WatermarkResult() if len(self.statements) == 2 else _StatementResult()

    async def scalars(self, statement):
        self.statements.append(statement)
        return _CoverageResult(
            [
                SimpleNamespace(
                    id=1,
                    source="pumpportal",
                    stream="launches_migrations",
                    connected_at=NOW - timedelta(minutes=5),
                    last_heartbeat_at=NOW + timedelta(minutes=1),
                    disconnected_at=None,
                    end_reason=None,
                )
            ]
        )


class _RepositoryCaptureSession:
    def __init__(self, existing) -> None:
        self.existing = existing
        self.statements: list[object] = []

    async def execute(self, statement):
        self.statements.append(statement)
        return _StatementResult()

    async def scalar(self, statement):
        self.statements.append(statement)
        return self.existing

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class FakeTrainingRunRepository:
    """In-memory contract fake; PostgreSQL behavior is covered by migration checks."""

    def __init__(self) -> None:
        self.runs: dict[UUID, TrainingRun] = {}
        self.by_request: dict[UUID, TrainingRun] = {}
        self.audit: dict[UUID, list[TrainingRunEvent]] = {}
        self.next_event_id = 1
        self.locked = None

    async def capture_source_snapshot(self, *, data_cutoff_at: datetime) -> SourceSnapshot:
        return SourceSnapshot(
            event_id_cutoff=0,
            watermark_received_at=None,
            coverage_manifest=[],
        )

    def _event(
        self,
        run: TrainingRun,
        *,
        event_type: str,
        from_status: Optional[str],
        to_status: str,
        stage: str,
        message: Optional[str],
        details: Optional[dict[str, object]] = None,
    ) -> None:
        event = TrainingRunEvent(
            id=self.next_event_id,
            training_run_id=run.id,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            stage=stage,
            actor="api",
            message=message,
            details=details or {},
            created_at=NOW,
        )
        self.next_event_id += 1
        self.audit.setdefault(run.id, []).append(event)

    async def create_or_get(self, **values) -> TrainingRunCreateResult:
        existing = self.by_request.get(values["client_request_id"])
        if existing is not None:
            if existing.spec_hash != values["spec_hash"]:
                raise IdempotencyConflictError
            return TrainingRunCreateResult(existing, replayed=True)

        spec = values["normalized_spec"]
        run = TrainingRun(
            id=values["run_id"],
            workspace_id=DEFAULT_WORKSPACE_ID,
            client_request_id=values["client_request_id"],
            name=spec["name"],
            status=TrainingRunStatus.QUEUED.value,
            stage=TrainingRunStage.QUEUED.value,
            progress=Decimal("0"),
            normalized_spec=spec,
            spec_hash=values["spec_hash"],
            spec_version=spec["schema_version"],
            feature_catalog_version=spec["feature_catalog_version"],
            feature_schema_version=spec["feature_schema_version"],
            data_cutoff_at=values["data_cutoff_at"],
            source_event_id_cutoff=values["source_event_id_cutoff"],
            source_watermark_received_at=values["source_watermark_received_at"],
            source_coverage_manifest=values["source_coverage_manifest"],
            dataset_summary=None,
            error=None,
            completion_contract_version="model_artifact_v1",
            attempt_count=0,
            worker_id=None,
            lease_expires_at=None,
            heartbeat_at=None,
            created_at=NOW,
            updated_at=NOW,
            started_at=None,
            completed_at=None,
        )
        self.runs[run.id] = run
        self.by_request[run.client_request_id] = run
        self._event(
            run,
            event_type="created",
            from_status=None,
            to_status=run.status,
            stage=run.stage,
            message="Training run accepted",
        )
        return TrainingRunCreateResult(run, replayed=False)

    async def get(self, run_id: UUID, *, for_update: bool = False) -> Optional[TrainingRun]:
        return self.runs.get(run_id)

    async def get_owned(self, lease: TrainingRunLease) -> Optional[TrainingRun]:
        run = self.runs.get(lease.run_id)
        if (
            run is not None
            and run.worker_id == lease.worker_id
            and run.attempt_count == lease.attempt_count
        ):
            return run
        return None

    async def get_owned_lock(self, lease: TrainingRunLease):
        run = await self.get_owned(lease)
        if run is None:
            return None
        self.locked = SimpleNamespace(run=run, lease=lease)
        return self.locked

    def owns_lock(self, locked) -> bool:
        return locked is self.locked

    async def list_runs(self, *, status, limit: int, offset: int):
        runs = list(self.runs.values())
        if status is not None:
            runs = [run for run in runs if run.status == status.value]
        return runs[offset : offset + limit], len(runs)

    async def events(self, run_id: UUID) -> list[TrainingRunEvent]:
        return self.audit.get(run_id, [])

    async def apply_transition(self, run: TrainingRun, **values) -> TrainingRun:
        previous = run.status
        previous_stage = run.stage
        run.status = values["target"].value
        run.stage = values["stage"].value
        run.progress = values["progress"]
        if values["dataset_summary"] is not None:
            run.dataset_summary = values["dataset_summary"]
        if values["error"] is not None:
            run.error = values["error"]
        run.updated_at = values["now"]
        if values["target"] is TrainingRunStatus.RUNNING:
            run.started_at = run.started_at or values["now"]
        else:
            run.completed_at = values["now"]
        if values["target"] is TrainingRunStatus.SUCCEEDED:
            run.progress = Decimal("1")
        if previous != run.status:
            event_type = "status_changed"
        elif previous_stage != run.stage:
            event_type = "stage_changed"
        else:
            event_type = "run_updated"
        self._event(
            run,
            event_type=event_type,
            from_status=previous,
            to_status=run.status,
            stage=run.stage,
            message=values["message"],
            details={
                "from_stage": previous_stage,
                "requested_stage": run.stage,
                "progress": str(run.progress),
            },
        )
        return run

    async def record_rejected_transition(self, run: TrainingRun, **values) -> None:
        self._event(
            run,
            event_type="transition_rejected",
            from_status=run.status,
            to_status=values["target"].value,
            stage=values["stage"].value,
            message=values["message"],
            details={
                "from_stage": run.stage,
                "requested_stage": values["stage"].value,
            },
        )


def _payload(client_request_id: UUID, *, name: str = "baseline") -> dict[str, object]:
    return {
        "client_request_id": str(client_request_id),
        "spec": {
            "name": name,
            "dataset": {
                "training_start": "2026-06-01T00:00:00Z",
                "training_end": "2026-07-01T00:00:00Z",
            },
        },
    }


def _claim(run: TrainingRun) -> TrainingRunLease:
    run.status = TrainingRunStatus.RUNNING.value
    run.stage = TrainingRunStage.PREPARING_DATASET.value
    run.progress = Decimal("0.01")
    run.worker_id = "worker:test"
    run.attempt_count = 1
    run.heartbeat_at = NOW
    run.lease_expires_at = NOW + timedelta(minutes=1)
    run.started_at = NOW
    return TrainingRunLease(run.id, run.worker_id, run.attempt_count)


def _test_app(repository: FakeTrainingRunRepository) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    service = TrainingRunService(repository, clock=lambda: NOW)  # type: ignore[arg-type]

    async def override_service():
        yield service

    async def override_principal() -> Principal:
        return Principal(
            user_id=DEFAULT_USER_ID,
            workspace_id=DEFAULT_WORKSPACE_ID,
            role="owner",
            api_key_id=None,
        )

    app.dependency_overrides[get_training_run_service] = override_service
    app.dependency_overrides[get_principal] = override_principal
    return app


async def test_create_replay_list_and_detail_are_durable_contracts() -> None:
    repository = FakeTrainingRunRepository()
    app = _test_app(repository)
    request_id = uuid4()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = await client.post("/api/v1/training-runs", json=_payload(request_id))
        replayed = await client.post("/api/v1/training-runs", json=_payload(request_id))
        listed = await client.get("/api/v1/training-runs")
        detail = await client.get(created.headers["Location"])

    assert created.status_code == 202
    assert created.headers["Idempotency-Replayed"] == "false"
    assert replayed.status_code == 200
    assert replayed.headers["Idempotency-Replayed"] == "true"
    assert replayed.json()["id"] == created.json()["id"]
    assert listed.json()["total"] == 1
    assert detail.json()["normalized_spec"]["model"]["random_seed"] == 42
    assert detail.json()["data_cutoff_at"] == NOW.isoformat().replace("+00:00", "Z")
    assert detail.json()["events"][0]["event_type"] == "created"


async def test_repository_uses_atomic_postgres_idempotency() -> None:
    request_id = uuid4()
    session = _RepositoryCaptureSession(SimpleNamespace(spec_hash="same"))
    repository = TrainingRunRepository(session)  # type: ignore[arg-type]

    result = await repository.create_or_get(
        run_id=uuid4(),
        client_request_id=request_id,
        normalized_spec={
            "name": "baseline",
            "schema_version": "experiment_spec_v1",
            "feature_catalog_version": "feature_catalog_v2",
            "feature_schema_version": "causal_features_v1",
        },
        spec_hash="same",
        data_cutoff_at=NOW,
        source_event_id_cutoff=0,
        source_watermark_received_at=None,
        source_coverage_manifest=[],
        actor="api",
    )

    compiled = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (workspace_id, client_request_id) DO NOTHING" in compiled
    assert result.replayed is True


async def test_source_snapshot_freezes_events_and_caps_live_coverage() -> None:
    session = _SourceSnapshotSession()
    repository = TrainingRunRepository(session)  # type: ignore[arg-type]

    snapshot = await repository.capture_source_snapshot(data_cutoff_at=NOW)

    assert "LOCK TABLE token_events, ingestion_coverage IN SHARE MODE" in str(session.statements[0])
    assert snapshot.event_id_cutoff == 42
    assert snapshot.watermark_received_at == NOW
    assert snapshot.coverage_manifest == [
        {
            "source": "pumpportal",
            "stream": "launches_migrations",
            "connected_at": (NOW - timedelta(minutes=5)).isoformat(),
            "covered_until": NOW.isoformat(),
            "end_reason": None,
        }
    ]


async def test_reusing_idempotency_key_for_different_spec_is_conflict() -> None:
    repository = FakeTrainingRunRepository()
    app = _test_app(repository)
    request_id = uuid4()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await client.post("/api/v1/training-runs", json=_payload(request_id))
        response = await client.post(
            "/api/v1/training-runs",
            json=_payload(request_id, name="different"),
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "idempotency_conflict"


async def test_full_state_machine_and_invalid_terminal_transition_are_audited() -> None:
    repository = FakeTrainingRunRepository()
    service = TrainingRunService(repository, clock=lambda: NOW)  # type: ignore[arg-type]
    created = await service.create(TrainingRunCreateRequest.model_validate(_payload(uuid4())))

    lease = _claim(created.run)
    running = await service.advance(
        created.run.id,
        stage=TrainingRunStage.PREPARING_DATASET,
        progress=0.1,
        message="worker claimed run",
        actor="worker:test",
        lease=lease,
    )
    assert running.stage == "preparing_dataset"
    training = await service.advance(
        running.id,
        stage=TrainingRunStage.TRAINING,
        progress=0.35,
        dataset_summary={"included_tokens": 120},
        actor="worker:test",
        lease=lease,
    )
    evaluating = await service.advance(
        training.id,
        stage=TrainingRunStage.EVALUATING,
        progress=0.7,
        actor="worker:test",
        lease=lease,
    )
    persisting = await service.advance(
        evaluating.id,
        stage=TrainingRunStage.PERSISTING_ARTIFACT,
        progress=0.9,
        actor="worker:test",
        lease=lease,
    )
    succeeded = await service.change_status(
        persisting.id,
        target=TrainingRunStatus.SUCCEEDED,
        stage=TrainingRunStage.COMPLETE,
        message="artifact persisted",
        actor="worker:test",
        lease=lease,
    )

    assert succeeded.status == "succeeded"
    assert succeeded.stage == "complete"
    assert succeeded.progress == 1
    assert succeeded.dataset_summary == {"included_tokens": 120}
    assert succeeded.started_at == NOW
    assert succeeded.completed_at == NOW
    with pytest.raises(InvalidTrainingRunTransitionError):
        await service.cancel(succeeded.id, reason=None)
    assert repository.audit[succeeded.id][-1].event_type == "transition_rejected"


async def test_locked_completion_uses_the_verified_fencing_attempt() -> None:
    repository = FakeTrainingRunRepository()
    service = TrainingRunService(repository, clock=lambda: NOW)  # type: ignore[arg-type]
    created = await service.create(TrainingRunCreateRequest.model_validate(_payload(uuid4())))
    lease = _claim(created.run)
    created.run.stage = TrainingRunStage.PERSISTING_ARTIFACT.value
    created.run.progress = Decimal("0.9")

    locked = await repository.get_owned_lock(lease)
    assert locked is not None
    repository.locked = None
    with pytest.raises(TrainingRunLeaseLostError):
        await service.change_locked_status(
            locked,  # type: ignore[arg-type]
            target=TrainingRunStatus.SUCCEEDED,
            stage=TrainingRunStage.COMPLETE,
            progress=1,
            message="stale capability",
            actor=lease.worker_id,
        )

    locked = await repository.get_owned_lock(lease)
    assert locked is not None
    completed = await service.change_locked_status(
        locked,  # type: ignore[arg-type]
        target=TrainingRunStatus.SUCCEEDED,
        stage=TrainingRunStage.COMPLETE,
        progress=1,
        message="artifact persisted",
        actor=lease.worker_id,
    )

    assert completed.status == TrainingRunStatus.SUCCEEDED.value
    assert completed.stage == TrainingRunStage.COMPLETE.value


async def test_stage_skips_and_progress_regressions_are_rejected_and_audited() -> None:
    repository = FakeTrainingRunRepository()
    service = TrainingRunService(repository, clock=lambda: NOW)  # type: ignore[arg-type]
    created = await service.create(TrainingRunCreateRequest.model_validate(_payload(uuid4())))
    lease = _claim(created.run)
    await service.advance(
        created.run.id,
        stage=TrainingRunStage.PREPARING_DATASET,
        progress=0.2,
        actor="worker:test",
        lease=lease,
    )

    with pytest.raises(InvalidTrainingRunTransitionError):
        await service.advance(
            created.run.id,
            stage=TrainingRunStage.EVALUATING,
            progress=0.5,
            actor="worker:test",
            lease=lease,
        )
    with pytest.raises(InvalidTrainingRunTransitionError):
        await service.advance(
            created.run.id,
            stage=TrainingRunStage.PREPARING_DATASET,
            progress=0.1,
            actor="worker:test",
            lease=lease,
        )

    rejected = repository.audit[created.run.id][-2:]
    assert [event.event_type for event in rejected] == [
        "transition_rejected",
        "transition_rejected",
    ]
    assert rejected[0].details["requested_stage"] == "evaluating"


async def test_failure_requires_and_persists_structured_error_details() -> None:
    repository = FakeTrainingRunRepository()
    service = TrainingRunService(repository, clock=lambda: NOW)  # type: ignore[arg-type]
    created = await service.create(TrainingRunCreateRequest.model_validate(_payload(uuid4())))
    lease = _claim(created.run)
    await service.advance(
        created.run.id,
        stage=TrainingRunStage.PREPARING_DATASET,
        progress=0.1,
        actor="worker:test",
        lease=lease,
    )
    with pytest.raises(InvalidTrainingRunTransitionError):
        await service.fail(
            created.run.id,
            error={},
            actor="worker:test",
            lease=lease,
        )
    failed = await service.fail(
        created.run.id,
        error={"code": "dataset_build_failed", "retryable": False},
        actor="worker:test",
        lease=lease,
    )

    assert failed.status == "failed"
    assert failed.stage == "failed"
    assert failed.error == {"code": "dataset_build_failed", "retryable": False}


async def test_invalid_experiment_is_not_persisted() -> None:
    repository = FakeTrainingRunRepository()
    app = _test_app(repository)
    payload = _payload(uuid4())
    payload["spec"]["dataset"]["target"] = {"horizon_seconds": 3600}  # type: ignore[index]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/api/v1/training-runs", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_experiment_spec"
    assert repository.runs == {}


async def test_cancel_is_idempotent_and_terminal_rejection_is_audited() -> None:
    repository = FakeTrainingRunRepository()
    app = _test_app(repository)
    request_id = uuid4()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = await client.post("/api/v1/training-runs", json=_payload(request_id))
        run_id = UUID(created.json()["id"])
        cancelled = await client.post(
            f"/api/v1/training-runs/{run_id}/cancel",
            json={"reason": "user requested"},
        )
        repeated = await client.post(
            f"/api/v1/training-runs/{run_id}/cancel",
            json={},
        )

    assert cancelled.json()["status"] == "cancelled"
    assert repeated.status_code == 200
    assert [event.event_type for event in repository.audit[run_id]] == [
        "created",
        "status_changed",
    ]

    terminal = repository.runs[run_id]
    terminal.status = TrainingRunStatus.SUCCEEDED.value
    terminal.stage = TrainingRunStage.COMPLETE.value
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        rejected = await client.post(
            f"/api/v1/training-runs/{run_id}/cancel",
            json={},
        )

    assert rejected.status_code == 409
    assert rejected.json()["detail"]["requested_stage"] == "cancelled"
    assert repository.audit[run_id][-1].event_type == "transition_rejected"
