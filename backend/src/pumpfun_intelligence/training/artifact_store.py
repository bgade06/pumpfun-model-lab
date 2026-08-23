"""Atomic persistence for a reproducible training output and run completion."""

import asyncio
import platform
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import (
    ArtifactEvaluation,
    ModelArtifact,
    ModelPrediction,
    TrainingDataset,
    TrainingRunEvent,
)
from pumpfun_intelligence.experiments.domain import (
    TrainingRunStage,
    TrainingRunStatus,
)
from pumpfun_intelligence.experiments.fingerprint import canonicalize, fingerprint_json
from pumpfun_intelligence.experiments.lease import TrainingRunLease
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.service import (
    TrainingRunLeaseLostError,
    TrainingRunService,
)
from pumpfun_intelligence.training.contracts import TrainingOutput
from pumpfun_intelligence.training.input_repository import TrainingInputRepository
from pumpfun_intelligence.training.pipeline import validate_training_output

ARTIFACT_SCHEMA_VERSION = "model_artifact_v1"
SERIALIZATION_FORMAT = "canonical_json_float_hex_v1"


class ArtifactIdentityConflictError(RuntimeError):
    """A run already owns a different artifact identity."""


@dataclass(frozen=True)
class ArtifactPersistResult:
    artifact: ModelArtifact
    replayed: bool


class ArtifactWriteService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        # The fenced worker may own a run in any workspace.
        self.run_repository = TrainingRunRepository(session, workspace_id=None)
        self.lifecycle = TrainingRunService(self.run_repository)

    async def persist_and_complete(
        self,
        run_id: UUID,
        *,
        lease: TrainingRunLease,
        dataset: TrainingDataset,
        output: TrainingOutput,
        code_version: str,
        actor: str,
    ) -> ArtifactPersistResult:
        """Finalize evidence and run success in the same fenced transaction."""

        material = await TrainingInputRepository(self.session).load(run_id)
        if (
            dataset.id != material.dataset.id
            or dataset.training_run_id != material.dataset.training_run_id
            or dataset.fingerprint != material.dataset.fingerprint
        ):
            raise RuntimeError("artifact input does not match the run's frozen dataset")
        await asyncio.to_thread(
            validate_training_output,
            material.input_dataset,
            material.config,
            output,
        )

        # Lock after validation so lease reclaim only waits for the atomic write.
        locked = await self.run_repository.get_owned_lock(lease)
        if locked is None:
            raise TrainingRunLeaseLostError(str(run_id))
        run = locked.run
        if run.id != run_id or run.stage != TrainingRunStage.PERSISTING_ARTIFACT.value:
            raise RuntimeError("artifacts may only be persisted from the artifact stage")
        if run.completion_contract_version != ARTIFACT_SCHEMA_VERSION:
            raise RuntimeError("training run does not use the artifact completion contract")
        dataset = material.dataset
        if dataset.training_run_id != run.id or dataset.finalized_at is None:
            raise RuntimeError("artifact dataset is not the run's finalized snapshot")

        prepared = _prepare_artifact(
            run=run,
            dataset=dataset,
            output=output,
            code_version=code_version,
            attempt_count=lease.attempt_count,
        )
        existing = await self.session.scalar(
            select(ModelArtifact).where(ModelArtifact.training_run_id == run.id).with_for_update()
        )
        if existing is not None:
            if existing.artifact_fingerprint != prepared["artifact_fingerprint"]:
                raise ArtifactIdentityConflictError(str(run.id))
            if existing.finalized_at is None:
                raise ArtifactIdentityConflictError("an incomplete artifact requires rollback")
            artifact = existing
            replayed = True
        else:
            artifact = ModelArtifact(id=uuid4(), **prepared)
            self.session.add(artifact)
            await self.session.flush()
            self.session.add_all(_predictions(artifact, dataset, output))
            evaluations = _evaluations(artifact, output)
            self.session.add_all(evaluations)
            await self.session.flush()
            artifact.finalized_at = datetime.now(timezone.utc)
            await self.session.flush()
            self.session.add(
                TrainingRunEvent(
                    training_run_id=run.id,
                    event_type="artifact_finalized",
                    from_status=run.status,
                    to_status=run.status,
                    stage=run.stage,
                    actor=actor,
                    message="Model artifact and evaluation evidence finalized",
                    details={
                        "artifact_id": str(artifact.id),
                        "artifact_fingerprint": artifact.artifact_fingerprint,
                    },
                )
            )
            replayed = False

        await self.lifecycle.change_locked_status(
            locked,
            target=TrainingRunStatus.SUCCEEDED,
            stage=TrainingRunStage.COMPLETE,
            progress=1,
            actor=actor,
            message="Training run completed",
            commit=False,
        )
        await self.session.commit()
        await self.session.refresh(artifact)
        return ArtifactPersistResult(artifact=artifact, replayed=replayed)


def _prepare_artifact(
    *,
    run: Any,
    dataset: TrainingDataset,
    output: TrainingOutput,
    code_version: str,
    attempt_count: int,
) -> dict[str, Any]:
    model = output.model_payload
    evaluation_fingerprint = fingerprint_json(output.evaluation)
    runtime_manifest = {
        "python_implementation": platform.python_implementation(),
        "python_version": platform.python_version(),
        "runtime_platform": platform.platform(),
    }
    training_metadata = {
        "attempt_count": attempt_count,
        "dataset_schema_version": dataset.dataset_schema_version,
        "model_fingerprint": output.model_fingerprint,
        "training_output_version": output.artifact_payload["training_output_version"],
        "training_summary": model["training_summary"],
        "resolved_class_weights": model["resolved_class_weights"],
    }
    identity = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "training_run_id": str(run.id),
        "training_dataset_id": str(dataset.id),
        "spec_hash": run.spec_hash,
        "dataset_fingerprint": dataset.fingerprint,
        "selected_feature_keys": list(dataset.selected_feature_keys),
        "model_payload": model,
        "normalized_model_spec": run.normalized_spec["model"],
        "prediction_set_fingerprint": output.prediction_fingerprint,
        "evaluation_set_fingerprint": evaluation_fingerprint,
        "code_version": code_version,
        "runtime_manifest": runtime_manifest,
    }
    return {
        "training_run_id": run.id,
        "training_dataset_id": dataset.id,
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_family": model["family"],
        "trainer_version": model["algorithm_version"],
        "preprocessing_version": model["preprocessing_version"],
        "evaluator_version": output.evaluation["evaluation_version"],
        "scoring_version": model["score_semantics"],
        "serialization_format": SERIALIZATION_FORMAT,
        "code_version": code_version,
        "spec_hash": run.spec_hash,
        "dataset_fingerprint": dataset.fingerprint,
        "feature_catalog_version": dataset.feature_catalog_version,
        "feature_schema_version": dataset.feature_schema_version,
        "selected_feature_keys": list(dataset.selected_feature_keys),
        "model_payload": canonicalize(model),
        "preprocessing": canonicalize(model["preprocessing"]),
        "parameters": canonicalize(model["parameters"]),
        "normalized_model_spec": canonicalize(run.normalized_spec["model"]),
        "training_metadata": canonicalize(training_metadata),
        "runtime_manifest": runtime_manifest,
        "decision_threshold": Decimal(str(run.normalized_spec["evaluation"]["decision_threshold"])),
        "prediction_set_fingerprint": output.prediction_fingerprint,
        "evaluation_set_fingerprint": evaluation_fingerprint,
        "metrics_summary": canonicalize(output.evaluation["partitions"]),
        "artifact_fingerprint": fingerprint_json(identity),
    }


def _predictions(
    artifact: ModelArtifact,
    dataset: TrainingDataset,
    output: TrainingOutput,
) -> list[ModelPrediction]:
    return [
        ModelPrediction(
            model_artifact_id=artifact.id,
            training_dataset_id=dataset.id,
            training_dataset_row_id=prediction.dataset_row_id,
            partition=prediction.partition,
            fixed_label=prediction.fixed_label,
            score=Decimal(str(prediction.score)),
            score_hex=prediction.score_hex,
            predicted_label=prediction.predicted_label,
            row_hash=prediction.dataset_row_hash,
            prediction_hash=prediction.prediction_hash,
        )
        for prediction in output.predictions
    ]


def _evaluations(
    artifact: ModelArtifact,
    output: TrainingOutput,
) -> list[ArtifactEvaluation]:
    rows = []
    for partition in ("train", "validation", "test"):
        metrics = output.evaluation["partitions"][partition]
        partition_predictions = [
            prediction.as_payload()
            for prediction in output.predictions
            if prediction.partition == partition
        ]
        prediction_fingerprint = fingerprint_json(partition_predictions)
        undefined = {
            name: value["undefined_reason"]
            for name, value in metrics.items()
            if isinstance(value, dict) and value.get("undefined_reason") is not None
        }
        evaluation_identity = {
            "partition": partition,
            "metrics": metrics,
            "prediction_set_fingerprint": prediction_fingerprint,
        }
        rows.append(
            ArtifactEvaluation(
                model_artifact_id=artifact.id,
                partition=partition,
                evaluator_version=output.evaluation["evaluation_version"],
                sample_count=metrics["rows"],
                positive_count=metrics["positives"],
                negative_count=metrics["negatives"],
                metrics=canonicalize(metrics),
                undefined_metrics=undefined,
                prediction_set_fingerprint=prediction_fingerprint,
                evaluation_fingerprint=fingerprint_json(evaluation_identity),
            )
        )
    return rows
