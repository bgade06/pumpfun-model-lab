"""Streamlit smoke tests for the model-lab workflows."""

from types import SimpleNamespace
from typing import Any

from streamlit.testing.v1 import AppTest


def _result(data: Any = None, *, status: int = 200, error: Any = None):
    return SimpleNamespace(
        ok=error is None,
        data=data if error is None else None,
        error=error,
        status_code=status,
        headers={},
    )


class CatalogClient:
    def __init__(self, result: Any) -> None:
        self.result = result

    def experiment_capabilities(self):
        return self.result


class BuilderClient(CatalogClient):
    def __init__(self, capabilities: dict[str, Any]) -> None:
        super().__init__(_result(capabilities))
        self.created: list[tuple[str, dict[str, Any]]] = []

    def validate_experiment_spec(self, spec: dict[str, Any]):
        return _result(
            {
                "valid": True,
                "errors": [],
                "warnings": [],
                "normalized_spec": spec,
            }
        )

    def create_training_run(self, request_id: str, spec: dict[str, Any]):
        self.created.append((request_id, spec))
        return _result({"id": "00000000-0000-0000-0000-000000000001"}, status=202)


class RunClient:
    def __init__(self, run: dict[str, Any]) -> None:
        self.run = run

    def list_training_runs(self, **_kwargs: Any):
        return _result({"items": [self.run], "total": 1})

    def get_training_run(self, _run_id: str):
        return _result({**self.run, "attempt_count": 1, "events": [], "normalized_spec": {}})

    def get_training_dataset(self, _run_id: str):
        return _result(
            {
                "candidate_count": 12,
                "included_count": 10,
                "excluded_count": 2,
                "positive_count": 4,
                "negative_count": 6,
                "partition_summary": {
                    "train": {"rows": 6, "positives": 2, "negatives": 4},
                    "validation": {"rows": 2, "positives": 1, "negatives": 1},
                    "test": {"rows": 2, "positives": 1, "negatives": 1},
                },
                "exclusion_summary": {"provider_gap": 2},
                "fingerprint": "dataset-fingerprint",
            }
        )

    def get_training_run_artifact(self, _run_id: str):
        return _result(status=404, error=SimpleNamespace())


class RegistryClient:
    def __init__(self, artifact: dict[str, Any]) -> None:
        self.artifact = artifact

    def list_model_artifacts(self, **_kwargs: Any):
        return _result({"items": [self.artifact], "total": 1})

    def get_model_artifact(self, _artifact_id: str):
        return _result(self.artifact)

    def list_artifact_evaluations(self, _artifact_id: str):
        metric = {"value_hex": (0.75).hex(), "undefined_reason": None}
        return _result(
            {
                "items": [
                    {
                        "partition": "test",
                        "sample_count": 2,
                        "positive_count": 1,
                        "negative_count": 1,
                        "metrics": {
                            "roc_auc": metric,
                            "average_precision": metric,
                            "log_loss": metric,
                            "brier_score": metric,
                            "accuracy": metric,
                            "precision": metric,
                            "recall": metric,
                            "f1": metric,
                            "confusion_matrix": {
                                "true_positive": 1,
                                "false_positive": 0,
                                "true_negative": 1,
                                "false_negative": 0,
                            },
                        },
                    }
                ],
                "total": 1,
            }
        )

    def list_artifact_predictions(self, _artifact_id: str, **_kwargs: Any):
        return _result({"items": [], "total": 0})


def _render_catalog(client):
    from pages.data_catalog import render

    render(client)


def _render_builder(client):
    from pages.experiment_builder import render

    render(client)


def _render_runs(client):
    from pages.training_runs import render

    render(client)


def _render_registry(client):
    from pages.model_registry import render

    render(client)


def _capabilities() -> dict[str, Any]:
    parameter = {
        "default": 0.2,
        "minimum": 0.0,
        "maximum": 1.0,
        "minimum_exclusive": False,
        "maximum_exclusive": False,
        "step": 0.01,
    }
    return {
        "experiment_schema_version": "experiment_spec_v1",
        "feature_catalog_version": "feature_catalog_v2",
        "feature_schema_version": "causal_features_v1",
        "supported_target": {"type": "graduated_within", "horizon_seconds": 21_600},
        "observation_horizons_seconds": [60],
        "features": [
            {
                "key": "trade_count",
                "label": "Trade count",
                "description": "Trades observed before the cutoff.",
                "value_type": "number",
                "source": "Solana RPC",
                "minimum_observation_seconds": 5,
                "nullable": False,
                "unit": "trades",
                "caveat": "Feed gaps can undercount trades.",
            }
        ],
        "model_families": ["logistic_regression"],
        "class_weightings": ["balanced", "none"],
        "calibrations": ["none"],
        "missing_value_strategies": ["zero"],
        "evaluation_splits": ["chronological"],
        "numeric_parameters": {
            "dataset": {"minimum_completeness": {**parameter, "default": 0.8}},
            "logistic_regression": {
                "epochs": {
                    **parameter,
                    "default": 400,
                    "minimum": 50,
                    "maximum": 5_000,
                    "step": 50,
                },
                "learning_rate": {**parameter, "default": 0.3},
                "l2": {**parameter, "default": 0.001, "step": 0.001},
                "random_seed": {
                    **parameter,
                    "default": 42,
                    "minimum": 0,
                    "maximum": 2_147_483_647,
                    "step": 1,
                },
            },
            "evaluation": {
                "validation_fraction": parameter,
                "test_fraction": parameter,
                "decision_threshold": {**parameter, "default": 0.5},
                "split_fraction_sum_maximum": 0.5,
            },
        },
    }


def _run() -> dict[str, Any]:
    return {
        "id": "00000000-0000-0000-0000-000000000002",
        "name": "Baseline",
        "status": "succeeded",
        "stage": "complete",
        "progress": 1.0,
        "created_at": "2026-08-20T12:00:00Z",
        "data_cutoff_at": "2026-08-20T12:00:00Z",
        "completion_contract_version": "training_completion_v1",
    }


def _artifact() -> dict[str, Any]:
    return {
        "id": "00000000-0000-0000-0000-000000000003",
        "training_run_id": _run()["id"],
        "model_family": "logistic_regression",
        "trainer_version": "logistic_full_batch_gd_v1",
        "scoring_version": "uncalibrated_logistic_score",
        "code_version": "test",
        "created_at": "2026-08-20T12:00:00Z",
        "decision_threshold": 0.5,
        "selected_feature_keys": ["trade_count"],
        "parameters": {"coefficients_hex": [(0.5).hex()]},
        "artifact_fingerprint": "artifact-fingerprint",
        "dataset_fingerprint": "dataset-fingerprint",
        "prediction_set_fingerprint": "prediction-fingerprint",
        "evaluation_set_fingerprint": "evaluation-fingerprint",
    }


def test_catalog_and_builder_render_capability_driven_workflows() -> None:
    capabilities = _capabilities()
    catalog = AppTest.from_function(_render_catalog, args=(CatalogClient(_result(capabilities)),))
    catalog.run()
    assert not catalog.exception
    assert any(
        metric.label == "Selectable signals" and metric.value == "1" for metric in catalog.metric
    )

    client = BuilderClient(capabilities)
    builder = AppTest.from_function(_render_builder, args=(client,)).run()
    assert not builder.exception
    next(button for button in builder.button if button.label == "Submit training run").click().run()
    assert not builder.exception
    assert client.created
    assert any("Durable training run accepted" in message.value for message in builder.success)


def test_catalog_keeps_api_failure_distinct_from_empty_catalog() -> None:
    error = SimpleNamespace(
        message="offline",
        status_code=None,
        retryable=True,
        detail=None,
    )
    failed = AppTest.from_function(
        _render_catalog,
        args=(CatalogClient(_result(error=error)),),
    ).run()
    empty = AppTest.from_function(
        _render_catalog,
        args=(CatalogClient(_result({**_capabilities(), "features": []})),),
    ).run()

    assert any("offline" in message.value for message in failed.error)
    assert any("no selectable features" in message.value.lower() for message in empty.info)


def test_completed_run_and_registry_render_without_polling_errors() -> None:
    run = AppTest.from_function(_render_runs, args=(RunClient(_run()),)).run()
    registry = AppTest.from_function(
        _render_registry,
        args=(RegistryClient(_artifact()),),
    ).run()

    assert not run.exception
    assert not registry.exception
    assert any("uncalibrated ranking scores" in caption.value for caption in registry.caption)
