from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI

from pumpfun_intelligence.api.experiment_routes import router
from pumpfun_intelligence.experiments.schemas import ExperimentSpec
from pumpfun_intelligence.experiments.validation import validate_experiment_spec
from pumpfun_intelligence.feature_catalog import FEATURE_NAMES

app = FastAPI()
app.include_router(router)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )


def _spec(**overrides):
    payload = {
        "name": "60-second graduation baseline",
        "dataset": {
            "training_start": datetime(2026, 6, 1, tzinfo=timezone.utc).isoformat(),
            "training_end": datetime(2026, 7, 1, tzinfo=timezone.utc).isoformat(),
            "observation_horizon_seconds": 60,
            "target": {"type": "graduated_within", "horizon_seconds": 21600},
            "minimum_completeness": 0.8,
        },
        "features": list(FEATURE_NAMES),
        "model": {
            "family": "logistic_regression",
            "class_weighting": "balanced",
            "calibration": "none",
        },
        "evaluation": {
            "split": "chronological",
            "validation_fraction": 0.2,
            "test_fraction": 0.2,
            "decision_threshold": 0.5,
        },
    }
    payload.update(overrides)
    return payload


async def test_capabilities_expose_the_model_feature_contract() -> None:
    async with _client() as client:
        response = await client.get("/api/v1/experiment-capabilities")

    assert response.status_code == 200
    body = response.json()
    assert body["feature_catalog_version"] == "feature_catalog_v2"
    assert body["feature_schema_version"] == "causal_features_v1"
    assert body["feature_row_versions"] == ["structural_v0", "enriched_v1"]
    assert body["observation_horizons_seconds"] == [5, 15, 30, 60, 300]
    assert {feature["key"] for feature in body["features"]} == set(FEATURE_NAMES)
    assert body["model_families"] == ["logistic_regression"]
    assert body["class_weightings"] == ["balanced", "none"]
    assert body["calibrations"] == ["none"]
    assert body["missing_value_strategies"] == ["zero"]
    assert body["evaluation_splits"] == ["chronological"]
    assert body["numeric_parameters"] == {
        "dataset": {
            "minimum_completeness": {
                "default": 0.8,
                "minimum": 0.0,
                "maximum": 1.0,
                "minimum_exclusive": False,
                "maximum_exclusive": False,
                "step": 0.01,
            }
        },
        "logistic_regression": {
            "epochs": {
                "default": 400,
                "minimum": 50,
                "maximum": 5000,
                "minimum_exclusive": False,
                "maximum_exclusive": False,
                "step": 50,
            },
            "learning_rate": {
                "default": 0.3,
                "minimum": 0.0,
                "maximum": 1.0,
                "minimum_exclusive": True,
                "maximum_exclusive": False,
                "step": 0.01,
            },
            "l2": {
                "default": 0.001,
                "minimum": 0.0,
                "maximum": 1.0,
                "minimum_exclusive": False,
                "maximum_exclusive": False,
                "step": 0.001,
            },
            "random_seed": {
                "default": 42,
                "minimum": 0,
                "maximum": 2147483647,
                "minimum_exclusive": False,
                "maximum_exclusive": False,
                "step": 1,
            },
        },
        "evaluation": {
            "validation_fraction": {
                "default": 0.2,
                "minimum": 0.0,
                "maximum": 0.5,
                "minimum_exclusive": False,
                "maximum_exclusive": True,
                "step": 0.01,
            },
            "test_fraction": {
                "default": 0.2,
                "minimum": 0.0,
                "maximum": 0.5,
                "minimum_exclusive": True,
                "maximum_exclusive": True,
                "step": 0.01,
            },
            "decision_threshold": {
                "default": 0.5,
                "minimum": 0.0,
                "maximum": 1.0,
                "minimum_exclusive": True,
                "maximum_exclusive": True,
                "step": 0.01,
            },
            "split_fraction_sum_maximum": 0.5,
        },
    }


async def test_numeric_capabilities_match_request_schema_bounds() -> None:
    async with _client() as client:
        response = await client.get("/api/v1/experiment-capabilities")

    parameters = response.json()["numeric_parameters"]
    request_definitions = ExperimentSpec.model_json_schema()["$defs"]
    fields = [
        ("DatasetSpec", "minimum_completeness", parameters["dataset"]),
        ("LogisticHyperparameters", "epochs", parameters["logistic_regression"]),
        (
            "LogisticHyperparameters",
            "learning_rate",
            parameters["logistic_regression"],
        ),
        ("LogisticHyperparameters", "l2", parameters["logistic_regression"]),
        ("ModelSpec", "random_seed", parameters["logistic_regression"]),
        ("EvaluationSpec", "validation_fraction", parameters["evaluation"]),
        ("EvaluationSpec", "test_fraction", parameters["evaluation"]),
        ("EvaluationSpec", "decision_threshold", parameters["evaluation"]),
    ]

    for model_name, field_name, capability_group in fields:
        request_field = request_definitions[model_name]["properties"][field_name]
        capability = capability_group[field_name]
        minimum_key = "exclusiveMinimum" if capability["minimum_exclusive"] else "minimum"
        maximum_key = "exclusiveMaximum" if capability["maximum_exclusive"] else "maximum"
        assert request_field["default"] == capability["default"]
        assert request_field[minimum_key] == capability["minimum"]
        assert request_field[maximum_key] == capability["maximum"]


async def test_split_sum_capability_matches_cross_field_validation() -> None:
    async with _client() as client:
        capabilities = await client.get("/api/v1/experiment-capabilities")
        split_maximum = capabilities.json()["numeric_parameters"]["evaluation"][
            "split_fraction_sum_maximum"
        ]
        at_limit = _spec()
        at_limit["evaluation"]["validation_fraction"] = split_maximum / 2
        at_limit["evaluation"]["test_fraction"] = split_maximum / 2
        accepted = await client.post("/api/v1/experiment-specs/validate", json=at_limit)

        above_limit = _spec()
        above_limit["evaluation"]["validation_fraction"] = split_maximum / 2
        above_limit["evaluation"]["test_fraction"] = split_maximum / 2 + 0.001
        rejected = await client.post(
            "/api/v1/experiment-specs/validate",
            json=above_limit,
        )

    assert accepted.status_code == 200
    assert accepted.json()["valid"] is True
    assert rejected.status_code == 422


async def test_valid_spec_is_normalized_with_explicit_defaults_and_warnings() -> None:
    async with _client() as client:
        response = await client.post("/api/v1/experiment-specs/validate", json=_spec())

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["errors"] == []
    assert body["normalized_spec"]["schema_version"] == "experiment_spec_v1"
    assert body["normalized_spec"]["feature_catalog_version"] == "feature_catalog_v2"
    assert body["normalized_spec"]["feature_schema_version"] == "causal_features_v1"
    assert body["normalized_spec"]["model"]["hyperparameters"]["epochs"] == 400
    assert body["normalized_spec"]["model"]["missing_value_strategy"] == "zero"
    assert body["normalized_spec"]["model"]["random_seed"] == 42
    assert any(issue["code"] == "uncalibrated_score" for issue in body["warnings"])


async def test_unknown_and_duplicate_features_are_rejected() -> None:
    async with _client() as client:
        response = await client.post(
            "/api/v1/experiment-specs/validate",
            json=_spec(features=["trade_count", "trade_count", "future_feature"]),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert {issue["code"] for issue in body["errors"]} == {
        "duplicate_features",
        "unknown_features",
    }


async def test_unsupported_label_horizon_is_a_capability_error() -> None:
    payload = _spec()
    payload["dataset"]["target"]["horizon_seconds"] = 3600

    async with _client() as client:
        response = await client.post("/api/v1/experiment-specs/validate", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert body["errors"][0]["code"] == "unsupported_label_horizon"


async def test_invalid_time_range_is_rejected_structurally() -> None:
    payload = _spec()
    payload["dataset"]["training_end"] = payload["dataset"]["training_start"]

    async with _client() as client:
        response = await client.post("/api/v1/experiment-specs/validate", json=payload)

    assert response.status_code == 422


async def test_unknown_contract_fields_are_rejected_instead_of_discarded() -> None:
    payload = _spec()
    payload["dataset"]["observaton_horizon_seconds"] = 30

    async with _client() as client:
        response = await client.post("/api/v1/experiment-specs/validate", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


async def test_future_training_interval_is_rejected_semantically() -> None:
    payload = _spec()
    future = datetime.now(timezone.utc) + timedelta(days=2)
    payload["dataset"]["training_start"] = (future - timedelta(days=1)).isoformat()
    payload["dataset"]["training_end"] = future.isoformat()

    async with _client() as client:
        response = await client.post("/api/v1/experiment-specs/validate", json=payload)

    assert response.status_code == 200
    assert response.json()["valid"] is False
    assert response.json()["errors"][0]["code"] == "future_training_interval"


async def test_training_interval_requires_a_mature_target_horizon() -> None:
    payload = _spec()
    now = datetime.now(timezone.utc)
    payload["dataset"]["training_start"] = (now - timedelta(days=8)).isoformat()
    payload["dataset"]["training_end"] = (now - timedelta(hours=3)).isoformat()

    async with _client() as client:
        response = await client.post("/api/v1/experiment-specs/validate", json=payload)

    assert response.status_code == 200
    assert response.json()["valid"] is False
    assert response.json()["errors"][0]["code"] == "immature_training_interval"


def test_training_interval_is_mature_at_the_exact_target_cutoff() -> None:
    spec = ExperimentSpec.model_validate(_spec())
    maturity_cutoff = spec.dataset.training_end + timedelta(
        seconds=spec.dataset.target.horizon_seconds
    )

    result = validate_experiment_spec(spec, as_of=maturity_cutoff)

    assert result.valid is True
