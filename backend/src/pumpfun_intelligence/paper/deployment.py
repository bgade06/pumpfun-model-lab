"""Pure lifecycle and gate evaluation for forward paper deployments."""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any

from pumpfun_intelligence.paper.contracts import (
    BooleanFeaturePredicate,
    NumericFeaturePredicate,
    PaperStrategySpec,
)

BASIS_POINTS = Decimal("10000")
PAPER_DECISION_SCHEMA_VERSION = "paper_decision_v1"


class PaperRunStatus(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"


ALLOWED_TRANSITIONS = {
    PaperRunStatus.DRAFT: {PaperRunStatus.ACTIVE},
    PaperRunStatus.ACTIVE: {PaperRunStatus.PAUSED, PaperRunStatus.STOPPING},
    PaperRunStatus.PAUSED: {PaperRunStatus.ACTIVE, PaperRunStatus.STOPPING},
    PaperRunStatus.STOPPING: {PaperRunStatus.STOPPED},
    PaperRunStatus.STOPPED: set(),
}


class PaperRunTransitionError(ValueError):
    pass


def require_transition(current: str, target: str) -> None:
    """Keep command semantics identical in services, tests, and workers."""
    try:
        source = PaperRunStatus(current)
        destination = PaperRunStatus(target)
    except ValueError as exc:
        raise PaperRunTransitionError(f"unsupported paper run status: {exc}") from exc
    if destination not in ALLOWED_TRANSITIONS[source]:
        raise PaperRunTransitionError(f"cannot transition paper run from {current} to {target}")


@dataclass(frozen=True, slots=True)
class PortfolioRiskState:
    cash_balance_sol: Decimal
    gross_exposure_sol: Decimal
    open_position_count: int
    daily_loss_sol: Decimal
    mint_already_open: bool


@dataclass(frozen=True, slots=True)
class DataHealthState:
    healthy: bool
    evidence: dict[str, Any]


@dataclass(frozen=True, slots=True)
class GateResult:
    gate: str
    passed: bool
    code: str
    observed: Any
    required: Any

    def as_payload(self) -> dict[str, Any]:
        return {
            "gate": self.gate,
            "passed": self.passed,
            "code": self.code,
            "observed": self.observed,
            "required": self.required,
        }


def evaluate_entry_gates(
    *,
    strategy: PaperStrategySpec,
    feature_values: dict[str, Any],
    score: Decimal,
    risk: PortfolioRiskState,
    data_health: DataHealthState,
) -> tuple[GateResult, ...]:
    """Evaluate every model, feature, portfolio, and feed gate without side effects."""
    results = [
        GateResult(
            gate="model_score",
            passed=score >= strategy.prediction.score_threshold,
            code="score_below_threshold",
            observed=str(score),
            required=str(strategy.prediction.score_threshold),
        )
    ]
    for predicate in strategy.entry.predicates:
        actual = feature_values.get(predicate.feature_key)
        passed = _predicate_passes(predicate, actual)
        results.append(
            GateResult(
                gate=f"feature:{predicate.feature_key}",
                passed=passed,
                code=("missing_entry_feature" if actual is None else "entry_predicate_failed"),
                observed=actual,
                required=predicate.model_dump(mode="json"),
            )
        )

    sizing = strategy.sizing.notional_sol
    execution = strategy.execution
    estimated_fees = sizing * execution.fee_bps / BASIS_POINTS + execution.priority_fee_sol
    projected_cash = risk.cash_balance_sol - sizing - estimated_fees
    limits = strategy.portfolio_risk
    results.extend(
        (
            GateResult(
                gate="data_health",
                passed=data_health.healthy,
                code="data_health_unavailable",
                observed=data_health.evidence,
                required={"healthy": True},
            ),
            GateResult(
                gate="duplicate_position",
                passed=not risk.mint_already_open,
                code="position_already_open",
                observed=risk.mint_already_open,
                required=False,
            ),
            GateResult(
                gate="max_open_positions",
                passed=risk.open_position_count < limits.max_open_positions,
                code="max_open_positions_reached",
                observed=risk.open_position_count,
                required=limits.max_open_positions,
            ),
            GateResult(
                gate="max_gross_exposure",
                passed=(risk.gross_exposure_sol + sizing) <= limits.max_gross_exposure_sol,
                code="max_gross_exposure_reached",
                observed=str(risk.gross_exposure_sol + sizing),
                required=str(limits.max_gross_exposure_sol),
            ),
            GateResult(
                gate="minimum_cash_reserve",
                passed=projected_cash >= limits.minimum_cash_reserve_sol,
                code="minimum_cash_reserve_breached",
                observed=str(projected_cash),
                required=str(limits.minimum_cash_reserve_sol),
            ),
            GateResult(
                gate="max_daily_loss",
                passed=risk.daily_loss_sol < limits.max_daily_loss_sol,
                code="max_daily_loss_reached",
                observed=str(risk.daily_loss_sol),
                required=str(limits.max_daily_loss_sol),
            ),
        )
    )
    return tuple(results)


def rejection_codes(results: tuple[GateResult, ...]) -> list[str]:
    """Return stable, de-duplicated reasons in evaluation order."""
    return list(dict.fromkeys(result.code for result in results if not result.passed))


def _predicate_passes(
    predicate: NumericFeaturePredicate | BooleanFeaturePredicate,
    actual: Any,
) -> bool:
    if actual is None:
        return False
    if isinstance(predicate, BooleanFeaturePredicate):
        return type(actual) is bool and actual is predicate.value
    if isinstance(actual, bool) or not isinstance(actual, (int, float, Decimal)):
        return False
    value = Decimal(str(actual))
    return {
        "gt": value > predicate.value,
        "gte": value >= predicate.value,
        "lt": value < predicate.value,
        "lte": value <= predicate.value,
    }[predicate.operator]
