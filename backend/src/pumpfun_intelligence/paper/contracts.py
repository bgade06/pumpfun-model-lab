"""Strict contracts for authoring immutable paper-strategy versions."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from pumpfun_intelligence.feature_catalog import (
    FEATURE_CATALOG_VERSION,
    FEATURE_SCHEMA_VERSION,
)

PAPER_STRATEGY_SCHEMA_VERSION = "paper_strategy_v1"
STRATEGY_FINGERPRINT_SCHEMA_VERSION = "paper_strategy_version_fingerprint_v1"
UNCALIBRATED_SCORE_SEMANTICS = "uncalibrated_logistic_score"


def _canonical_decimal(value: Decimal) -> Decimal:
    """Remove insignificant zeros before a value becomes persisted identity."""
    return Decimal(0) if value == 0 else value.normalize()


CanonicalDecimal = Annotated[Decimal, AfterValidator(_canonical_decimal)]
Score = Annotated[CanonicalDecimal, Field(gt=0, lt=1)]
PositiveSol = Annotated[CanonicalDecimal, Field(gt=0, le=Decimal("100000"))]
NonNegativeSol = Annotated[CanonicalDecimal, Field(ge=0, le=Decimal("100000"))]
Fraction = Annotated[CanonicalDecimal, Field(gt=0, lt=1)]
BasisPoints = Annotated[CanonicalDecimal, Field(ge=0, le=Decimal("5000"))]
PredicateNumber = Annotated[
    CanonicalDecimal,
    Field(ge=Decimal("-1000000000000"), le=Decimal("1000000000000")),
]


class StrategyContract(BaseModel):
    """Strict immutable base for persisted strategy contracts."""

    model_config = ConfigDict(
        allow_inf_nan=False,
        extra="forbid",
        frozen=True,
        validate_default=True,
    )


class PredictionRules(StrategyContract):
    """Deployment threshold; it is independent of training evaluation policy."""

    score_threshold: Score = Decimal("0.5")
    score_semantics: Literal["uncalibrated_logistic_score"] = UNCALIBRATED_SCORE_SEMANTICS


class NumericFeaturePredicate(StrategyContract):
    kind: Literal["numeric"] = "numeric"
    feature_key: str = Field(min_length=1, max_length=80)
    operator: Literal["gt", "gte", "lt", "lte"]
    value: PredicateNumber
    missing_value_behavior: Literal["reject"] = "reject"


class BooleanFeaturePredicate(StrategyContract):
    kind: Literal["boolean"] = "boolean"
    feature_key: str = Field(min_length=1, max_length=80)
    operator: Literal["eq"] = "eq"
    value: StrictBool
    missing_value_behavior: Literal["reject"] = "reject"


FeaturePredicate = Annotated[
    NumericFeaturePredicate | BooleanFeaturePredicate,
    Field(discriminator="kind"),
]


class EntryRules(StrategyContract):
    """All predicates must pass; v1 intentionally has no nested rule language."""

    operator: Literal["and"] = "and"
    predicates: list[FeaturePredicate] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def reject_duplicate_features(self) -> "EntryRules":
        keys = [predicate.feature_key for predicate in self.predicates]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ValueError(
                "entry predicates must use each feature once: " + ", ".join(duplicates)
            )
        return self


class FixedNotionalSizing(StrategyContract):
    type: Literal["fixed_notional_sol"] = "fixed_notional_sol"
    notional_sol: PositiveSol = Decimal("0.05")


class TakeProfitLevel(StrategyContract):
    price_multiple: Annotated[
        CanonicalDecimal,
        Field(gt=1, le=Decimal("1000")),
    ]
    fraction_of_initial_quantity: Fraction


class ExitRules(StrategyContract):
    hard_loss_fraction: Fraction = Decimal("0.3")
    take_profit_levels: list[TakeProfitLevel] = Field(min_length=1, max_length=8)
    trailing_activation: Literal["after_final_take_profit"] = "after_final_take_profit"
    trailing_drawdown_fraction: Fraction = Decimal("0.2")
    max_hold_seconds: int = Field(default=3600, ge=5, le=604800)

    @model_validator(mode="after")
    def preserve_a_trailing_quantity(self) -> "ExitRules":
        multiples = [level.price_multiple for level in self.take_profit_levels]
        if any(current <= previous for previous, current in zip(multiples, multiples[1:])):
            raise ValueError("take-profit price multiples must be strictly increasing")
        sold_fraction = sum(
            (level.fraction_of_initial_quantity for level in self.take_profit_levels),
            Decimal(0),
        )
        if sold_fraction >= 1:
            raise ValueError("take-profit fractions must sum to less than one")
        return self


class PortfolioRiskRules(StrategyContract):
    max_open_positions: int = Field(default=5, ge=1, le=1000)
    max_gross_exposure_sol: PositiveSol = Decimal("0.25")
    max_daily_loss_sol: PositiveSol = Decimal("0.1")
    minimum_cash_reserve_sol: NonNegativeSol = Decimal("0")


class ExecutionRules(StrategyContract):
    """Costs are assessed on every fill, including partial exits."""

    cost_model: Literal["per_fill_bps_plus_priority_fee_v1"] = "per_fill_bps_plus_priority_fee_v1"
    fee_bps: BasisPoints = Decimal("0")
    slippage_bps: BasisPoints = Decimal("150")
    priority_fee_sol: Annotated[
        CanonicalDecimal,
        Field(ge=0, le=Decimal("10")),
    ] = Decimal("0.0001")
    latency_model: Literal["fixed_seconds"] = "fixed_seconds"
    latency_seconds: int = Field(default=0, ge=0, le=600)
    reference_price_model: Literal["event_market_cap_fixed_supply_v1"] = (
        "event_market_cap_fixed_supply_v1"
    )


class PaperStrategySpec(StrategyContract):
    """Self-contained policy referenced by one immutable strategy version."""

    schema_version: Literal["paper_strategy_v1"] = PAPER_STRATEGY_SCHEMA_VERSION
    feature_catalog_version: Literal["feature_catalog_v2"] = FEATURE_CATALOG_VERSION
    feature_schema_version: Literal["causal_features_v1"] = FEATURE_SCHEMA_VERSION
    name: str = Field(min_length=1, max_length=120)
    model_artifact_id: UUID
    prediction: PredictionRules = Field(default_factory=PredictionRules)
    entry: EntryRules = Field(default_factory=EntryRules)
    sizing: FixedNotionalSizing = Field(default_factory=FixedNotionalSizing)
    exit: ExitRules
    portfolio_risk: PortfolioRiskRules = Field(default_factory=PortfolioRiskRules)
    execution: ExecutionRules = Field(default_factory=ExecutionRules)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("strategy name cannot be blank")
        return normalized

    @model_validator(mode="after")
    def bound_position_by_portfolio_exposure(self) -> "PaperStrategySpec":
        if self.sizing.notional_sol > self.portfolio_risk.max_gross_exposure_sol:
            raise ValueError("fixed notional cannot exceed maximum gross exposure")
        return self


class StrategyArtifactContext(StrategyContract):
    """Finalized artifact identity needed for pure compatibility validation."""

    model_artifact_id: UUID
    artifact_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    feature_catalog_version: str = Field(min_length=1, max_length=32)
    feature_schema_version: str = Field(min_length=1, max_length=32)
    selected_feature_keys: list[str] = Field(min_length=1)
    score_semantics: str = Field(min_length=1, max_length=64)

    @field_validator("selected_feature_keys")
    @classmethod
    def require_unique_features(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("artifact feature keys must be unique")
        return value


class StrategyValidationIssue(StrategyContract):
    code: str
    field: str
    message: str


class StrategyValidationResponse(StrategyContract):
    valid: bool
    errors: list[StrategyValidationIssue]
    warnings: list[StrategyValidationIssue]
    normalized_spec: PaperStrategySpec


class DecimalParameterCapability(StrategyContract):
    default: CanonicalDecimal | None
    minimum: CanonicalDecimal
    maximum: CanonicalDecimal
    minimum_exclusive: bool = False
    maximum_exclusive: bool = False
    step: CanonicalDecimal


class IntegerParameterCapability(StrategyContract):
    default: int
    minimum: int
    maximum: int
    step: int = 1


class EntryFeatureCapability(StrategyContract):
    key: str
    label: str
    description: str
    value_type: Literal["number", "boolean"]
    source: str
    nullable: bool
    unit: str | None
    caveat: str | None
    operators: list[str]
    threshold: DecimalParameterCapability | None = None


class PredictionCapabilities(StrategyContract):
    score_semantics: Literal["uncalibrated_logistic_score"]
    calibrated_probability: Literal[False] = False
    score_threshold: DecimalParameterCapability


class EntryCapabilities(StrategyContract):
    operators: list[Literal["and"]]
    missing_value_behaviors: list[Literal["reject"]]
    maximum_predicates: int
    features: list[EntryFeatureCapability]


class SizingCapabilities(StrategyContract):
    types: list[Literal["fixed_notional_sol"]]
    fixed_notional_sol: DecimalParameterCapability


class ExitCapabilities(StrategyContract):
    hard_loss_fraction: DecimalParameterCapability
    take_profit_price_multiple: DecimalParameterCapability
    take_profit_fraction: DecimalParameterCapability
    maximum_take_profit_levels: int
    take_profit_fraction_sum_exclusive_maximum: CanonicalDecimal
    trailing_activation: list[Literal["after_final_take_profit"]]
    trailing_drawdown_fraction: DecimalParameterCapability
    max_hold_seconds: IntegerParameterCapability


class PortfolioRiskCapabilities(StrategyContract):
    max_open_positions: IntegerParameterCapability
    max_gross_exposure_sol: DecimalParameterCapability
    max_daily_loss_sol: DecimalParameterCapability
    minimum_cash_reserve_sol: DecimalParameterCapability


class ExecutionCapabilities(StrategyContract):
    cost_models: list[Literal["per_fill_bps_plus_priority_fee_v1"]]
    fee_bps: DecimalParameterCapability
    slippage_bps: DecimalParameterCapability
    priority_fee_sol: DecimalParameterCapability
    latency_models: list[Literal["fixed_seconds"]]
    latency_seconds: IntegerParameterCapability
    reference_price_models: list[Literal["event_market_cap_fixed_supply_v1"]]


class PaperStrategyCapabilitiesResponse(StrategyContract):
    strategy_schema_version: str
    feature_catalog_version: str
    feature_schema_version: str
    prediction: PredictionCapabilities
    entry: EntryCapabilities
    sizing: SizingCapabilities
    exit: ExitCapabilities
    portfolio_risk: PortfolioRiskCapabilities
    execution: ExecutionCapabilities
