"""Pure capability, validation, and identity logic for paper strategies."""

import re
from decimal import Decimal
from types import MappingProxyType
from uuid import UUID

from pumpfun_intelligence.experiments.fingerprint import canonicalize, fingerprint_json
from pumpfun_intelligence.feature_catalog import (
    BOOL_FEATURE_KEYS,
    FEATURE_CATALOG_VERSION,
    FEATURE_DEFINITIONS,
    FEATURE_SCHEMA_VERSION,
    FEATURES_BY_KEY,
)
from pumpfun_intelligence.paper.contracts import (
    STRATEGY_FINGERPRINT_SCHEMA_VERSION,
    UNCALIBRATED_SCORE_SEMANTICS,
    BooleanFeaturePredicate,
    DecimalParameterCapability,
    EntryCapabilities,
    EntryFeatureCapability,
    ExecutionCapabilities,
    ExitCapabilities,
    IntegerParameterCapability,
    NumericFeaturePredicate,
    PaperStrategyCapabilitiesResponse,
    PaperStrategySpec,
    PortfolioRiskCapabilities,
    PredictionCapabilities,
    SizingCapabilities,
    StrategyArtifactContext,
    StrategyValidationIssue,
    StrategyValidationResponse,
)

_NUMERIC_OPERATORS = ["gt", "gte", "lt", "lte"]
_BOOLEAN_OPERATORS = ["eq"]

# Invariant: entry thresholds use documented feature-domain bounds, not arbitrary floats.
_NUMERIC_FEATURE_RANGES = MappingProxyType(
    {
        "creator_prior_launches": (Decimal("0"), Decimal("1000000"), Decimal("1")),
        "creator_prior_graduates": (Decimal("0"), Decimal("1000000"), Decimal("1")),
        "initial_market_cap_sol": (Decimal("0"), Decimal("1000000000"), Decimal("0.01")),
        "data_completeness": (Decimal("0"), Decimal("1"), Decimal("0.01")),
        "trade_count": (Decimal("0"), Decimal("1000000000"), Decimal("1")),
        "buy_count": (Decimal("0"), Decimal("1000000000"), Decimal("1")),
        "sell_count": (Decimal("0"), Decimal("1000000000"), Decimal("1")),
        "net_sol_flow": (
            Decimal("-1000000000000"),
            Decimal("1000000000000"),
            Decimal("0.01"),
        ),
        "sol_volume": (Decimal("0"), Decimal("1000000000000"), Decimal("0.01")),
        "unique_wallets": (Decimal("0"), Decimal("1000000000"), Decimal("1")),
        "estimated_holders": (Decimal("0"), Decimal("1000000000"), Decimal("1")),
        "top_holder_share": (Decimal("0"), Decimal("1"), Decimal("0.01")),
        "latest_market_cap_sol": (
            Decimal("0"),
            Decimal("1000000000"),
            Decimal("0.01"),
        ),
        "market_cap_growth": (Decimal("0"), Decimal("1000000000"), Decimal("0.01")),
        "latest_bonding_curve_progress": (
            Decimal("0"),
            Decimal("1"),
            Decimal("0.01"),
        ),
    }
)


def _decimal_capability(
    *,
    default: str | None,
    minimum: str,
    maximum: str,
    step: str,
    minimum_exclusive: bool = False,
    maximum_exclusive: bool = False,
) -> DecimalParameterCapability:
    return DecimalParameterCapability(
        default=Decimal(default) if default is not None else None,
        minimum=Decimal(minimum),
        maximum=Decimal(maximum),
        minimum_exclusive=minimum_exclusive,
        maximum_exclusive=maximum_exclusive,
        step=Decimal(step),
    )


def _entry_feature_capabilities() -> list[EntryFeatureCapability]:
    capabilities = []
    for definition in FEATURE_DEFINITIONS:
        threshold = None
        operators = _BOOLEAN_OPERATORS
        if definition.value_type == "number":
            minimum, maximum, step = _NUMERIC_FEATURE_RANGES[definition.key]
            threshold = DecimalParameterCapability(
                default=None,
                minimum=minimum,
                maximum=maximum,
                step=step,
            )
            operators = _NUMERIC_OPERATORS
        capabilities.append(
            EntryFeatureCapability(
                key=definition.key,
                label=definition.label,
                description=definition.description,
                value_type=definition.value_type,
                source=definition.source,
                nullable=definition.nullable,
                unit=definition.unit,
                caveat=definition.caveat,
                operators=list(operators),
                threshold=threshold,
            )
        )
    return capabilities


PAPER_STRATEGY_CAPABILITIES = PaperStrategyCapabilitiesResponse(
    strategy_schema_version="paper_strategy_v1",
    feature_catalog_version=FEATURE_CATALOG_VERSION,
    feature_schema_version=FEATURE_SCHEMA_VERSION,
    prediction=PredictionCapabilities(
        score_semantics=UNCALIBRATED_SCORE_SEMANTICS,
        score_threshold=_decimal_capability(
            default="0.5",
            minimum="0",
            maximum="1",
            step="0.01",
            minimum_exclusive=True,
            maximum_exclusive=True,
        ),
    ),
    entry=EntryCapabilities(
        operators=["and"],
        missing_value_behaviors=["reject"],
        maximum_predicates=32,
        features=_entry_feature_capabilities(),
    ),
    sizing=SizingCapabilities(
        types=["fixed_notional_sol"],
        fixed_notional_sol=_decimal_capability(
            default="0.05",
            minimum="0",
            maximum="100000",
            step="0.001",
            minimum_exclusive=True,
        ),
    ),
    exit=ExitCapabilities(
        hard_loss_fraction=_decimal_capability(
            default="0.3",
            minimum="0",
            maximum="1",
            step="0.01",
            minimum_exclusive=True,
            maximum_exclusive=True,
        ),
        take_profit_price_multiple=_decimal_capability(
            default=None,
            minimum="1",
            maximum="1000",
            step="0.01",
            minimum_exclusive=True,
        ),
        take_profit_fraction=_decimal_capability(
            default=None,
            minimum="0",
            maximum="1",
            step="0.01",
            minimum_exclusive=True,
            maximum_exclusive=True,
        ),
        maximum_take_profit_levels=8,
        take_profit_fraction_sum_exclusive_maximum=Decimal("1"),
        trailing_activation=["after_final_take_profit"],
        trailing_drawdown_fraction=_decimal_capability(
            default="0.2",
            minimum="0",
            maximum="1",
            step="0.01",
            minimum_exclusive=True,
            maximum_exclusive=True,
        ),
        max_hold_seconds=IntegerParameterCapability(
            default=3600,
            minimum=5,
            maximum=604800,
        ),
    ),
    portfolio_risk=PortfolioRiskCapabilities(
        max_open_positions=IntegerParameterCapability(
            default=5,
            minimum=1,
            maximum=1000,
        ),
        max_gross_exposure_sol=_decimal_capability(
            default="0.25",
            minimum="0",
            maximum="100000",
            step="0.01",
            minimum_exclusive=True,
        ),
        max_daily_loss_sol=_decimal_capability(
            default="0.1",
            minimum="0",
            maximum="100000",
            step="0.01",
            minimum_exclusive=True,
        ),
        minimum_cash_reserve_sol=_decimal_capability(
            default="0",
            minimum="0",
            maximum="100000",
            step="0.01",
        ),
    ),
    execution=ExecutionCapabilities(
        cost_models=["per_fill_bps_plus_priority_fee_v1"],
        fee_bps=_decimal_capability(
            default="0",
            minimum="0",
            maximum="5000",
            step="1",
        ),
        slippage_bps=_decimal_capability(
            default="150",
            minimum="0",
            maximum="5000",
            step="1",
        ),
        priority_fee_sol=_decimal_capability(
            default="0.0001",
            minimum="0",
            maximum="10",
            step="0.000001",
        ),
        latency_models=["fixed_seconds"],
        latency_seconds=IntegerParameterCapability(
            default=0,
            minimum=0,
            maximum=600,
        ),
        reference_price_models=["event_market_cap_fixed_supply_v1"],
    ),
)


def normalized_strategy_spec(spec: PaperStrategySpec) -> dict[str, object]:
    """Return JSON-safe identity data with Decimal values encoded as strings."""
    normalized = canonicalize(spec.model_dump(mode="python"))
    if not isinstance(normalized, dict):
        raise TypeError("normalized strategy specifications must be objects")
    return normalized


def strategy_spec_hash(spec: PaperStrategySpec) -> str:
    """Hash the complete normalized authoring contract."""
    return fingerprint_json(normalized_strategy_spec(spec))


def strategy_version_fingerprint(
    spec: PaperStrategySpec,
    *,
    strategy_id: UUID,
    version: int,
    artifact_fingerprint: str,
) -> str:
    """Bind a sequential strategy version to exact strategy and artifact content."""
    if not isinstance(strategy_id, UUID):
        raise TypeError("strategy ID must be a UUID")
    if type(version) is not int or version < 1:
        raise ValueError("strategy version must be positive")
    if (
        not isinstance(artifact_fingerprint, str)
        or re.fullmatch(r"[0-9a-f]{64}", artifact_fingerprint) is None
    ):
        raise ValueError("artifact fingerprint must be a lowercase SHA-256 digest")
    return fingerprint_json(
        {
            "fingerprint_schema_version": STRATEGY_FINGERPRINT_SCHEMA_VERSION,
            "strategy_id": strategy_id,
            "version": version,
            "model_artifact_id": spec.model_artifact_id,
            "artifact_fingerprint": artifact_fingerprint,
            "spec_hash": strategy_spec_hash(spec),
        }
    )


def validate_strategy_spec(
    spec: PaperStrategySpec,
    *,
    artifact: StrategyArtifactContext | None = None,
) -> StrategyValidationResponse:
    """Validate catalog predicates and optional finalized-artifact compatibility."""
    errors: list[StrategyValidationIssue] = []
    warnings = [
        StrategyValidationIssue(
            code="uncalibrated_score",
            field="prediction.score_threshold",
            message=(
                "The model output is an uncalibrated ranking score, not a natural "
                "graduation probability."
            ),
        )
    ]

    for index, predicate in enumerate(spec.entry.predicates):
        field = f"entry.predicates.{index}"
        definition = FEATURES_BY_KEY.get(predicate.feature_key)
        if definition is None:
            errors.append(
                StrategyValidationIssue(
                    code="unknown_entry_feature",
                    field=f"{field}.feature_key",
                    message=f"Unknown feature key: {predicate.feature_key}",
                )
            )
            continue

        expected_kind = "boolean" if predicate.feature_key in BOOL_FEATURE_KEYS else "numeric"
        if predicate.kind != expected_kind:
            errors.append(
                StrategyValidationIssue(
                    code="entry_feature_type_mismatch",
                    field=f"{field}.kind",
                    message=(
                        f"{predicate.feature_key} requires a {expected_kind} predicate, "
                        f"not {predicate.kind}."
                    ),
                )
            )
        elif isinstance(predicate, NumericFeaturePredicate):
            minimum, maximum, _step = _NUMERIC_FEATURE_RANGES[predicate.feature_key]
            if not minimum <= predicate.value <= maximum:
                errors.append(
                    StrategyValidationIssue(
                        code="entry_threshold_out_of_range",
                        field=f"{field}.value",
                        message=(
                            f"{predicate.feature_key} thresholds must be between "
                            f"{minimum} and {maximum}."
                        ),
                    )
                )
        elif not isinstance(predicate, BooleanFeaturePredicate):
            raise TypeError("unsupported feature predicate contract")

        if definition.caveat:
            warnings.append(
                StrategyValidationIssue(
                    code="feature_caveat",
                    field=field,
                    message=definition.caveat,
                )
            )

    if artifact is not None:
        _validate_artifact_compatibility(spec, artifact, errors)

    return StrategyValidationResponse(
        valid=not errors,
        errors=errors,
        warnings=warnings,
        normalized_spec=spec,
    )


def _validate_artifact_compatibility(
    spec: PaperStrategySpec,
    artifact: StrategyArtifactContext,
    errors: list[StrategyValidationIssue],
) -> None:
    comparisons = (
        (
            spec.model_artifact_id == artifact.model_artifact_id,
            "artifact_id_mismatch",
            "model_artifact_id",
            "The strategy references a different model artifact.",
        ),
        (
            spec.feature_catalog_version == artifact.feature_catalog_version,
            "artifact_feature_catalog_mismatch",
            "feature_catalog_version",
            "The strategy and artifact use different feature catalogs.",
        ),
        (
            spec.feature_schema_version == artifact.feature_schema_version,
            "artifact_feature_schema_mismatch",
            "feature_schema_version",
            "The strategy and artifact use different feature schemas.",
        ),
        (
            spec.prediction.score_semantics == artifact.score_semantics,
            "artifact_score_semantics_mismatch",
            "prediction.score_semantics",
            "The strategy and artifact use different score semantics.",
        ),
    )
    for matches, code, field, message in comparisons:
        if not matches:
            errors.append(
                StrategyValidationIssue(
                    code=code,
                    field=field,
                    message=message,
                )
            )

    selected = set(artifact.selected_feature_keys)
    unsupported = sorted(
        {
            predicate.feature_key
            for predicate in spec.entry.predicates
            if predicate.feature_key not in selected
        }
    )
    if unsupported:
        errors.append(
            StrategyValidationIssue(
                code="entry_feature_not_in_artifact",
                field="entry.predicates",
                message=(
                    "Entry predicates must use features materialized for the artifact: "
                    + ", ".join(unsupported)
                ),
            )
        )
