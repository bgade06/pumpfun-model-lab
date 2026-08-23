import pytest

from components.run_status import (
    is_active_run,
    is_terminal_run,
    progress_percent,
    stage_label,
)


@pytest.mark.parametrize(
    ("status", "active", "terminal"),
    [
        ("queued", True, False),
        ("running", True, False),
        ("succeeded", False, True),
        ("failed", False, True),
        ("cancelled", False, True),
        ("unknown", False, False),
        (None, False, False),
    ],
)
def test_run_status_classification(status, active: bool, terminal: bool) -> None:
    run = {"status": status}

    assert is_active_run(run) is active
    assert is_terminal_run(run) is terminal


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (-0.2, 0),
        (0.456, 46),
        ("0.5", 50),
        (1.4, 100),
        (None, 0),
        ("invalid", 0),
    ],
)
def test_progress_percent_normalizes_backend_values(value, expected: int) -> None:
    assert progress_percent({"progress": value}) == expected


def test_stage_label_is_readable_and_explicit_when_missing() -> None:
    assert stage_label({"stage": "preparing_dataset"}) == "Preparing Dataset"
    assert stage_label({}) == "Unknown"
