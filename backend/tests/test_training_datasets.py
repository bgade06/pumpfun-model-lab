"""Dataset persistence and read-boundary contracts."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.dialects import postgresql

from pumpfun_intelligence.api.dataset_routes import router
from pumpfun_intelligence.api.dependencies import get_training_dataset_repository
from pumpfun_intelligence.db.models import TrainingDataset
from pumpfun_intelligence.experiments.dataset import (
    PreparedDataset,
    PreparedDatasetRow,
)
from pumpfun_intelligence.experiments.dataset_repository import (
    DatasetIdentityConflictError,
    TrainingDatasetRepository,
)

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)


class _ScalarResult:
    def __init__(self, value) -> None:
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _RepositorySession:
    def __init__(self, *, created=None, existing=None) -> None:
        self.created = created
        self.existing = existing
        self.statement = None
        self.added = []
        self.commits = 0
        self.flushes = 0
        self.rollbacks = 0

    async def execute(self, statement):
        self.statement = statement
        return _ScalarResult(self.created)

    async def scalar(self, statement):
        return self.existing

    def add_all(self, rows) -> None:
        self.added.extend(rows)

    async def commit(self) -> None:
        self.commits += 1

    async def flush(self) -> None:
        self.flushes += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def refresh(self, value) -> None:
        return None


def _prepared(*, fingerprint: str = "a" * 64) -> PreparedDataset:
    observation_at = NOW + timedelta(seconds=60)
    label_cutoff_at = NOW + timedelta(hours=24)
    row = PreparedDatasetRow(
        mint="mint-a",
        launch_event_id=1,
        migration_event_id=3,
        provider_launched_at=NOW,
        launch_observed_at=NOW,
        observation_at=observation_at,
        label_cutoff_at=label_cutoff_at,
        migrated_at=NOW + timedelta(hours=1),
        migration_received_at=NOW + timedelta(hours=1),
        feature_values={"initial_market_cap_sol": Decimal("2.5")},
        missing_feature_keys=[],
        feature_event_ids=[2],
        data_completeness=Decimal("1"),
        fixed_label=True,
        label_source="migration_event",
        disposition="included",
        partition="test",
        exclusion_codes=[],
        exclusion_details={},
        row_hash="b" * 64,
    )
    return PreparedDataset(
        dataset_schema_version="training_dataset_v1",
        builder_version="causal_builder_v1",
        partition_version="chronological_v1",
        spec_hash="c" * 64,
        source_event_id_cutoff=3,
        source_watermark_received_at=NOW,
        source_coverage_manifest=[{"connected_at": NOW, "covered_until": label_cutoff_at}],
        data_cutoff_at=label_cutoff_at,
        training_start=NOW - timedelta(days=1),
        training_end=NOW + timedelta(days=1),
        observation_horizon_seconds=60,
        label_horizon_seconds=86_400,
        feature_catalog_version="feature_catalog_v2",
        feature_schema_version="causal_features_v1",
        selected_feature_keys=["initial_market_cap_sol"],
        candidate_count=1,
        included_count=1,
        excluded_count=0,
        positive_count=1,
        negative_count=0,
        train_count=0,
        validation_count=0,
        test_count=1,
        exclusion_summary={},
        partition_summary={"test": {"rows": 1}},
        baseline_summary={},
        fingerprint=fingerprint,
        rows=[row],
    )


async def test_persist_is_atomic_and_maps_json_safe_rows() -> None:
    run_id = uuid4()
    created = TrainingDataset(id=uuid4(), fingerprint="a" * 64)
    session = _RepositorySession(created=created)
    repository = TrainingDatasetRepository(session)  # type: ignore[arg-type]

    result = await repository.persist(_prepared(), run_id)

    compiled = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (training_run_id) DO NOTHING" in compiled
    assert result.replayed is False
    assert result.dataset.finalized_at is not None
    assert session.commits == 1
    assert session.flushes == 1
    assert session.added[0].feature_values == {"initial_market_cap_sol": "2.5"}
    assert session.added[0].training_dataset_id == created.id


async def test_persist_replays_only_an_identical_dataset() -> None:
    run_id = uuid4()
    existing = TrainingDataset(id=uuid4(), training_run_id=run_id, fingerprint="a" * 64)
    session = _RepositorySession(existing=existing)
    repository = TrainingDatasetRepository(session)  # type: ignore[arg-type]

    replay = await repository.persist(_prepared(), run_id)
    assert replay.replayed is True

    conflict_session = _RepositorySession(existing=existing)
    conflict_repository = TrainingDatasetRepository(  # type: ignore[arg-type]
        conflict_session
    )
    with pytest.raises(DatasetIdentityConflictError):
        await conflict_repository.persist(_prepared(fingerprint="d" * 64), run_id)
    assert conflict_session.rollbacks == 1


def _dataset(run_id: UUID) -> TrainingDataset:
    return TrainingDataset(
        id=uuid4(),
        training_run_id=run_id,
        dataset_schema_version="training_dataset_v1",
        builder_version="causal_builder_v1",
        partition_version="chronological_v1",
        spec_hash="c" * 64,
        source_event_id_cutoff=3,
        source_watermark_received_at=NOW,
        source_coverage_manifest=[],
        data_cutoff_at=NOW,
        training_start=NOW - timedelta(days=2),
        training_end=NOW - timedelta(days=1),
        observation_horizon_seconds=60,
        label_horizon_seconds=86_400,
        feature_catalog_version="feature_catalog_v2",
        feature_schema_version="causal_features_v1",
        selected_feature_keys=["initial_market_cap_sol"],
        candidate_count=2,
        included_count=1,
        excluded_count=1,
        positive_count=1,
        negative_count=0,
        train_count=0,
        validation_count=0,
        test_count=1,
        exclusion_summary={"provider_gap": 1},
        partition_summary={"test": {"rows": 1}},
        baseline_summary={},
        fingerprint="a" * 64,
        built_at=NOW,
        finalized_at=NOW,
    )


async def test_dataset_endpoint_returns_summary_or_not_found() -> None:
    run_id = uuid4()

    class FakeRepository:
        async def get_by_run(self, requested_run_id: UUID):
            return _dataset(run_id) if requested_run_id == run_id else None

    app = FastAPI()
    app.include_router(router)

    async def override_repository():
        yield FakeRepository()

    app.dependency_overrides[get_training_dataset_repository] = override_repository
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        found = await client.get(f"/api/v1/training-runs/{run_id}/dataset")
        missing = await client.get(f"/api/v1/training-runs/{uuid4()}/dataset")

    assert found.status_code == 200
    assert found.json()["fingerprint"] == "a" * 64
    assert found.json()["finalized_at"] == NOW.isoformat().replace("+00:00", "Z")
    assert found.json()["candidate_count"] == 2
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "training_dataset_not_found"
