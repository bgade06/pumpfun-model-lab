"""Pure helpers for training-run lifecycle presentation."""

from typing import Any

ACTIVE_RUN_STATUSES = frozenset({"queued", "running"})
TERMINAL_RUN_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


def is_active_run(run: dict[str, Any]) -> bool:
    return str(run.get("status")) in ACTIVE_RUN_STATUSES


def is_terminal_run(run: dict[str, Any]) -> bool:
    return str(run.get("status")) in TERMINAL_RUN_STATUSES


def progress_percent(run: dict[str, Any]) -> int:
    try:
        return max(0, min(100, round(float(run.get("progress", 0)) * 100)))
    except (TypeError, ValueError):
        return 0


def stage_label(run: dict[str, Any]) -> str:
    return str(run.get("stage") or "unknown").replace("_", " ").title()
