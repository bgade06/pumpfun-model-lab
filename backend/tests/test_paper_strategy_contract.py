"""Contract tests for versioned paper-strategy authoring."""

from decimal import Decimal
from uuid import UUID

import pytest
from pydantic import ValidationError

from pumpfun_intelligence.feature_catalog import FEATURE_NAMES
from pumpfun_intelligence.paper import (
    PAPER_STRATEGY_CAPABILITIES,
    PaperStrategySpec,
    StrategyArtifactContext,
    normalized_strategy_spec,
    strategy_spec_hash,
    strategy_version_fingerprint,
    validate_strategy_spec,
)

ARTIFACT_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
STRATEGY_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
ARTIFACT_FINGERPRINT = "c" * 64


def _payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "Launch momentum v1",
        "model_artifact_id": str(ARTIFACT_ID),
        "prediction": {"score_threshold": "0.70"},
        "entry": {
            "operator": "and",
            "predicates": [
                {
                    "kind": "numeric",
                    "feature_key": "net_sol_flow",
                    "operator": "gte",
                    "value": "5.0",
                },
                {
                    "kind": "boolean",
                    "feature_key": "creator_sold",
                    "operator": "eq",
                    "value": False,
                },
            ],
        },
        "sizing": {"type": "fixed_notional_sol", "notional_sol": "0.05"},
        "exit": {
            "hard_loss_fraction": "0.30",
            "take_profit_levels": [
                {
                    "price_multiple": "1.20",
                    "fraction_of_initial_quantity": "0.30",
                },
                {
                    "price_multiple": "1.50",
                    "fraction_of_initial_quantity": "0.30",
                },
            ],
            "trailing_drawdown_fraction": "0.20",
            "max_hold_seconds": 3600,
        },
        "portfolio_risk": {
            "max_open_positions": 5,
            "max_gross_exposure_sol": "0.25",
            "max_daily_loss_sol": "0.10",
            "minimum_cash_reserve_sol": "0.05",
        },
        "execution": {
            "fee_bps": "30",
            "slippage_bps": "150",
            "priority_fee_sol": "0.0001",
            "latency_seconds": 2,
        },
    }
    payload.update(overrides)
    return payload


def _spec(**overrides: object) -> PaperStrategySpec:
    return PaperStrategySpec.model_validate(_payload(**overrides))


def _artifact(**overrides: object) -> StrategyArtifactContext:
    payload: dict[str, object] = {
        "model_artifact_id": ARTIFACT_ID,
        "artifact_fingerprint": ARTIFACT_FINGERPRINT,
        "feature_catalog_version": "feature_catalog_v2",
        "feature_schema_version": "causal_features_v1",
        "selected_feature_keys": ["net_sol_flow", "creator_sold"],
        "score_semantics": "uncalibrated_logistic_score",
    }
    payload.update(overrides)
    return StrategyArtifactContext.model_validate(payload)


def test_valid_spec_is_strict_decimal_and_self_contained() -> None:
    spec = _spec()

    assert spec.schema_version == "paper_strategy_v1"
    assert spec.feature_catalog_version == "feature_catalog_v2"
    assert spec.feature_schema_version == "causal_features_v1"
    assert spec.model_artifact_id == ARTIFACT_ID
    assert spec.prediction.score_threshold == Decimal("0.7")
    assert isinstance(spec.prediction.score_threshold, Decimal)
    assert spec.execution.reference_price_model == "event_market_cap_fixed_supply_v1"
    assert spec.execution.cost_model == "per_fill_bps_plus_priority_fee_v1"

    normalized = normalized_strategy_spec(spec)
    assert normalized["prediction"]["score_threshold"] == "0.7"
    assert normalized["sizing"]["notional_sol"] == "0.05"
    assert normalized["execution"]["fee_bps"] == "30"


def test_contract_rejects_extra_fields_or_an_or_rule_language() -> None:
    payload = _payload()
    payload["future_policy"] = True
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PaperStrategySpec.model_validate(payload)

    with pytest.raises(ValidationError, match="Input should be 'and'"):
        _spec(entry={"operator": "or", "predicates": []})


def test_entry_predicates_are_discriminated_and_unique() -> None:
    with pytest.raises(ValidationError, match="Input tag 'text'"):
        _spec(
            entry={
                "predicates": [
                    {
                        "kind": "text",
                        "feature_key": "net_sol_flow",
                        "operator": "contains",
                        "value": "5",
                    }
                ]
            }
        )

    duplicate = _payload()["entry"]
    assert isinstance(duplicate, dict)
    duplicate["predicates"] = [duplicate["predicates"][0], duplicate["predicates"][0]]
    with pytest.raises(ValidationError, match="must use each feature once"):
        _spec(entry=duplicate)


@pytest.mark.parametrize(
    "levels, message",
    [
        (
            [
                {"price_multiple": "1.5", "fraction_of_initial_quantity": "0.2"},
                {"price_multiple": "1.2", "fraction_of_initial_quantity": "0.2"},
            ],
            "strictly increasing",
        ),
        (
            [
                {"price_multiple": "1.2", "fraction_of_initial_quantity": "0.5"},
                {"price_multiple": "1.5", "fraction_of_initial_quantity": "0.5"},
            ],
            "sum to less than one",
        ),
    ],
)
def test_take_profit_levels_preserve_an_ordered_trailing_remainder(
    levels: list[dict[str, str]],
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        _spec(
            exit={
                "hard_loss_fraction": "0.3",
                "take_profit_levels": levels,
                "trailing_drawdown_fraction": "0.2",
            }
        )


def test_fixed_position_size_cannot_exceed_portfolio_exposure() -> None:
    with pytest.raises(ValidationError, match="cannot exceed maximum gross exposure"):
        _spec(
            sizing={"notional_sol": "2"},
            portfolio_risk={
                "max_open_positions": 1,
                "max_gross_exposure_sol": "1",
                "max_daily_loss_sol": "0.5",
            },
        )


def test_semantic_validation_uses_catalog_type_range_and_caveats() -> None:
    spec = _spec(
        entry={
            "predicates": [
                {
                    "kind": "numeric",
                    "feature_key": "top_holder_share",
                    "operator": "lte",
                    "value": "2",
                },
                {
                    "kind": "numeric",
                    "feature_key": "creator_sold",
                    "operator": "gte",
                    "value": "0",
                },
                {
                    "kind": "boolean",
                    "feature_key": "not_ingested",
                    "operator": "eq",
                    "value": False,
                },
            ]
        }
    )

    result = validate_strategy_spec(spec)

    assert result.valid is False
    assert {issue.code for issue in result.errors} == {
        "entry_threshold_out_of_range",
        "entry_feature_type_mismatch",
        "unknown_entry_feature",
    }
    assert any(issue.code == "feature_caveat" for issue in result.warnings)
    assert any(issue.code == "uncalibrated_score" for issue in result.warnings)


def test_artifact_context_enforces_exact_model_contract_and_feature_subset() -> None:
    spec = _spec(
        entry={
            "predicates": [
                {
                    "kind": "numeric",
                    "feature_key": "net_sol_flow",
                    "operator": "gte",
                    "value": "5",
                },
                {
                    "kind": "numeric",
                    "feature_key": "trade_count",
                    "operator": "gte",
                    "value": "10",
                },
            ]
        }
    )

    compatible = validate_strategy_spec(
        spec,
        artifact=_artifact(selected_feature_keys=["net_sol_flow", "trade_count"]),
    )
    incompatible = validate_strategy_spec(
        spec,
        artifact=_artifact(
            feature_schema_version="future_schema",
            selected_feature_keys=["net_sol_flow"],
            score_semantics="calibrated_probability",
        ),
    )

    assert compatible.valid is True
    assert {issue.code for issue in incompatible.errors} == {
        "artifact_feature_schema_mismatch",
        "artifact_score_semantics_mismatch",
        "entry_feature_not_in_artifact",
    }


def test_capabilities_cover_catalog_and_publish_actual_safe_bounds() -> None:
    capabilities = PAPER_STRATEGY_CAPABILITIES
    features = {feature.key: feature for feature in capabilities.entry.features}

    assert set(features) == set(FEATURE_NAMES)
    assert capabilities.prediction.calibrated_probability is False
    assert capabilities.prediction.score_threshold.minimum_exclusive is True
    assert capabilities.prediction.score_threshold.maximum_exclusive is True
    assert features["top_holder_share"].threshold is not None
    assert features["top_holder_share"].threshold.maximum == Decimal("1")
    assert features["creator_sold"].operators == ["eq"]
    assert features["creator_sold"].threshold is None
    assert capabilities.exit.take_profit_fraction_sum_exclusive_maximum == Decimal("1")
    assert capabilities.execution.latency_seconds.maximum == 600


def test_hashes_normalize_decimal_spelling_and_bind_version_identity() -> None:
    first = _spec(prediction={"score_threshold": "0.7000"})
    second = _spec(prediction={"score_threshold": "0.7"})

    assert strategy_spec_hash(first) == strategy_spec_hash(second)
    first_version = strategy_version_fingerprint(
        first,
        strategy_id=STRATEGY_ID,
        version=1,
        artifact_fingerprint=ARTIFACT_FINGERPRINT,
    )
    assert first_version == strategy_version_fingerprint(
        second,
        strategy_id=STRATEGY_ID,
        version=1,
        artifact_fingerprint=ARTIFACT_FINGERPRINT,
    )
    assert first_version != strategy_version_fingerprint(
        second,
        strategy_id=STRATEGY_ID,
        version=2,
        artifact_fingerprint=ARTIFACT_FINGERPRINT,
    )
    assert first_version != strategy_version_fingerprint(
        second,
        strategy_id=UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd"),
        version=1,
        artifact_fingerprint=ARTIFACT_FINGERPRINT,
    )


def test_version_fingerprint_rejects_non_finalized_identity_shapes() -> None:
    with pytest.raises(ValueError, match="version must be positive"):
        strategy_version_fingerprint(
            _spec(),
            strategy_id=STRATEGY_ID,
            version=0,
            artifact_fingerprint=ARTIFACT_FINGERPRINT,
        )
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        strategy_version_fingerprint(
            _spec(),
            strategy_id=STRATEGY_ID,
            version=1,
            artifact_fingerprint="not-finalized",
        )
    with pytest.raises(TypeError, match="strategy ID must be a UUID"):
        strategy_version_fingerprint(
            _spec(),
            strategy_id="not-a-uuid",  # type: ignore[arg-type]
            version=1,
            artifact_fingerprint=ARTIFACT_FINGERPRINT,
        )
