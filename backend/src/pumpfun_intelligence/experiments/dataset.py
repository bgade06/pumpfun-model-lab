"""Build immutable fixed-horizon datasets from a frozen raw-event prefix."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from math import floor
from typing import Any, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import TokenEvent, TrainingRun
from pumpfun_intelligence.events import EventType, deduplicate_events
from pumpfun_intelligence.experiments.fingerprint import fingerprint_json
from pumpfun_intelligence.experiments.schemas import ExperimentSpec
from pumpfun_intelligence.feature_engine import build_feature_payload
from pumpfun_intelligence.ingestion.coverage import (
    PUMPPORTAL_LIFECYCLE_STREAM,
    PUMPPORTAL_SOURCE,
)
from pumpfun_intelligence.token_state import aggregate_trades

# Bump these identities whenever persisted row or construction semantics change.
DATASET_SCHEMA_VERSION = "training_dataset_v1"
DATASET_BUILDER_VERSION = "causal_builder_v1"
PARTITION_VERSION = "chronological_v1"


@dataclass(frozen=True)
class LaunchSource:
    id: int
    mint: str
    provider_launched_at: datetime | None
    observed_at: datetime
    creator_wallet: str | None
    name: str | None
    symbol: str | None
    metadata_uri: str | None
    initial_market_cap_sol: Decimal | None


@dataclass(frozen=True)
class MigrationSource:
    event: TokenEvent
    effective_at: datetime


@dataclass(frozen=True)
class CoverageSource:
    connected_at: datetime
    covered_until: datetime


@dataclass(frozen=True)
class PreparedDatasetRow:
    mint: str
    launch_event_id: int
    migration_event_id: int | None
    provider_launched_at: datetime | None
    launch_observed_at: datetime
    observation_at: datetime
    label_cutoff_at: datetime
    migrated_at: datetime | None
    migration_received_at: datetime | None
    feature_values: dict[str, Any]
    missing_feature_keys: list[str]
    feature_event_ids: list[int]
    data_completeness: Decimal
    fixed_label: bool | None
    label_source: str | None
    disposition: str
    partition: str | None
    exclusion_codes: list[str]
    exclusion_details: dict[str, Any]
    row_hash: str


@dataclass(frozen=True)
class PreparedDataset:
    dataset_schema_version: str
    builder_version: str
    partition_version: str
    spec_hash: str
    source_event_id_cutoff: int
    source_watermark_received_at: datetime | None
    source_coverage_manifest: list[dict[str, Any]]
    data_cutoff_at: datetime
    training_start: datetime
    training_end: datetime
    observation_horizon_seconds: int
    label_horizon_seconds: int
    feature_catalog_version: str
    feature_schema_version: str
    selected_feature_keys: list[str]
    candidate_count: int
    included_count: int
    excluded_count: int
    positive_count: int
    negative_count: int
    train_count: int
    validation_count: int
    test_count: int
    exclusion_summary: dict[str, int]
    partition_summary: dict[str, Any]
    baseline_summary: dict[str, Any]
    fingerprint: str
    rows: list[PreparedDatasetRow]

    def run_summary(self) -> dict[str, Any]:
        return {
            "dataset_fingerprint": self.fingerprint,
            "candidate_count": self.candidate_count,
            "included_count": self.included_count,
            "excluded_count": self.excluded_count,
            "positive_count": self.positive_count,
            "negative_count": self.negative_count,
            "partitions": self.partition_summary,
            "exclusions": self.exclusion_summary,
        }


def _effective_at(event: TokenEvent) -> datetime:
    return event.event_timestamp or event.received_at


def _coverage_contains(
    intervals: list[CoverageSource],
    *,
    start: datetime,
    end: datetime,
) -> bool:
    cursor = start
    for interval in sorted(intervals, key=lambda item: item.connected_at):
        if interval.connected_at > cursor:
            break
        if interval.covered_until > cursor:
            cursor = interval.covered_until
        if cursor >= end:
            return True
    return cursor >= end


def _parse_coverage_manifest(run: TrainingRun) -> list[CoverageSource]:
    intervals = []
    for item in run.source_coverage_manifest:
        if (
            item.get("source") != PUMPPORTAL_SOURCE
            or item.get("stream") != PUMPPORTAL_LIFECYCLE_STREAM
        ):
            continue
        intervals.append(
            CoverageSource(
                connected_at=datetime.fromisoformat(item["connected_at"]),
                covered_until=datetime.fromisoformat(item["covered_until"]),
            )
        )
    return intervals


def _row_identity(row: PreparedDatasetRow) -> dict[str, Any]:
    return {
        "mint": row.mint,
        "launch_event_id": row.launch_event_id,
        "migration_event_id": row.migration_event_id,
        "provider_launched_at": row.provider_launched_at,
        "launch_observed_at": row.launch_observed_at,
        "observation_at": row.observation_at,
        "label_cutoff_at": row.label_cutoff_at,
        "migrated_at": row.migrated_at,
        "migration_received_at": row.migration_received_at,
        "feature_values": row.feature_values,
        "missing_feature_keys": row.missing_feature_keys,
        "feature_event_ids": row.feature_event_ids,
        "data_completeness": row.data_completeness,
        "fixed_label": row.fixed_label,
        "label_source": row.label_source,
        "disposition": row.disposition,
        "partition": row.partition,
        "exclusion_codes": row.exclusion_codes,
        "exclusion_details": row.exclusion_details,
    }


def _partition_rows(
    rows: list[PreparedDatasetRow],
    *,
    validation_fraction: float,
    test_fraction: float,
) -> list[PreparedDatasetRow]:
    included = sorted(
        (row for row in rows if row.disposition == "included"),
        key=lambda row: (row.launch_observed_at, row.mint),
    )
    train_end = floor(len(included) * (1 - validation_fraction - test_fraction))
    validation_end = floor(len(included) * (1 - test_fraction))
    partitions: dict[str, str] = {}
    for index, row in enumerate(included):
        if index < train_end:
            partitions[row.mint] = "train"
        elif index < validation_end:
            partitions[row.mint] = "validation"
        else:
            partitions[row.mint] = "test"

    finalized = []
    for row in rows:
        partition = partitions.get(row.mint)
        updated = replace(row, partition=partition)
        finalized.append(replace(updated, row_hash=fingerprint_json(_row_identity(updated))))
    return sorted(finalized, key=lambda row: (row.launch_observed_at, row.mint))


def _partition_and_baseline_summary(
    rows: list[PreparedDatasetRow],
) -> tuple[dict[str, Any], dict[str, Any]]:
    included = [row for row in rows if row.disposition == "included"]
    train = [row for row in included if row.partition == "train"]
    train_positives = sum(row.fixed_label is True for row in train)
    majority_label = 1 if train and train_positives / len(train) > 0.5 else 0
    partitions: dict[str, Any] = {}
    baselines: dict[str, Any] = {
        "training_positive_rate": (round(train_positives / len(train), 6) if train else None),
        "majority_label": majority_label if train else None,
        "partitions": {},
    }
    for partition in ("train", "validation", "test"):
        partition_rows = [row for row in included if row.partition == partition]
        positives = sum(row.fixed_label is True for row in partition_rows)
        partitions[partition] = {
            "rows": len(partition_rows),
            "positives": positives,
            "negatives": len(partition_rows) - positives,
            "positive_rate": (
                round(positives / len(partition_rows), 6) if partition_rows else None
            ),
        }
        correct = sum(int(bool(row.fixed_label)) == majority_label for row in partition_rows)
        baselines["partitions"][partition] = {
            "rows": len(partition_rows),
            "majority_accuracy": (
                round(correct / len(partition_rows), 6) if partition_rows and train else None
            ),
        }
    return partitions, baselines


def assemble_dataset(
    *,
    run: TrainingRun,
    spec: ExperimentSpec,
    launches: list[LaunchSource],
    migrations_by_mint: dict[str, list[MigrationSource]],
    trades_by_mint: dict[str, list[TokenEvent]],
    coverage_intervals: list[CoverageSource],
) -> PreparedDataset:
    """Apply causal cutoffs, exclusions, labels, and chronological partitions."""

    launches_by_creator: dict[str, list[LaunchSource]] = defaultdict(list)
    for launch in launches:
        if launch.creator_wallet:
            launches_by_creator[launch.creator_wallet].append(launch)

    candidates = [
        launch
        for launch in launches
        if spec.dataset.training_start <= launch.observed_at < spec.dataset.training_end
    ]
    rows: list[PreparedDatasetRow] = []
    for launch in sorted(candidates, key=lambda item: (item.observed_at, item.mint)):
        observation_at = launch.observed_at + timedelta(
            seconds=spec.dataset.observation_horizon_seconds
        )
        label_cutoff_at = launch.observed_at + timedelta(
            seconds=spec.dataset.target.horizon_seconds
        )
        token_trades = deduplicate_events(
            event
            for event in trades_by_mint.get(launch.mint, [])
            if event.received_at <= observation_at and _effective_at(event) <= observation_at
        )
        trade_state = aggregate_trades(
            token_trades,
            creator_wallet=launch.creator_wallet,
            initial_market_cap_sol=launch.initial_market_cap_sol,
            as_of=observation_at,
            available_at=observation_at,
        )

        prior_launches = []
        if launch.creator_wallet:
            prior_launches = [
                prior
                for prior in launches_by_creator[launch.creator_wallet]
                if prior.observed_at < launch.observed_at
            ]
        prior_graduates = 0
        for prior in prior_launches:
            if any(
                migration.effective_at <= observation_at
                and migration.event.received_at <= observation_at
                for migration in migrations_by_mint.get(prior.mint, [])
            ):
                prior_graduates += 1

        payload = build_feature_payload(
            launch,  # LaunchSource implements the feature subject structurally.
            creator_prior_launches=len(prior_launches),
            creator_prior_graduates=prior_graduates,
            generation_mode="training_dataset",
            trade_state=trade_state,
        )
        selected_values = {key: payload.get(key) for key in spec.features}
        missing_keys = sorted(key for key, value in selected_values.items() if value is None)
        completeness = Decimal(str(payload["data_completeness"]))

        migrations = sorted(
            migrations_by_mint.get(launch.mint, []),
            key=lambda item: (item.effective_at, item.event.received_at, item.event.id),
        )
        first_migration = migrations[0] if migrations else None
        fixed_label: bool | None = None
        label_source: str | None = None
        exclusion_codes: list[str] = []
        exclusion_details: dict[str, Any] = {}
        if label_cutoff_at > run.data_cutoff_at:
            exclusion_codes.append("immature_label")
        elif first_migration and first_migration.effective_at <= observation_at:
            fixed_label = True
            label_source = "migration_event"
            exclusion_codes.append("outcome_before_prediction")
        elif first_migration and first_migration.effective_at <= label_cutoff_at:
            fixed_label = True
            label_source = "migration_event"
        elif first_migration:
            fixed_label = False
            label_source = "later_migration"
        elif _coverage_contains(
            coverage_intervals,
            start=launch.observed_at,
            end=label_cutoff_at,
        ):
            fixed_label = False
            label_source = "provider_coverage"
        else:
            exclusion_codes.append("provider_gap")
            exclusion_details["required_coverage"] = {
                "start": launch.observed_at,
                "end": label_cutoff_at,
            }

        if completeness < Decimal(str(spec.dataset.minimum_completeness)):
            exclusion_codes.append("below_completeness")
            exclusion_details["completeness"] = {
                "actual": completeness,
                "required": spec.dataset.minimum_completeness,
            }

        disposition = "excluded" if exclusion_codes else "included"
        migration_event = first_migration.event if first_migration else None
        rows.append(
            PreparedDatasetRow(
                mint=launch.mint,
                launch_event_id=launch.id,
                migration_event_id=migration_event.id if migration_event else None,
                provider_launched_at=launch.provider_launched_at,
                launch_observed_at=launch.observed_at,
                observation_at=observation_at,
                label_cutoff_at=label_cutoff_at,
                migrated_at=first_migration.effective_at if first_migration else None,
                migration_received_at=(migration_event.received_at if migration_event else None),
                feature_values=selected_values,
                missing_feature_keys=missing_keys,
                feature_event_ids=sorted(event.id for event in token_trades),
                data_completeness=completeness,
                fixed_label=fixed_label,
                label_source=label_source,
                disposition=disposition,
                partition=None,
                exclusion_codes=exclusion_codes,
                exclusion_details=exclusion_details,
                row_hash="",
            )
        )

    rows = _partition_rows(
        rows,
        validation_fraction=spec.evaluation.validation_fraction,
        test_fraction=spec.evaluation.test_fraction,
    )
    included = [row for row in rows if row.disposition == "included"]
    exclusion_summary = dict(
        sorted(Counter(code for row in rows for code in row.exclusion_codes).items())
    )
    partition_summary, baseline_summary = _partition_and_baseline_summary(rows)
    manifest = {
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "builder_version": DATASET_BUILDER_VERSION,
        "partition_version": PARTITION_VERSION,
        "spec_hash": run.spec_hash,
        "source_event_id_cutoff": run.source_event_id_cutoff,
        "source_watermark_received_at": run.source_watermark_received_at,
        "source_coverage_manifest": run.source_coverage_manifest,
        "data_cutoff_at": run.data_cutoff_at,
        "training_start": spec.dataset.training_start,
        "training_end": spec.dataset.training_end,
        "observation_horizon_seconds": spec.dataset.observation_horizon_seconds,
        "label_horizon_seconds": spec.dataset.target.horizon_seconds,
        "feature_catalog_version": spec.feature_catalog_version,
        "feature_schema_version": spec.feature_schema_version,
        "selected_feature_keys": spec.features,
        "evaluation": spec.evaluation.model_dump(mode="json"),
        "row_hashes": [row.row_hash for row in rows],
    }
    return PreparedDataset(
        dataset_schema_version=DATASET_SCHEMA_VERSION,
        builder_version=DATASET_BUILDER_VERSION,
        partition_version=PARTITION_VERSION,
        spec_hash=run.spec_hash,
        source_event_id_cutoff=run.source_event_id_cutoff,
        source_watermark_received_at=run.source_watermark_received_at,
        source_coverage_manifest=run.source_coverage_manifest,
        data_cutoff_at=run.data_cutoff_at,
        training_start=spec.dataset.training_start,
        training_end=spec.dataset.training_end,
        observation_horizon_seconds=spec.dataset.observation_horizon_seconds,
        label_horizon_seconds=spec.dataset.target.horizon_seconds,
        feature_catalog_version=spec.feature_catalog_version,
        feature_schema_version=spec.feature_schema_version,
        selected_feature_keys=list(spec.features),
        candidate_count=len(rows),
        included_count=len(included),
        excluded_count=len(rows) - len(included),
        positive_count=sum(row.fixed_label is True for row in included),
        negative_count=sum(row.fixed_label is False for row in included),
        train_count=partition_summary["train"]["rows"],
        validation_count=partition_summary["validation"]["rows"],
        test_count=partition_summary["test"]["rows"],
        exclusion_summary=exclusion_summary,
        partition_summary=partition_summary,
        baseline_summary=baseline_summary,
        fingerprint=fingerprint_json(manifest),
        rows=rows,
    )


class DatasetBuilder:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def prepare(self, run: TrainingRun) -> PreparedDataset:
        spec = ExperimentSpec.model_validate(run.normalized_spec)
        launches = await self._load_launches(run)
        candidates = [
            launch
            for launch in launches
            if spec.dataset.training_start <= launch.observed_at < spec.dataset.training_end
        ]
        relevant_mints = {launch.mint for launch in candidates}
        candidate_creators = {
            launch.creator_wallet for launch in candidates if launch.creator_wallet
        }
        relevant_mints.update(
            launch.mint
            for launch in launches
            if launch.creator_wallet in candidate_creators
            and launch.observed_at < spec.dataset.training_end
        )
        migrations = await self._load_events(
            run,
            event_type=EventType.MIGRATION,
            mints=relevant_mints,
        )
        migrations_by_mint: dict[str, list[MigrationSource]] = defaultdict(list)
        for event in deduplicate_events(migrations):
            if event.mint:
                migrations_by_mint[event.mint].append(
                    MigrationSource(event=event, effective_at=_effective_at(event))
                )

        trades = await self._load_events(
            run,
            event_type=EventType.TRADE,
            mints={launch.mint for launch in candidates},
            received_before=max(
                (
                    launch.observed_at + timedelta(seconds=spec.dataset.observation_horizon_seconds)
                    for launch in candidates
                ),
                default=None,
            ),
        )
        trades_by_mint: dict[str, list[TokenEvent]] = defaultdict(list)
        for event in deduplicate_events(trades):
            if event.mint:
                trades_by_mint[event.mint].append(event)

        return assemble_dataset(
            run=run,
            spec=spec,
            launches=launches,
            migrations_by_mint=migrations_by_mint,
            trades_by_mint=trades_by_mint,
            coverage_intervals=_parse_coverage_manifest(run),
        )

    async def _load_launches(self, run: TrainingRun) -> list[LaunchSource]:
        statement = (
            select(TokenEvent)
            .where(
                TokenEvent.id <= run.source_event_id_cutoff,
                TokenEvent.received_at <= run.data_cutoff_at,
                TokenEvent.event_type == EventType.NEW_TOKEN.value,
                TokenEvent.mint.is_not(None),
            )
            .order_by(TokenEvent.mint, TokenEvent.received_at, TokenEvent.id)
            .distinct(TokenEvent.mint)
        )
        events = (await self.session.scalars(statement)).all()
        return [
            LaunchSource(
                id=event.id,
                mint=event.mint,
                provider_launched_at=event.event_timestamp,
                observed_at=event.received_at,
                creator_wallet=event.creator_wallet,
                name=event.token_name,
                symbol=event.token_symbol,
                metadata_uri=event.metadata_uri,
                initial_market_cap_sol=event.market_cap_sol,
            )
            for event in events
            if event.mint
        ]

    async def _load_events(
        self,
        run: TrainingRun,
        *,
        event_type: EventType,
        mints: set[str],
        received_before: Optional[datetime] = None,
    ) -> list[TokenEvent]:
        if not mints:
            return []
        events: list[TokenEvent] = []
        mint_list = sorted(mints)
        for start in range(0, len(mint_list), 10_000):
            filters = [
                TokenEvent.id <= run.source_event_id_cutoff,
                TokenEvent.received_at <= run.data_cutoff_at,
                TokenEvent.event_type == event_type.value,
                TokenEvent.mint.in_(mint_list[start : start + 10_000]),
            ]
            if received_before is not None:
                filters.extend(
                    [
                        TokenEvent.received_at <= received_before,
                        or_(
                            TokenEvent.event_timestamp.is_(None),
                            TokenEvent.event_timestamp <= received_before,
                        ),
                    ]
                )
            statement = select(TokenEvent).where(and_(*filters)).order_by(TokenEvent.id)
            events.extend((await self.session.scalars(statement)).all())
        return events
