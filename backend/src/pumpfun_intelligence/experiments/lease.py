"""Fenced ownership token for one training-run attempt."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TrainingRunLease:
    run_id: UUID
    worker_id: str
    attempt_count: int

    def __post_init__(self) -> None:
        if not self.worker_id or len(self.worker_id) > 128:
            raise ValueError("worker_id must contain between 1 and 128 characters")
        if self.attempt_count < 1:
            raise ValueError("attempt_count must be positive")
