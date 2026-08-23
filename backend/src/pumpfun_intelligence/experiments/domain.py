"""Lifecycle vocabulary and invariants for durable experiment runs."""

from decimal import Decimal
from enum import Enum


class TrainingRunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TrainingRunStage(str, Enum):
    QUEUED = "queued"
    PREPARING_DATASET = "preparing_dataset"
    TRAINING = "training"
    EVALUATING = "evaluating"
    PERSISTING_ARTIFACT = "persisting_artifact"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


ALLOWED_STAGES_BY_STATUS = {
    TrainingRunStatus.QUEUED: {TrainingRunStage.QUEUED},
    TrainingRunStatus.RUNNING: {
        TrainingRunStage.PREPARING_DATASET,
        TrainingRunStage.TRAINING,
        TrainingRunStage.EVALUATING,
        TrainingRunStage.PERSISTING_ARTIFACT,
    },
    TrainingRunStatus.SUCCEEDED: {TrainingRunStage.COMPLETE},
    TrainingRunStatus.FAILED: {TrainingRunStage.FAILED},
    TrainingRunStatus.CANCELLED: {TrainingRunStage.CANCELLED},
}

RUNNING_STAGE_ORDER = (
    TrainingRunStage.PREPARING_DATASET,
    TrainingRunStage.TRAINING,
    TrainingRunStage.EVALUATING,
    TrainingRunStage.PERSISTING_ARTIFACT,
)


def stage_matches_status(status: TrainingRunStatus, stage: TrainingRunStage) -> bool:
    return stage in ALLOWED_STAGES_BY_STATUS[status]


def lifecycle_transition_is_allowed(
    current_status: TrainingRunStatus,
    current_stage: TrainingRunStage,
    target_status: TrainingRunStatus,
    target_stage: TrainingRunStage,
) -> bool:
    """Validate the combined status/stage graph used by API and workers."""

    if not stage_matches_status(target_status, target_stage):
        return False
    if current_status is TrainingRunStatus.QUEUED:
        return (
            target_status is TrainingRunStatus.RUNNING
            and target_stage is TrainingRunStage.PREPARING_DATASET
        ) or target_status is TrainingRunStatus.CANCELLED
    if current_status is not TrainingRunStatus.RUNNING:
        return False
    if target_status in {TrainingRunStatus.FAILED, TrainingRunStatus.CANCELLED}:
        return True
    if target_status is TrainingRunStatus.SUCCEEDED:
        return current_stage is TrainingRunStage.PERSISTING_ARTIFACT
    if target_status is not TrainingRunStatus.RUNNING:
        return False
    if current_stage not in RUNNING_STAGE_ORDER:
        return False

    current_index = RUNNING_STAGE_ORDER.index(current_stage)
    target_index = RUNNING_STAGE_ORDER.index(target_stage)
    return target_index in {current_index, current_index + 1}


def lifecycle_rejection_reason(
    *,
    current_status: TrainingRunStatus,
    current_stage: TrainingRunStage,
    target_status: TrainingRunStatus,
    target_stage: TrainingRunStage,
    current_progress: Decimal,
    target_progress: Decimal,
    error_provided: bool,
    error_has_details: bool,
    dataset_summary_updated: bool,
) -> str | None:
    """Return a stable reason when a requested lifecycle mutation is invalid."""

    if not lifecycle_transition_is_allowed(
        current_status,
        current_stage,
        target_status,
        target_stage,
    ):
        return "lifecycle edge is not allowed"
    if not target_progress.is_finite() or not Decimal("0") <= target_progress <= 1:
        return "progress must be between zero and one"
    if target_progress < current_progress:
        return "progress cannot decrease"
    if target_status is TrainingRunStatus.FAILED and not error_has_details:
        return "failed runs require structured error details"
    if error_provided and target_status is not TrainingRunStatus.FAILED:
        return "error details are only valid for failed runs"
    if dataset_summary_updated and target_status not in {
        TrainingRunStatus.RUNNING,
        TrainingRunStatus.SUCCEEDED,
    }:
        return "dataset summaries are only valid for active or successful runs"
    return None
