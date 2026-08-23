"""HTTP contract checks for immutable model-artifact reads."""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI
from sqlalchemy.dialects import postgresql

from pumpfun_intelligence.api.artifact_dependencies import (
    get_model_artifact_repository,
)
from pumpfun_intelligence.api.model_artifact_routes import router
from pumpfun_intelligence.training.artifact_repository import (
    ModelArtifactRepository,
    PredictionReadRow,
)

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)


def _artifact(*, artifact_id: UUID, run_id: UUID, dataset_id: UUID):
    return SimpleNamespace(
        id=artifact_id,
        training_run_id=run_id,
        training_dataset_id=dataset_id,
        artifact_schema_version="model_artifact_v1",
        model_family="logistic_regression",
        trainer_version="logistic_trainer_v1",
        preprocessing_version="standardize_v1",
        evaluator_version="binary_evaluator_v1",
        scoring_version="logistic_score_v1",
        serialization_format="canonical_json_v1",
        code_version="test-revision",
        spec_hash="a" * 64,
        dataset_fingerprint="b" * 64,
        feature_catalog_version="feature_catalog_v2",
        feature_schema_version="causal_features_v1",
        selected_feature_keys=["trade_count", "net_sol_flow"],
        model_payload={"schema_version": "logistic_model_v1"},
        preprocessing={"features": [{"key": "trade_count"}]},
        parameters={"bias_hex": "0x0.0p+0", "weight_hex": []},
        normalized_model_spec={"family": "logistic_regression"},
        training_metadata={"train_count": 10},
        runtime_manifest={"python": "3.12"},
        decision_threshold=Decimal("0.5"),
        prediction_set_fingerprint="c" * 64,
        evaluation_set_fingerprint="d" * 64,
        metrics_summary={"test": {"roc_auc": 0.75}},
        artifact_fingerprint="e" * 64,
        created_at=NOW,
        finalized_at=NOW,
    )


class FakeArtifactRepository:
    def __init__(self, artifact) -> None:
        self.artifact = artifact
        self.list_args = None
        self.prediction_args = None

    async def list_artifacts(self, **values):
        self.list_args = values
        return ([self.artifact], 1) if self.artifact else ([], 0)

    async def get(self, artifact_id: UUID):
        if self.artifact and artifact_id == self.artifact.id:
            return self.artifact
        return None

    async def get_by_run(self, run_id: UUID):
        if self.artifact and run_id == self.artifact.training_run_id:
            return self.artifact
        return None

    async def list_evaluations(self, artifact_id: UUID):
        return [
            SimpleNamespace(
                id=1,
                model_artifact_id=artifact_id,
                partition="test",
                evaluator_version="binary_evaluator_v1",
                sample_count=4,
                positive_count=1,
                negative_count=3,
                metrics={"roc_auc": 0.75},
                undefined_metrics={},
                prediction_set_fingerprint="f" * 64,
                evaluation_fingerprint="1" * 64,
                computed_at=NOW,
            )
        ]

    async def list_predictions(self, artifact_id: UUID, **values):
        self.prediction_args = {"artifact_id": artifact_id, **values}
        prediction = SimpleNamespace(
            id=7,
            model_artifact_id=artifact_id,
            training_dataset_id=self.artifact.training_dataset_id,
            training_dataset_row_id=12,
            partition="test",
            fixed_label=True,
            score=Decimal("0.875"),
            score_hex="0x1.c000000000000p-1",
            predicted_label=True,
            row_hash="2" * 64,
            prediction_hash="3" * 64,
            created_at=NOW,
        )
        dataset_row = SimpleNamespace(
            id=12,
            mint="mint-a",
            launch_observed_at=NOW,
        )
        return [PredictionReadRow(prediction, dataset_row)], 1


class _EmptyRows:
    def all(self):
        return []


class _ReadSession:
    def __init__(self) -> None:
        self.scalar_statements = []
        self.scalars_statements = []
        self.execute_statements = []

    async def scalars(self, statement):
        self.scalars_statements.append(statement)
        return _EmptyRows()

    async def scalar(self, statement):
        self.scalar_statements.append(statement)
        return 0

    async def execute(self, statement):
        self.execute_statements.append(statement)
        return _EmptyRows()


def _app(repository: FakeArtifactRepository) -> FastAPI:
    app = FastAPI()
    app.include_router(router)

    async def override_repository():
        yield repository

    app.dependency_overrides[get_model_artifact_repository] = override_repository
    return app


async def test_artifact_registry_list_detail_and_run_lookup() -> None:
    artifact_id, run_id, dataset_id = uuid4(), uuid4(), uuid4()
    repository = FakeArtifactRepository(
        _artifact(artifact_id=artifact_id, run_id=run_id, dataset_id=dataset_id)
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(repository)), base_url="http://test"
    ) as client:
        listed = await client.get(
            "/api/v1/model-artifacts",
            params={"training_run_id": str(run_id), "limit": 20, "offset": 0},
        )
        detail = await client.get(f"/api/v1/model-artifacts/{artifact_id}")
        by_run = await client.get(f"/api/v1/training-runs/{run_id}/model-artifact")

    assert listed.status_code == detail.status_code == by_run.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["selected_feature_keys"] == [
        "trade_count",
        "net_sol_flow",
    ]
    assert repository.list_args == {
        "training_run_id": run_id,
        "limit": 20,
        "offset": 0,
    }
    assert detail.json()["parameters"]["bias_hex"] == "0x0.0p+0"
    assert by_run.json()["artifact_fingerprint"] == "e" * 64


async def test_evaluation_and_paginated_prediction_evidence() -> None:
    artifact_id, run_id, dataset_id = uuid4(), uuid4(), uuid4()
    repository = FakeArtifactRepository(
        _artifact(artifact_id=artifact_id, run_id=run_id, dataset_id=dataset_id)
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(repository)), base_url="http://test"
    ) as client:
        evaluations = await client.get(f"/api/v1/model-artifacts/{artifact_id}/evaluations")
        predictions = await client.get(
            f"/api/v1/model-artifacts/{artifact_id}/predictions",
            params={"partition": "test", "limit": 25, "offset": 5},
        )

    assert evaluations.status_code == predictions.status_code == 200
    assert evaluations.json()["items"][0]["metrics"]["roc_auc"] == 0.75
    assert predictions.json()["items"][0] == {
        "id": 7,
        "model_artifact_id": str(artifact_id),
        "training_dataset_id": str(dataset_id),
        "training_dataset_row_id": 12,
        "mint": "mint-a",
        "launch_observed_at": "2026-08-21T12:00:00Z",
        "partition": "test",
        "fixed_label": True,
        "score": 0.875,
        "score_hex": "0x1.c000000000000p-1",
        "predicted_label": True,
        "row_hash": "2" * 64,
        "prediction_hash": "3" * 64,
        "created_at": "2026-08-21T12:00:00Z",
    }
    assert repository.prediction_args == {
        "artifact_id": artifact_id,
        "partition": "test",
        "limit": 25,
        "offset": 5,
    }


async def test_missing_artifact_and_invalid_partition_are_explicit() -> None:
    repository = FakeArtifactRepository(None)
    missing_id = uuid4()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(repository)), base_url="http://test"
    ) as client:
        missing = await client.get(f"/api/v1/model-artifacts/{missing_id}")
        invalid_partition = await client.get(
            f"/api/v1/model-artifacts/{missing_id}/predictions",
            params={"partition": "future"},
        )

    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "model_artifact_not_found"
    assert invalid_partition.status_code == 422


async def test_repository_filters_finalized_artifacts_and_orders_predictions() -> None:
    run_id, artifact_id = uuid4(), uuid4()
    session = _ReadSession()
    repository = ModelArtifactRepository(session)  # type: ignore[arg-type]

    artifacts, artifact_total = await repository.list_artifacts(
        training_run_id=run_id,
        limit=20,
        offset=10,
    )
    predictions, prediction_total = await repository.list_predictions(
        artifact_id,
        partition="test",
        limit=25,
        offset=5,
    )

    artifact_sql = str(session.scalars_statements[0].compile(dialect=postgresql.dialect()))
    prediction_sql = str(session.execute_statements[0].compile(dialect=postgresql.dialect()))
    assert artifacts == predictions == []
    assert artifact_total == prediction_total == 0
    assert "model_artifacts.finalized_at IS NOT NULL" in artifact_sql
    assert "model_artifacts.training_run_id =" in artifact_sql
    assert "model_artifacts.created_at DESC, model_artifacts.id DESC" in artifact_sql
    assert "JOIN training_dataset_rows" in prediction_sql
    assert "model_predictions.partition =" in prediction_sql
    assert "training_dataset_rows.launch_observed_at" in prediction_sql
