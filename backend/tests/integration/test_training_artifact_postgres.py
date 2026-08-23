"""PostgreSQL acceptance checks for fenced, immutable model artifacts."""

import asyncio
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pumpfun_intelligence.db.models import (
    ArtifactEvaluation,
    ModelArtifact,
    ModelPrediction,
    TokenEvent,
    TrainingDataset,
    TrainingDatasetRow,
    TrainingRun,
)
from pumpfun_intelligence.experiments.domain import TrainingRunStage
from pumpfun_intelligence.experiments.fingerprint import fingerprint_json
from pumpfun_intelligence.experiments.repository import TrainingRunRepository
from pumpfun_intelligence.experiments.run_schemas import TrainingRunCreateRequest
from pumpfun_intelligence.experiments.service import (
    TrainingRunLeaseLostError,
    TrainingRunService,
)
from pumpfun_intelligence.training.artifact_store import ArtifactWriteService
from pumpfun_intelligence.training.contracts import TrainingContractError
from pumpfun_intelligence.training.input_repository import TrainingInputRepository
from pumpfun_intelligence.training.logistic import LogisticModel
from pumpfun_intelligence.training.registry import trainer_for
from pumpfun_intelligence.workers.repository import TrainingRunLeaseRepository

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for PostgreSQL integration tests",
)

COHORT_START = datetime(2026, 7, 15, tzinfo=timezone.utc)
DATA_CUTOFF = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
FEATURE_KEYS = ["creator_sold", "trade_count"]


def _request() -> TrainingRunCreateRequest:
    return TrainingRunCreateRequest.model_validate(
        {
            "client_request_id": str(uuid4()),
            "spec": {
                "name": f"artifact-postgres-{uuid4()}",
                "dataset": {
                    "training_start": COHORT_START.isoformat(),
                    "training_end": (COHORT_START + timedelta(hours=1)).isoformat(),
                    "observation_horizon_seconds": 60,
                    "minimum_completeness": 0,
                },
                "features": FEATURE_KEYS,
                "model": {
                    "family": "logistic_regression",
                    "class_weighting": "balanced",
                    "hyperparameters": {
                        "epochs": 80,
                        "learning_rate": 0.2,
                        "l2": 0.01,
                    },
                },
                "evaluation": {
                    "split": "chronological",
                    "validation_fraction": 0.2,
                    "test_fraction": 0.2,
                    "decision_threshold": 0.5,
                },
            },
        }
    )


async def _seed_launches(sessions) -> list[tuple[int, str, datetime]]:
    nonce = str(uuid4())
    async with sessions() as session:
        events = []
        for index in range(10):
            observed_at = COHORT_START + timedelta(minutes=index)
            mint = f"artifact-{nonce}-{index}"
            events.append(
                TokenEvent(
                    mint=mint,
                    event_type="new_token",
                    creator_wallet=f"creator-{nonce}-{index}",
                    token_name=f"Artifact fixture {index}",
                    token_symbol=f"AF{index}",
                    metadata_uri=f"ipfs://{mint}",
                    market_cap_sol=Decimal("30"),
                    tx_signature=f"launch-{mint}",
                    source="integration_test",
                    event_fingerprint=fingerprint_json(
                        {"fixture": "training_artifact", "mint": mint}
                    ),
                    event_timestamp=observed_at - timedelta(seconds=1),
                    received_at=observed_at,
                    raw_payload={"mint": mint},
                )
            )
        session.add_all(events)
        await session.commit()
        return [(event.id, event.mint, event.received_at) for event in events]


async def _finalize_dataset(session, run_id, launches) -> TrainingDataset:
    run = await session.get(TrainingRun, run_id)
    assert run is not None
    row_hashes = [
        fingerprint_json({"launch_event_id": event_id, "mint": mint, "index": index})
        for index, (event_id, mint, _observed_at) in enumerate(launches)
    ]
    dataset = TrainingDataset(
        id=uuid4(),
        training_run_id=run.id,
        dataset_schema_version="training_dataset_v1",
        builder_version="integration_fixture_v1",
        partition_version="chronological_v1",
        spec_hash=run.spec_hash,
        source_event_id_cutoff=run.source_event_id_cutoff,
        source_watermark_received_at=run.source_watermark_received_at,
        source_coverage_manifest=run.source_coverage_manifest,
        data_cutoff_at=run.data_cutoff_at,
        training_start=COHORT_START,
        training_end=COHORT_START + timedelta(hours=1),
        observation_horizon_seconds=60,
        label_horizon_seconds=21600,
        feature_catalog_version=run.feature_catalog_version,
        feature_schema_version=run.feature_schema_version,
        selected_feature_keys=FEATURE_KEYS,
        candidate_count=10,
        included_count=10,
        excluded_count=0,
        positive_count=5,
        negative_count=5,
        train_count=6,
        validation_count=2,
        test_count=2,
        exclusion_summary={},
        partition_summary={
            "train": {"rows": 6, "positives": 3, "negatives": 3},
            "validation": {"rows": 2, "positives": 1, "negatives": 1},
            "test": {"rows": 2, "positives": 1, "negatives": 1},
        },
        baseline_summary={"majority_label": 0},
        fingerprint=fingerprint_json({"run_id": str(run.id), "row_hashes": row_hashes}),
    )
    session.add(dataset)
    await session.flush()

    rows = []
    for index, ((event_id, mint, observed_at), row_hash) in enumerate(zip(launches, row_hashes)):
        label = index % 2 == 0
        partition = "train" if index < 6 else "validation" if index < 8 else "test"
        rows.append(
            TrainingDatasetRow(
                training_dataset_id=dataset.id,
                mint=mint,
                launch_event_id=event_id,
                migration_event_id=None,
                provider_launched_at=observed_at - timedelta(seconds=1),
                launch_observed_at=observed_at,
                observation_at=observed_at + timedelta(seconds=60),
                label_cutoff_at=observed_at + timedelta(hours=6),
                migrated_at=None,
                migration_received_at=None,
                feature_values={
                    "trade_count": 50 if label else 2,
                    "creator_sold": not label,
                },
                missing_feature_keys=[],
                feature_event_ids=[],
                data_completeness=Decimal("1"),
                fixed_label=label,
                label_source="integration_fixture",
                disposition="included",
                partition=partition,
                exclusion_codes=[],
                exclusion_details={},
                row_hash=row_hash,
            )
        )
    session.add_all(rows)
    await session.flush()
    dataset.finalized_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(dataset)
    return dataset


async def _persist_artifact_fixture(sessions) -> tuple[UUID, dict[str, object]]:
    """Create one finalized artifact and a valid late-child payload."""

    launches = await _seed_launches(sessions)
    async with sessions() as session:
        created = await TrainingRunService(
            TrainingRunRepository(session),
            clock=lambda: DATA_CUTOFF,
        ).create(_request(), actor="integration-test")
        run_id = created.run.id

    async with sessions() as session:
        claim = await TrainingRunLeaseRepository(session).claim_next(
            worker_id="artifact-lock-worker",
            lease_duration=timedelta(minutes=5),
            max_attempts=3,
        )
        assert claim is not None and claim.run.id == run_id
        lease = claim.lease

    async with sessions() as session:
        dataset = await _finalize_dataset(session, run_id, launches)
        lifecycle = TrainingRunService(TrainingRunRepository(session))
        await lifecycle.advance(
            run_id,
            stage=TrainingRunStage.TRAINING,
            progress=0.25,
            actor=lease.worker_id,
            lease=lease,
            dataset_summary={
                "dataset_id": str(dataset.id),
                "dataset_fingerprint": dataset.fingerprint,
                "included_count": dataset.included_count,
            },
        )

    async with sessions() as session:
        material = await TrainingInputRepository(session).load(run_id)
    output = trainer_for("logistic_regression").train(
        material.input_dataset,
        material.config,
    )

    async with sessions() as session:
        lifecycle = TrainingRunService(TrainingRunRepository(session))
        await lifecycle.advance(
            run_id,
            stage=TrainingRunStage.EVALUATING,
            progress=0.7,
            actor=lease.worker_id,
            lease=lease,
        )
        await lifecycle.advance(
            run_id,
            stage=TrainingRunStage.PERSISTING_ARTIFACT,
            progress=0.9,
            actor=lease.worker_id,
            lease=lease,
        )

    async with sessions() as session:
        persisted = await ArtifactWriteService(session).persist_and_complete(
            run_id,
            lease=lease,
            dataset=material.dataset,
            output=output,
            code_version="integration-test",
            actor=lease.worker_id,
        )
        prediction = await session.scalar(
            select(ModelPrediction)
            .where(ModelPrediction.model_artifact_id == persisted.artifact.id)
            .order_by(ModelPrediction.id)
            .limit(1)
        )
        assert prediction is not None
        return persisted.artifact.id, {
            "model_artifact_id": prediction.model_artifact_id,
            "training_dataset_id": prediction.training_dataset_id,
            "training_dataset_row_id": prediction.training_dataset_row_id,
            "partition": prediction.partition,
            "fixed_label": prediction.fixed_label,
            "score": prediction.score,
            "score_hex": prediction.score_hex,
            "predicted_label": prediction.predicted_label,
            "row_hash": prediction.row_hash,
            "prediction_hash": fingerprint_json({"late_child": str(uuid4())}),
        }


async def _attempt_late_prediction(sessions, values, pid_ready) -> str | None:
    async with sessions() as session:
        backend_pid = await session.scalar(text("SELECT pg_backend_pid()"))
        assert backend_pid is not None
        pid_ready.set_result(int(backend_pid))
        session.add(ModelPrediction(**values))
        try:
            await session.commit()
        except DBAPIError as exc:
            await session.rollback()
            return str(exc.orig)
    return None


async def _wait_for_lock_wait(sessions, backend_pid: int) -> None:
    deadline = asyncio.get_running_loop().time() + 5
    async with sessions() as session:
        while asyncio.get_running_loop().time() < deadline:
            wait_type = await session.scalar(
                text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :backend_pid"),
                {"backend_pid": backend_pid},
            )
            if wait_type == "Lock":
                return
            await asyncio.sleep(0.01)
    raise AssertionError("late artifact child did not wait on the parent row lock")


async def test_direct_insert_contract_guards() -> None:
    """Direct SQLAlchemy inserts cannot bypass current artifact/run contracts."""

    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        artifact_id, _prediction_values = await _persist_artifact_fixture(sessions)

        bypass_artifact_id = uuid4()
        async with sessions() as session:
            artifact = await session.get(ModelArtifact, artifact_id)
            assert artifact is not None
            values = {
                column.name: getattr(artifact, column.name)
                for column in ModelArtifact.__table__.columns
                if column.name not in {"id", "created_at", "finalized_at"}
            }
            session.add(
                ModelArtifact(
                    id=bypass_artifact_id,
                    finalized_at=datetime.now(timezone.utc),
                    **values,
                )
            )
            with pytest.raises(DBAPIError) as bypass_error:
                await session.commit()
            assert "model artifacts must begin as drafts" in str(bypass_error.value.orig)
            await session.rollback()

        legacy_run_id = uuid4()
        async with sessions() as session:
            artifact = await session.get(ModelArtifact, artifact_id)
            assert artifact is not None
            source_run = await session.get(TrainingRun, artifact.training_run_id)
            assert source_run is not None
            session.add(
                TrainingRun(
                    id=legacy_run_id,
                    client_request_id=uuid4(),
                    name=f"legacy-contract-{uuid4()}",
                    status="queued",
                    stage="queued",
                    progress=Decimal("0"),
                    normalized_spec=source_run.normalized_spec,
                    spec_hash=source_run.spec_hash,
                    spec_version=source_run.spec_version,
                    feature_catalog_version=source_run.feature_catalog_version,
                    feature_schema_version=source_run.feature_schema_version,
                    data_cutoff_at=source_run.data_cutoff_at,
                    source_event_id_cutoff=source_run.source_event_id_cutoff,
                    source_watermark_received_at=source_run.source_watermark_received_at,
                    source_coverage_manifest=source_run.source_coverage_manifest,
                    completion_contract_version="legacy_no_artifact_v0",
                    attempt_count=0,
                )
            )
            with pytest.raises(DBAPIError) as legacy_error:
                await session.commit()
            assert "new training runs must use the current queued contract" in str(
                legacy_error.value.orig
            )
            await session.rollback()

        async with sessions() as session:
            assert await session.get(ModelArtifact, bypass_artifact_id) is None
            assert await session.get(TrainingRun, legacy_run_id) is None
    finally:
        await engine.dispose()


async def test_artifact_child_rechecks_finalization_after_parent_lock() -> None:
    """A concurrent child waits for the finalizer lock, then sees immutable state."""

    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    writer_task = None
    try:
        artifact_id, prediction_values = await _persist_artifact_fixture(sessions)
        async with sessions() as lock_session:
            # Finalization owns this row lock while it validates child evidence.
            locked = await lock_session.scalar(
                select(ModelArtifact).where(ModelArtifact.id == artifact_id).with_for_update()
            )
            assert locked is not None

            pid_ready = asyncio.get_running_loop().create_future()
            writer_task = asyncio.create_task(
                _attempt_late_prediction(sessions, prediction_values, pid_ready)
            )
            writer_pid = await asyncio.wait_for(pid_ready, timeout=5)
            await _wait_for_lock_wait(sessions, writer_pid)
            assert not writer_task.done()
            await lock_session.commit()

        error = await asyncio.wait_for(writer_task, timeout=5)
        assert error is not None
        assert "model artifact children are append-only before finalization" in error
        async with sessions() as session:
            prediction_count = await session.scalar(
                select(func.count())
                .select_from(ModelPrediction)
                .where(ModelPrediction.model_artifact_id == artifact_id)
            )
        assert prediction_count == 10
    finally:
        if writer_task is not None and not writer_task.done():
            writer_task.cancel()
            await asyncio.gather(writer_task, return_exceptions=True)
        await engine.dispose()


async def test_fenced_artifact_is_atomic_reproducible_and_immutable() -> None:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    launches = await _seed_launches(sessions)

    async with sessions() as session:
        created = await TrainingRunService(
            TrainingRunRepository(session),
            clock=lambda: DATA_CUTOFF,
        ).create(_request(), actor="integration-test")
        run_id = created.run.id

    async with sessions() as session:
        first_claim = await TrainingRunLeaseRepository(session).claim_next(
            worker_id="artifact-worker-stale",
            lease_duration=timedelta(minutes=5),
            max_attempts=3,
        )
        assert first_claim is not None and first_claim.run.id == run_id
        stale_lease = first_claim.lease

    async with sessions() as session:
        database_now = await session.scalar(select(func.clock_timestamp()))
        assert database_now is not None
        await session.execute(
            update(TrainingRun)
            .where(TrainingRun.id == run_id)
            .values(
                heartbeat_at=database_now - timedelta(minutes=2),
                lease_expires_at=database_now - timedelta(minutes=1),
            )
        )
        await session.commit()

    async with sessions() as session:
        second_claim = await TrainingRunLeaseRepository(session).claim_next(
            worker_id="artifact-worker-current",
            lease_duration=timedelta(minutes=5),
            max_attempts=3,
        )
        assert second_claim is not None and second_claim.run.id == run_id
        assert second_claim.reclaimed is True
        assert second_claim.lease.attempt_count == stale_lease.attempt_count + 1
        lease = second_claim.lease

    async with sessions() as session:
        with pytest.raises(TrainingRunLeaseLostError):
            await TrainingRunService(TrainingRunRepository(session)).advance(
                run_id,
                stage=TrainingRunStage.TRAINING,
                progress=0.25,
                actor="artifact-worker-stale",
                lease=stale_lease,
            )

    async with sessions() as session:
        dataset = await _finalize_dataset(session, run_id, launches)
        await TrainingRunService(TrainingRunRepository(session)).advance(
            run_id,
            stage=TrainingRunStage.TRAINING,
            progress=0.25,
            actor=lease.worker_id,
            lease=lease,
            dataset_summary={
                "dataset_id": str(dataset.id),
                "dataset_fingerprint": dataset.fingerprint,
                "included_count": dataset.included_count,
            },
        )

    async with sessions() as session:
        material = await TrainingInputRepository(session).load(run_id)
    output = trainer_for("logistic_regression").train(
        material.input_dataset,
        material.config,
    )

    async with sessions() as session:
        lifecycle = TrainingRunService(TrainingRunRepository(session))
        await lifecycle.advance(
            run_id,
            stage=TrainingRunStage.EVALUATING,
            progress=0.7,
            actor=lease.worker_id,
            lease=lease,
        )
        await lifecycle.advance(
            run_id,
            stage=TrainingRunStage.PERSISTING_ARTIFACT,
            progress=0.9,
            actor=lease.worker_id,
            lease=lease,
        )

    # A failed finalization must leave neither an artifact nor partial evidence.
    broken_output = replace(output, predictions=output.predictions[:-1])
    async with sessions() as session:
        with pytest.raises(TrainingContractError):
            await ArtifactWriteService(session).persist_and_complete(
                run_id,
                lease=lease,
                dataset=material.dataset,
                output=broken_output,
                code_version="integration-test",
                actor=lease.worker_id,
            )
        await session.rollback()

    async with sessions() as session:
        artifact_count = await session.scalar(
            select(func.count())
            .select_from(ModelArtifact)
            .where(ModelArtifact.training_run_id == run_id)
        )
        assert artifact_count == 0
        run = await session.get(TrainingRun, run_id)
        assert run is not None and run.stage == "persisting_artifact"

    async with sessions() as session:
        persisted = await ArtifactWriteService(session).persist_and_complete(
            run_id,
            lease=lease,
            dataset=material.dataset,
            output=output,
            code_version="integration-test",
            actor=lease.worker_id,
        )
        assert persisted.replayed is False
        artifact_id = persisted.artifact.id

    async with sessions() as session:
        artifact = await session.get(ModelArtifact, artifact_id)
        run = await session.get(TrainingRun, run_id)
        evaluations = list(
            (
                await session.scalars(
                    select(ArtifactEvaluation).where(
                        ArtifactEvaluation.model_artifact_id == artifact_id
                    )
                )
            ).all()
        )
        prediction_rows = (
            await session.execute(
                select(ModelPrediction, TrainingDatasetRow)
                .join(
                    TrainingDatasetRow,
                    TrainingDatasetRow.id == ModelPrediction.training_dataset_row_id,
                )
                .where(ModelPrediction.model_artifact_id == artifact_id)
                .order_by(ModelPrediction.training_dataset_row_id)
            )
        ).all()
        assert artifact is not None and artifact.finalized_at is not None
        assert run is not None and run.status == "succeeded" and run.stage == "complete"
        assert run.worker_id is None and run.lease_expires_at is None
        assert len(evaluations) == 3
        assert len(prediction_rows) == 10

        restored = LogisticModel.from_payload(artifact.model_payload)
        for prediction, dataset_row in prediction_rows:
            assert restored.predict_score(dataset_row.feature_values).hex() == prediction.score_hex
            assert prediction.row_hash == dataset_row.row_hash

        prediction_id = prediction_rows[0][0].id
        evaluation_id = evaluations[0].id

    async with sessions() as session:
        forbidden_mutations = (
            update(ModelArtifact)
            .where(ModelArtifact.id == artifact_id)
            .values(code_version="mutated"),
            delete(ModelArtifact).where(ModelArtifact.id == artifact_id),
            update(ModelPrediction)
            .where(ModelPrediction.id == prediction_id)
            .values(score_hex=(0.5).hex()),
            delete(ModelPrediction).where(ModelPrediction.id == prediction_id),
            update(ArtifactEvaluation)
            .where(ArtifactEvaluation.id == evaluation_id)
            .values(metrics={"mutated": True}),
            delete(ArtifactEvaluation).where(ArtifactEvaluation.id == evaluation_id),
            delete(TrainingRun).where(TrainingRun.id == run_id),
        )
        for statement in forbidden_mutations:
            with pytest.raises(DBAPIError):
                await session.execute(statement)
                await session.commit()
            await session.rollback()

    await engine.dispose()
