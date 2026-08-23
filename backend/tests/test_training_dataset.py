from datetime import datetime, timedelta, timezone
from decimal import Decimal

from pumpfun_intelligence.db.models import TokenEvent, TrainingRun
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.experiments.dataset import (
    CoverageSource,
    LaunchSource,
    MigrationSource,
    assemble_dataset,
)
from pumpfun_intelligence.experiments.schemas import ExperimentSpec

BASE = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)


def _spec(
    *,
    training_start: datetime = BASE,
    training_end: datetime = BASE + timedelta(hours=1),
    minimum_completeness: float = 0,
    validation_fraction: float = 0.2,
    test_fraction: float = 0.2,
) -> ExperimentSpec:
    return ExperimentSpec.model_validate(
        {
            "name": "causal dataset test",
            "dataset": {
                "training_start": training_start,
                "training_end": training_end,
                "observation_horizon_seconds": 60,
                "target": {
                    "type": "graduated_within",
                    "horizon_seconds": 300,
                },
                "minimum_completeness": minimum_completeness,
            },
            "features": ["trade_count", "sol_volume", "data_completeness"],
            "evaluation": {
                "split": "chronological",
                "validation_fraction": validation_fraction,
                "test_fraction": test_fraction,
                "decision_threshold": 0.5,
            },
        }
    )


def _run(spec: ExperimentSpec, *, data_cutoff_at: datetime) -> TrainingRun:
    return TrainingRun(
        normalized_spec=spec.model_dump(mode="json"),
        spec_hash="a" * 64,
        spec_version=spec.schema_version,
        feature_catalog_version=spec.feature_catalog_version,
        feature_schema_version=spec.feature_schema_version,
        data_cutoff_at=data_cutoff_at,
        source_event_id_cutoff=10_000,
        source_watermark_received_at=data_cutoff_at,
        source_coverage_manifest=[],
    )


def _launch(mint: str, observed_at: datetime, *, event_id: int) -> LaunchSource:
    return LaunchSource(
        id=event_id,
        mint=mint,
        provider_launched_at=observed_at - timedelta(seconds=1),
        observed_at=observed_at,
        creator_wallet=f"creator-{mint}",
        name=f"Token {mint}",
        symbol=mint.upper(),
        metadata_uri=f"https://metadata.test/{mint}",
        initial_market_cap_sol=Decimal("30"),
    )


def _trade(
    event_id: int,
    mint: str,
    *,
    effective_at: datetime | None,
    received_at: datetime,
    sol_amount: str = "1",
) -> TokenEvent:
    return TokenEvent(
        id=event_id,
        mint=mint,
        event_type=EventType.TRADE.value,
        wallet=f"wallet-{event_id}",
        side="buy",
        token_amount=Decimal("10"),
        sol_amount=Decimal(sol_amount),
        market_cap_sol=Decimal("40"),
        bonding_curve_progress=Decimal("0.2"),
        tx_signature=f"trade-{event_id}",
        source="pumpportal",
        event_timestamp=effective_at,
        received_at=received_at,
        raw_payload={"event_id": event_id},
    )


def _migration(mint: str, *, event_id: int, effective_at: datetime) -> MigrationSource:
    return MigrationSource(
        event=TokenEvent(
            id=event_id,
            mint=mint,
            event_type=EventType.MIGRATION.value,
            tx_signature=f"migration-{event_id}",
            source="pumpportal",
            event_timestamp=effective_at,
            received_at=effective_at + timedelta(seconds=1),
            raw_payload={"event_id": event_id},
        ),
        effective_at=effective_at,
    )


def _coverage(start: datetime, end: datetime) -> CoverageSource:
    return CoverageSource(connected_at=start, covered_until=end)


def _assemble(
    *,
    spec: ExperimentSpec,
    launches: list[LaunchSource],
    migrations: dict[str, list[MigrationSource]],
    trades: dict[str, list[TokenEvent]] | None = None,
    coverage: list[CoverageSource] | None = None,
    data_cutoff_at: datetime | None = None,
):
    return assemble_dataset(
        run=_run(spec, data_cutoff_at=data_cutoff_at or BASE + timedelta(hours=2)),
        spec=spec,
        launches=launches,
        migrations_by_mint=migrations,
        trades_by_mint=trades or {},
        coverage_intervals=coverage or [],
    )


def test_features_require_both_effective_and_receipt_time_by_observation_cutoff() -> None:
    spec = _spec()
    launch = _launch("causal", BASE, event_id=10)
    trades = [
        _trade(
            1,
            launch.mint,
            effective_at=BASE + timedelta(seconds=10),
            received_at=BASE + timedelta(seconds=20),
        ),
        _trade(
            2,
            launch.mint,
            effective_at=BASE + timedelta(seconds=20),
            received_at=BASE + timedelta(seconds=61),
        ),
        _trade(
            3,
            launch.mint,
            effective_at=BASE + timedelta(seconds=61),
            received_at=BASE + timedelta(seconds=20),
        ),
        _trade(4, launch.mint, effective_at=None, received_at=BASE + timedelta(seconds=40)),
        _trade(
            5,
            launch.mint,
            effective_at=BASE + timedelta(seconds=60),
            received_at=BASE + timedelta(seconds=60),
        ),
    ]

    dataset = _assemble(
        spec=spec,
        launches=[launch],
        migrations={
            launch.mint: [
                _migration(launch.mint, event_id=100, effective_at=BASE + timedelta(seconds=120))
            ]
        },
        trades={launch.mint: trades},
    )

    row = dataset.rows[0]
    assert row.observation_at == BASE + timedelta(seconds=60)
    assert row.feature_event_ids == [1, 4, 5]
    assert row.feature_values["trade_count"] == 3
    assert row.feature_values["sol_volume"] == 3.0


def test_fixed_horizons_exclude_fast_outcomes_and_label_later_migrations_negative() -> None:
    spec = _spec()
    launches = [
        _launch("fast", BASE, event_id=1),
        _launch("positive", BASE + timedelta(seconds=400), event_id=2),
        _launch("later", BASE + timedelta(seconds=800), event_id=3),
    ]
    migrations = {
        "fast": [_migration("fast", event_id=101, effective_at=BASE + timedelta(seconds=30))],
        "positive": [
            _migration("positive", event_id=102, effective_at=BASE + timedelta(seconds=699))
        ],
        "later": [_migration("later", event_id=103, effective_at=BASE + timedelta(seconds=1101))],
    }

    dataset = _assemble(
        spec=spec,
        launches=launches,
        migrations=migrations,
        data_cutoff_at=BASE + timedelta(seconds=1300),
    )
    rows = {row.mint: row for row in dataset.rows}

    assert rows["fast"].observation_at == BASE + timedelta(seconds=60)
    assert rows["fast"].label_cutoff_at == BASE + timedelta(seconds=300)
    assert rows["fast"].exclusion_codes == ["outcome_before_prediction"]
    assert rows["positive"].fixed_label is True
    assert rows["positive"].label_source == "migration_event"
    assert rows["later"].fixed_label is False
    assert rows["later"].label_source == "later_migration"


def test_negative_labels_require_frozen_provider_coverage_without_a_later_migration() -> None:
    spec = _spec(training_end=BASE + timedelta(seconds=1200))
    covered = _launch("covered", BASE, event_id=1)
    gap = _launch("gap", BASE + timedelta(seconds=600), event_id=2)

    dataset = _assemble(
        spec=spec,
        launches=[covered, gap],
        migrations={},
        coverage=[_coverage(BASE - timedelta(seconds=1), BASE + timedelta(seconds=300))],
        data_cutoff_at=BASE + timedelta(seconds=1000),
    )
    rows = {row.mint: row for row in dataset.rows}

    assert rows["covered"].disposition == "included"
    assert rows["covered"].fixed_label is False
    assert rows["covered"].label_source == "provider_coverage"
    assert rows["gap"].disposition == "excluded"
    assert rows["gap"].exclusion_codes == ["provider_gap"]


def test_minimum_completeness_excludes_sparse_rows() -> None:
    spec = _spec(minimum_completeness=0.8)
    sparse = _launch("sparse", BASE, event_id=1)
    complete = _launch("complete", BASE + timedelta(seconds=400), event_id=2)
    migrations = {
        "sparse": [_migration("sparse", event_id=101, effective_at=BASE + timedelta(seconds=120))],
        "complete": [
            _migration("complete", event_id=102, effective_at=BASE + timedelta(seconds=520))
        ],
    }

    dataset = _assemble(
        spec=spec,
        launches=[sparse, complete],
        migrations=migrations,
        trades={
            "complete": [
                _trade(
                    201,
                    "complete",
                    effective_at=BASE + timedelta(seconds=410),
                    received_at=BASE + timedelta(seconds=411),
                )
            ]
        },
    )
    rows = {row.mint: row for row in dataset.rows}

    assert rows["sparse"].data_completeness == Decimal("0.25")
    assert rows["sparse"].exclusion_codes == ["below_completeness"]
    assert rows["complete"].data_completeness == Decimal("1.0")
    assert rows["complete"].disposition == "included"


def test_partitions_are_chronological_and_baseline_uses_training_majority() -> None:
    spec = _spec(training_end=BASE + timedelta(seconds=100))
    labels = [True, True, True, True, False, False, True, False, False, False]
    launches = [
        _launch(f"mint-{index}", BASE + timedelta(seconds=index * 10), event_id=index + 1)
        for index in range(10)
    ]
    migrations = {
        launch.mint: [
            _migration(
                launch.mint,
                event_id=100 + index,
                effective_at=launch.observed_at + timedelta(seconds=120 if labels[index] else 301),
            )
        ]
        for index, launch in enumerate(launches)
    }

    dataset = _assemble(
        spec=spec,
        launches=list(reversed(launches)),
        migrations=migrations,
        data_cutoff_at=BASE + timedelta(seconds=500),
    )

    assert [row.mint for row in dataset.rows] == [launch.mint for launch in launches]
    assert [row.partition for row in dataset.rows] == [
        "train",
        "train",
        "train",
        "train",
        "train",
        "train",
        "validation",
        "validation",
        "test",
        "test",
    ]
    assert dataset.partition_summary["train"] == {
        "rows": 6,
        "positives": 4,
        "negatives": 2,
        "positive_rate": 0.666667,
    }
    assert dataset.baseline_summary["majority_label"] == 1
    assert dataset.baseline_summary["partitions"]["validation"]["majority_accuracy"] == 0.5
    assert dataset.baseline_summary["partitions"]["test"]["majority_accuracy"] == 0.0


def test_dataset_fingerprint_is_input_order_stable_and_content_sensitive() -> None:
    spec = _spec(training_end=BASE + timedelta(seconds=100))
    launches = [
        _launch("first", BASE, event_id=10),
        _launch("second", BASE + timedelta(seconds=10), event_id=20),
    ]
    migrations = {
        "first": [_migration("first", event_id=101, effective_at=BASE + timedelta(seconds=120))],
        "second": [_migration("second", event_id=102, effective_at=BASE + timedelta(seconds=311))],
    }
    trades = {
        "first": [
            _trade(
                1,
                "first",
                effective_at=BASE + timedelta(seconds=10),
                received_at=BASE + timedelta(seconds=11),
            ),
            _trade(
                2,
                "first",
                effective_at=BASE + timedelta(seconds=20),
                received_at=BASE + timedelta(seconds=21),
            ),
        ]
    }

    original = _assemble(
        spec=spec,
        launches=launches,
        migrations=migrations,
        trades=trades,
    )
    reordered = _assemble(
        spec=spec,
        launches=list(reversed(launches)),
        migrations={key: list(reversed(value)) for key, value in reversed(migrations.items())},
        trades={"first": list(reversed(trades["first"]))},
    )
    changed = _assemble(
        spec=spec,
        launches=launches,
        migrations=migrations,
        trades={
            "first": [
                trades["first"][0],
                _trade(
                    2,
                    "first",
                    effective_at=BASE + timedelta(seconds=20),
                    received_at=BASE + timedelta(seconds=21),
                    sol_amount="2",
                ),
            ]
        },
    )

    assert reordered.fingerprint == original.fingerprint
    assert [row.row_hash for row in reordered.rows] == [row.row_hash for row in original.rows]
    assert changed.fingerprint != original.fingerprint
