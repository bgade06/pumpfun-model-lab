"""Pure acceptance checks for lifecycle and mandatory paper-entry gates."""

from decimal import Decimal
from uuid import uuid4

import pytest

from pumpfun_intelligence.paper.contracts import PaperStrategySpec
from pumpfun_intelligence.paper.deployment import (
    DataHealthState,
    PaperRunTransitionError,
    PortfolioRiskState,
    evaluate_entry_gates,
    rejection_codes,
    require_transition,
)


def _strategy() -> PaperStrategySpec:
    return PaperStrategySpec.model_validate(
        {
            "name": "Forward launch test",
            "model_artifact_id": str(uuid4()),
            "prediction": {"score_threshold": "0.7"},
            "entry": {
                "predicates": [
                    {
                        "kind": "numeric",
                        "feature_key": "net_sol_flow",
                        "operator": "gte",
                        "value": "5",
                    },
                    {
                        "kind": "boolean",
                        "feature_key": "creator_sold",
                        "operator": "eq",
                        "value": False,
                    },
                ]
            },
            "sizing": {"notional_sol": "1"},
            "exit": {
                "hard_loss_fraction": "0.3",
                "take_profit_levels": [
                    {
                        "price_multiple": "1.5",
                        "fraction_of_initial_quantity": "0.4",
                    }
                ],
                "trailing_drawdown_fraction": "0.2",
                "max_hold_seconds": 3600,
            },
            "portfolio_risk": {
                "max_open_positions": 2,
                "max_gross_exposure_sol": "2",
                "max_daily_loss_sol": "0.5",
                "minimum_cash_reserve_sol": "1",
            },
            "execution": {
                "fee_bps": "100",
                "slippage_bps": "100",
                "priority_fee_sol": "0.01",
            },
        }
    )


def test_lifecycle_allows_only_safe_forward_transitions() -> None:
    for current, target in (
        ("draft", "active"),
        ("active", "paused"),
        ("paused", "active"),
        ("active", "stopping"),
        ("paused", "stopping"),
        ("stopping", "stopped"),
    ):
        require_transition(current, target)

    with pytest.raises(PaperRunTransitionError):
        require_transition("paused", "stopped")
    with pytest.raises(PaperRunTransitionError):
        require_transition("stopped", "active")


def test_all_model_feature_health_and_portfolio_gates_can_pass() -> None:
    results = evaluate_entry_gates(
        strategy=_strategy(),
        feature_values={"net_sol_flow": 6, "creator_sold": False},
        score=Decimal("0.8"),
        risk=PortfolioRiskState(
            cash_balance_sol=Decimal("3"),
            gross_exposure_sol=Decimal("0.5"),
            open_position_count=1,
            daily_loss_sol=Decimal("0.1"),
            mint_already_open=False,
        ),
        data_health=DataHealthState(healthy=True, evidence={"coverage_id": 1}),
    )

    assert all(result.passed for result in results)
    assert rejection_codes(results) == []


def test_missing_inputs_and_each_runtime_limit_fail_closed() -> None:
    results = evaluate_entry_gates(
        strategy=_strategy(),
        feature_values={"net_sol_flow": None, "creator_sold": True},
        score=Decimal("0.6"),
        risk=PortfolioRiskState(
            cash_balance_sol=Decimal("1"),
            gross_exposure_sol=Decimal("2"),
            open_position_count=2,
            daily_loss_sol=Decimal("0.5"),
            mint_already_open=True,
        ),
        data_health=DataHealthState(healthy=False, evidence={"coverage_id": None}),
    )

    assert set(rejection_codes(results)) == {
        "score_below_threshold",
        "missing_entry_feature",
        "entry_predicate_failed",
        "data_health_unavailable",
        "position_already_open",
        "max_open_positions_reached",
        "max_gross_exposure_reached",
        "minimum_cash_reserve_breached",
        "max_daily_loss_reached",
    }
