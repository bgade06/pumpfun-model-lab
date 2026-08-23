"""Persistence for immutable training datasets and their candidate rows."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    TrainingDataset,
    TrainingDatasetRow,
    TrainingRun,
)
from pumpfun_intelligence.experiments.dataset import (
    PreparedDataset,
    PreparedDatasetRow,
)
from pumpfun_intelligence.experiments.fingerprint import canonicalize


class DatasetIdentityConflictError(Exception):
    """A run already owns a dataset with a different content fingerprint."""


@dataclass(frozen=True)
class DatasetPersistResult:
    dataset: TrainingDataset
    replayed: bool


class TrainingDatasetRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID | None = DEFAULT_WORKSPACE_ID,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id

    async def persist(
        self,
        prepared: PreparedDataset,
        training_run_id: UUID,
    ) -> DatasetPersistResult:
        """Insert a complete snapshot once, or return an identical prior build."""

        dataset_id = uuid4()
        statement = (
            insert(TrainingDataset)
            .values(
                id=dataset_id,
                training_run_id=training_run_id,
                dataset_schema_version=prepared.dataset_schema_version,
                builder_version=prepared.builder_version,
                partition_version=prepared.partition_version,
                spec_hash=prepared.spec_hash,
                source_event_id_cutoff=prepared.source_event_id_cutoff,
                source_watermark_received_at=prepared.source_watermark_received_at,
                source_coverage_manifest=canonicalize(prepared.source_coverage_manifest),
                data_cutoff_at=prepared.data_cutoff_at,
                training_start=prepared.training_start,
                training_end=prepared.training_end,
                observation_horizon_seconds=prepared.observation_horizon_seconds,
                label_horizon_seconds=prepared.label_horizon_seconds,
                feature_catalog_version=prepared.feature_catalog_version,
                feature_schema_version=prepared.feature_schema_version,
                selected_feature_keys=list(prepared.selected_feature_keys),
                candidate_count=prepared.candidate_count,
                included_count=prepared.included_count,
                excluded_count=prepared.excluded_count,
                positive_count=prepared.positive_count,
                negative_count=prepared.negative_count,
                train_count=prepared.train_count,
                validation_count=prepared.validation_count,
                test_count=prepared.test_count,
                exclusion_summary=canonicalize(prepared.exclusion_summary),
                partition_summary=canonicalize(prepared.partition_summary),
                baseline_summary=canonicalize(prepared.baseline_summary),
                fingerprint=prepared.fingerprint,
            )
            .on_conflict_do_nothing(index_elements=[TrainingDataset.training_run_id])
            .returning(TrainingDataset)
        )
        created = (await self.session.execute(statement)).scalar_one_or_none()
        if created is not None:
            self.session.add_all(
                [self._row(dataset_id=created.id, row=row) for row in prepared.rows]
            )
            await self.session.flush()
            created.finalized_at = datetime.now(timezone.utc)
            await self.session.commit()
            await self.session.refresh(created)
            return DatasetPersistResult(dataset=created, replayed=False)

        existing = await self.get_by_run(training_run_id)
        if existing is None or existing.fingerprint != prepared.fingerprint:
            await self.session.rollback()
            raise DatasetIdentityConflictError(str(training_run_id))
        await self.session.commit()
        return DatasetPersistResult(dataset=existing, replayed=True)

    async def get_by_run(self, training_run_id: UUID) -> Optional[TrainingDataset]:
        statement = select(TrainingDataset).where(
            TrainingDataset.training_run_id == training_run_id,
            TrainingDataset.finalized_at.is_not(None),
        )
        if self.workspace_id is not None:
            statement = statement.join(
                TrainingRun,
                TrainingRun.id == TrainingDataset.training_run_id,
            ).where(TrainingRun.workspace_id == self.workspace_id)
        return await self.session.scalar(statement)

    async def list_rows(
        self,
        dataset_id: UUID,
        *,
        disposition: Optional[str] = None,
        partition: Optional[str] = None,
    ) -> list[TrainingDatasetRow]:
        """Return stable row order for training and diagnostics."""

        filters = [TrainingDatasetRow.training_dataset_id == dataset_id]
        if disposition is not None:
            filters.append(TrainingDatasetRow.disposition == disposition)
        if partition is not None:
            filters.append(TrainingDatasetRow.partition == partition)
        rows = await self.session.scalars(
            select(TrainingDatasetRow)
            .where(*filters)
            .order_by(
                TrainingDatasetRow.launch_observed_at,
                TrainingDatasetRow.mint,
            )
        )
        return list(rows.all())

    @staticmethod
    def _row(*, dataset_id: UUID, row: PreparedDatasetRow) -> TrainingDatasetRow:
        return TrainingDatasetRow(
            training_dataset_id=dataset_id,
            mint=row.mint,
            launch_event_id=row.launch_event_id,
            migration_event_id=row.migration_event_id,
            provider_launched_at=row.provider_launched_at,
            launch_observed_at=row.launch_observed_at,
            observation_at=row.observation_at,
            label_cutoff_at=row.label_cutoff_at,
            migrated_at=row.migrated_at,
            migration_received_at=row.migration_received_at,
            feature_values=canonicalize(row.feature_values),
            missing_feature_keys=list(row.missing_feature_keys),
            feature_event_ids=list(row.feature_event_ids),
            data_completeness=row.data_completeness,
            fixed_label=row.fixed_label,
            label_source=row.label_source,
            disposition=row.disposition,
            partition=row.partition,
            exclusion_codes=list(row.exclusion_codes),
            exclusion_details=canonicalize(row.exclusion_details),
            row_hash=row.row_hash,
        )
