"""Read persistence for finalized artifacts, evaluations, and predictions."""

from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    ArtifactEvaluation,
    ModelArtifact,
    ModelPrediction,
    TrainingDatasetRow,
    TrainingRun,
)
from pumpfun_intelligence.training.artifact_schemas import ArtifactPartition


@dataclass(frozen=True)
class PredictionReadRow:
    prediction: ModelPrediction
    dataset_row: TrainingDatasetRow


class ModelArtifactRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID = DEFAULT_WORKSPACE_ID,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id

    async def list_artifacts(
        self,
        *,
        training_run_id: Optional[UUID],
        limit: int,
        offset: int,
    ) -> tuple[list[ModelArtifact], int]:
        """List only finalized registry entries in stable newest-first order."""

        filters = [
            ModelArtifact.finalized_at.is_not(None),
            TrainingRun.workspace_id == self.workspace_id,
        ]
        if training_run_id is not None:
            filters.append(ModelArtifact.training_run_id == training_run_id)
        artifacts = await self.session.scalars(
            select(ModelArtifact)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(*filters)
            .order_by(ModelArtifact.created_at.desc(), ModelArtifact.id.desc())
            .offset(offset)
            .limit(limit)
        )
        total = await self.session.scalar(
            select(func.count())
            .select_from(ModelArtifact)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(*filters)
        )
        return list(artifacts.all()), int(total or 0)

    async def get(self, artifact_id: UUID) -> Optional[ModelArtifact]:
        return await self.session.scalar(
            select(ModelArtifact)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(
                ModelArtifact.id == artifact_id,
                ModelArtifact.finalized_at.is_not(None),
                TrainingRun.workspace_id == self.workspace_id,
            )
        )

    async def get_by_run(self, training_run_id: UUID) -> Optional[ModelArtifact]:
        return await self.session.scalar(
            select(ModelArtifact)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(
                ModelArtifact.training_run_id == training_run_id,
                ModelArtifact.finalized_at.is_not(None),
                TrainingRun.workspace_id == self.workspace_id,
            )
        )

    async def list_evaluations(
        self,
        artifact_id: UUID,
    ) -> list[ArtifactEvaluation]:
        partition_order = case(
            (ArtifactEvaluation.partition == "train", 0),
            (ArtifactEvaluation.partition == "validation", 1),
            else_=2,
        )
        rows = await self.session.scalars(
            select(ArtifactEvaluation)
            .join(ModelArtifact, ModelArtifact.id == ArtifactEvaluation.model_artifact_id)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(
                ArtifactEvaluation.model_artifact_id == artifact_id,
                TrainingRun.workspace_id == self.workspace_id,
            )
            .order_by(partition_order, ArtifactEvaluation.id)
        )
        return list(rows.all())

    async def list_predictions(
        self,
        artifact_id: UUID,
        *,
        partition: ArtifactPartition | None,
        limit: int,
        offset: int,
    ) -> tuple[list[PredictionReadRow], int]:
        """Join scores to immutable token identity without copying feature rows."""

        filters = [
            ModelPrediction.model_artifact_id == artifact_id,
            TrainingRun.workspace_id == self.workspace_id,
        ]
        if partition is not None:
            filters.append(ModelPrediction.partition == partition)
        joined = (
            select(ModelPrediction, TrainingDatasetRow)
            .join(
                TrainingDatasetRow,
                (TrainingDatasetRow.id == ModelPrediction.training_dataset_row_id)
                & (TrainingDatasetRow.training_dataset_id == ModelPrediction.training_dataset_id),
            )
            .join(ModelArtifact, ModelArtifact.id == ModelPrediction.model_artifact_id)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(*filters)
        )
        rows = (
            await self.session.execute(
                joined.order_by(
                    TrainingDatasetRow.launch_observed_at,
                    TrainingDatasetRow.mint,
                    ModelPrediction.id,
                )
                .offset(offset)
                .limit(limit)
            )
        ).all()
        total = await self.session.scalar(
            select(func.count())
            .select_from(ModelPrediction)
            .join(ModelArtifact, ModelArtifact.id == ModelPrediction.model_artifact_id)
            .join(TrainingRun, TrainingRun.id == ModelArtifact.training_run_id)
            .where(*filters)
        )
        return (
            [PredictionReadRow(prediction=row[0], dataset_row=row[1]) for row in rows],
            int(total or 0),
        )
