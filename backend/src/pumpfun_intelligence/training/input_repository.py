"""Load a frozen database dataset into the pure training contract."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import (
    TrainingDataset,
    TrainingDatasetRow,
    TrainingRun,
)
from pumpfun_intelligence.feature_catalog import (
    FEATURE_CATALOG_VERSION,
    FEATURE_SCHEMA_VERSION,
    FEATURES_BY_KEY,
)
from pumpfun_intelligence.training.contracts import (
    FeatureInput,
    FinalizedTrainingDataset,
    LogisticTrainingConfig,
    TrainingContractError,
    TrainingInputRow,
)


@dataclass(frozen=True)
class TrainingMaterial:
    run: TrainingRun
    dataset: TrainingDataset
    input_dataset: FinalizedTrainingDataset
    config: LogisticTrainingConfig


class TrainingInputRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def load(self, run_id: UUID) -> TrainingMaterial:
        """Load only finalized, included rows in stable chronological order."""

        run = await self.session.get(TrainingRun, run_id)
        dataset = await self.session.scalar(
            select(TrainingDataset).where(
                TrainingDataset.training_run_id == run_id,
                TrainingDataset.finalized_at.is_not(None),
            )
        )
        if run is None or dataset is None:
            raise TrainingContractError("the run has no finalized training dataset")
        if dataset.spec_hash != run.spec_hash:
            raise TrainingContractError("dataset and training-run specifications differ")
        if (
            dataset.feature_catalog_version != FEATURE_CATALOG_VERSION
            or dataset.feature_schema_version != FEATURE_SCHEMA_VERSION
        ):
            raise TrainingContractError("the dataset feature contract is not executable")

        try:
            definitions = tuple(FEATURES_BY_KEY[key] for key in dataset.selected_feature_keys)
        except KeyError as exc:
            raise TrainingContractError("the dataset references an unavailable feature") from exc
        feature_schema = tuple(
            FeatureInput(
                key=definition.key,
                value_type=definition.value_type,
                nullable=definition.nullable,
            )
            for definition in definitions
        )
        rows = (
            await self.session.scalars(
                select(TrainingDatasetRow)
                .where(
                    TrainingDatasetRow.training_dataset_id == dataset.id,
                    TrainingDatasetRow.disposition == "included",
                )
                .order_by(
                    TrainingDatasetRow.launch_observed_at,
                    TrainingDatasetRow.mint,
                    TrainingDatasetRow.id,
                )
            )
        ).all()
        if len(rows) != dataset.included_count:
            raise TrainingContractError("finalized dataset row count does not match its summary")

        input_rows = tuple(
            TrainingInputRow(
                dataset_row_id=row.id,
                row_hash=row.row_hash,
                mint=row.mint,
                launch_observed_at=row.launch_observed_at,
                partition=row.partition,
                fixed_label=row.fixed_label,
                feature_values=row.feature_values,
            )
            for row in rows
        )
        model_spec = run.normalized_spec["model"]
        evaluation_spec = run.normalized_spec["evaluation"]
        hyperparameters = model_spec["hyperparameters"]
        config = LogisticTrainingConfig(
            epochs=hyperparameters["epochs"],
            learning_rate=hyperparameters["learning_rate"],
            l2=hyperparameters["l2"],
            class_weighting=model_spec["class_weighting"],
            decision_threshold=evaluation_spec["decision_threshold"],
            random_seed=model_spec["random_seed"],
            missing_value_strategy=model_spec["missing_value_strategy"],
            calibration=model_spec["calibration"],
        )
        return TrainingMaterial(
            run=run,
            dataset=dataset,
            input_dataset=FinalizedTrainingDataset(
                dataset_id=str(dataset.id),
                fingerprint=dataset.fingerprint,
                dataset_schema_version=dataset.dataset_schema_version,
                feature_catalog_version=dataset.feature_catalog_version,
                feature_schema_version=dataset.feature_schema_version,
                selected_feature_keys=tuple(dataset.selected_feature_keys),
                feature_schema=feature_schema,
                finalized_at=dataset.finalized_at,
                rows=input_rows,
            ),
            config=config,
        )
