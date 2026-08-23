from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest

from pages import experiment_builder

CAPABILITIES = {
    "experiment_schema_version": "experiment_spec_v1",
    "feature_catalog_version": "feature_catalog_v2",
    "feature_schema_version": "causal_features_v1",
    "supported_target": {
        "type": "graduated_within",
        "horizon_seconds": 21_600,
    },
}


def _spec(**overrides):
    values = {
        "capabilities": CAPABILITIES,
        "name": "  Graduation baseline  ",
        "training_start": datetime(
            2026,
            7,
            1,
            8,
            tzinfo=timezone(timedelta(hours=-4)),
        ),
        "training_end": datetime(2026, 8, 1, 12, tzinfo=UTC),
        "observation_horizon_seconds": 60,
        "minimum_completeness": 0.8,
        "features": ["trade_count", "net_sol_flow"],
        "family": "logistic_regression",
        "class_weighting": "balanced",
        "calibration": "none",
        "missing_value_strategy": "zero",
        "random_seed": 42,
        "epochs": 400,
        "learning_rate": 0.3,
        "l2": 0.001,
        "split": "chronological",
        "validation_fraction": 0.2,
        "test_fraction": 0.2,
        "decision_threshold": 0.5,
    }
    values.update(overrides)
    return experiment_builder.build_experiment_spec(**values)


def test_build_spec_uses_capability_versions_and_normalizes_utc() -> None:
    spec = _spec()

    assert spec == {
        "schema_version": "experiment_spec_v1",
        "feature_catalog_version": "feature_catalog_v2",
        "feature_schema_version": "causal_features_v1",
        "name": "Graduation baseline",
        "dataset": {
            "training_start": "2026-07-01T12:00:00+00:00",
            "training_end": "2026-08-01T12:00:00+00:00",
            "observation_horizon_seconds": 60,
            "target": {
                "type": "graduated_within",
                "horizon_seconds": 21_600,
            },
            "minimum_completeness": 0.8,
        },
        "features": ["trade_count", "net_sol_flow"],
        "model": {
            "family": "logistic_regression",
            "class_weighting": "balanced",
            "calibration": "none",
            "missing_value_strategy": "zero",
            "random_seed": 42,
            "hyperparameters": {
                "epochs": 400,
                "learning_rate": 0.3,
                "l2": 0.001,
            },
        },
        "evaluation": {
            "split": "chronological",
            "validation_fraction": 0.2,
            "test_fraction": 0.2,
            "decision_threshold": 0.5,
        },
    }


def test_draft_fingerprint_is_canonical_and_rejects_nonfinite_values() -> None:
    spec = _spec()
    reordered = {key: spec[key] for key in reversed(spec)}

    fingerprint = experiment_builder.draft_fingerprint(spec)

    assert len(fingerprint) == 64
    assert fingerprint == experiment_builder.draft_fingerprint(reordered)
    assert fingerprint != experiment_builder.draft_fingerprint({**spec, "name": "Different run"})
    with pytest.raises(ValueError, match="Out of range float values"):
        experiment_builder.draft_fingerprint({"invalid": float("nan")})


def test_submission_identity_is_stable_for_retries_and_rotates_on_change(monkeypatch) -> None:
    identifiers = iter([UUID(int=1), UUID(int=2)])
    monkeypatch.setattr(experiment_builder, "uuid4", lambda: next(identifiers))
    state: dict[str, object] = {}
    spec = _spec()

    first = experiment_builder.submission_identity(spec, state)
    retry = experiment_builder.submission_identity(
        {key: spec[key] for key in reversed(spec)},
        state,
    )
    changed = experiment_builder.submission_identity({**spec, "name": "New run"}, state)

    assert first == retry == str(UUID(int=1))
    assert changed == str(UUID(int=2))
    assert state["experiment_builder_fingerprint"] == experiment_builder.draft_fingerprint(
        {**spec, "name": "New run"}
    )
    assert state["experiment_builder_request_id"] == changed
