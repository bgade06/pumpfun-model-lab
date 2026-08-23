"""Capability-driven authoring for immutable artifact-bound paper strategies."""

from typing import Any
from uuid import uuid4

import streamlit as st

from components.feedback import render_api_error
from components.layout import evidence_identifier, page_header


def render(client: Any) -> None:
    page_header(
        "Strategy Builder",
        "Bind a finalized artifact to explicit entry, sizing, exit, cost, and risk rules.",
    )
    capabilities_result = client.strategy_capabilities()
    artifacts_result = client.list_model_artifacts(limit=100, offset=0)
    if not capabilities_result.ok:
        render_api_error(capabilities_result.error, context="Strategy capabilities")
        return
    if not artifacts_result.ok:
        render_api_error(artifacts_result.error, context="Model artifacts")
        return
    capabilities = capabilities_result.data or {}
    artifacts = list((artifacts_result.data or {}).get("items") or [])
    if not artifacts:
        st.info("Train and finalize a model artifact before defining a strategy.")
        return
    by_id = {str(item["id"]): item for item in artifacts}
    artifact_id = st.selectbox(
        "Model artifact",
        list(by_id),
        format_func=lambda value: (
            f"{by_id[value].get('model_family')} · {value[:8]} · "
            f"{len(by_id[value].get('selected_feature_keys') or [])} features"
        ),
    )
    artifact = by_id[artifact_id]
    st.warning("The model score is an uncalibrated ranking, not a graduation probability.")
    evidence_identifier("Artifact fingerprint", artifact.get("artifact_fingerprint"))

    feature_capabilities = {
        item["key"]: item
        for item in (capabilities.get("entry") or {}).get("features") or []
        if item["key"] in set(artifact.get("selected_feature_keys") or [])
    }
    with st.form("strategy_builder"):
        name = st.text_input("Strategy name", value="Forward launch strategy")
        prediction = capabilities.get("prediction") or {}
        score_threshold = _number(
            "Score threshold",
            prediction.get("score_threshold") or {},
            key="strategy_score_threshold",
        )
        filter_count = st.number_input(
            "Entry filters",
            min_value=0,
            max_value=min(5, len(feature_capabilities)),
            value=0,
            step=1,
        )
        predicates = _entry_predicates(feature_capabilities, int(filter_count))

        st.subheader("Sizing and portfolio risk")
        sizing = _number(
            "Fixed position size (SOL)",
            (capabilities.get("sizing") or {}).get("fixed_notional_sol") or {},
            key="strategy_position_size",
        )
        risk = capabilities.get("portfolio_risk") or {}
        risk_columns = st.columns(4)
        max_positions = int(
            _number(
                "Max open positions",
                risk.get("max_open_positions") or {},
                key="strategy_max_positions",
                column=risk_columns[0],
            )
        )
        max_exposure = _number(
            "Max exposure (SOL)",
            risk.get("max_gross_exposure_sol") or {},
            key="strategy_max_exposure",
            column=risk_columns[1],
        )
        max_daily_loss = _number(
            "Max daily loss (SOL)",
            risk.get("max_daily_loss_sol") or {},
            key="strategy_daily_loss",
            column=risk_columns[2],
        )
        minimum_cash = _number(
            "Min cash reserve (SOL)",
            risk.get("minimum_cash_reserve_sol") or {},
            key="strategy_cash_reserve",
            column=risk_columns[3],
        )

        st.subheader("Exit policy")
        exit_capabilities = capabilities.get("exit") or {}
        exit_columns = st.columns(4)
        hard_loss = _number(
            "Hard loss fraction",
            exit_capabilities.get("hard_loss_fraction") or {},
            key="strategy_hard_loss",
            column=exit_columns[0],
        )
        take_profit_multiple = _number(
            "Take-profit multiple",
            exit_capabilities.get("take_profit_price_multiple") or {},
            key="strategy_tp_multiple",
            column=exit_columns[1],
            fallback=1.5,
        )
        take_profit_fraction = _number(
            "Quantity fraction",
            exit_capabilities.get("take_profit_fraction") or {},
            key="strategy_tp_fraction",
            column=exit_columns[2],
            fallback=0.5,
        )
        trailing = _number(
            "Trailing drawdown",
            exit_capabilities.get("trailing_drawdown_fraction") or {},
            key="strategy_trailing",
            column=exit_columns[3],
        )
        max_hold = int(
            _number(
                "Maximum hold (seconds)",
                exit_capabilities.get("max_hold_seconds") or {},
                key="strategy_max_hold",
            )
        )

        st.subheader("Simulated execution costs")
        execution = capabilities.get("execution") or {}
        cost_columns = st.columns(4)
        fee_bps = _number(
            "Trading fee (bps)",
            execution.get("fee_bps") or {},
            key="strategy_fee",
            column=cost_columns[0],
        )
        slippage_bps = _number(
            "Slippage (bps)",
            execution.get("slippage_bps") or {},
            key="strategy_slippage",
            column=cost_columns[1],
        )
        priority_fee = _number(
            "Priority fee (SOL)",
            execution.get("priority_fee_sol") or {},
            key="strategy_priority_fee",
            column=cost_columns[2],
        )
        latency = int(
            _number(
                "Latency (seconds)",
                execution.get("latency_seconds") or {},
                key="strategy_latency",
                column=cost_columns[3],
            )
        )
        submitted = st.form_submit_button("Create immutable strategy", type="primary")

    if submitted:
        spec = {
            "name": name,
            "model_artifact_id": artifact_id,
            "prediction": {"score_threshold": str(score_threshold)},
            "entry": {"operator": "and", "predicates": predicates},
            "sizing": {"type": "fixed_notional_sol", "notional_sol": str(sizing)},
            "exit": {
                "hard_loss_fraction": str(hard_loss),
                "take_profit_levels": [
                    {
                        "price_multiple": str(take_profit_multiple),
                        "fraction_of_initial_quantity": str(take_profit_fraction),
                    }
                ],
                "trailing_drawdown_fraction": str(trailing),
                "max_hold_seconds": max_hold,
            },
            "portfolio_risk": {
                "max_open_positions": max_positions,
                "max_gross_exposure_sol": str(max_exposure),
                "max_daily_loss_sol": str(max_daily_loss),
                "minimum_cash_reserve_sol": str(minimum_cash),
            },
            "execution": {
                "fee_bps": str(fee_bps),
                "slippage_bps": str(slippage_bps),
                "priority_fee_sol": str(priority_fee),
                "latency_seconds": latency,
            },
        }
        request_id = st.session_state.setdefault("strategy_request_id", str(uuid4()))
        result = client.create_strategy(request_id, spec)
        if result.ok:
            st.session_state["strategy_request_id"] = str(uuid4())
            version = (result.data or {}).get("version") or {}
            st.success(f"Strategy version {version.get('version', 1)} created.")
            evidence_identifier("Strategy version ID", version.get("id"))
        else:
            render_api_error(result.error, context="Strategy creation")

    st.divider()
    _render_existing(client)


def _entry_predicates(features: dict[str, dict[str, Any]], count: int) -> list[dict[str, Any]]:
    predicates = []
    keys = list(features)
    for index in range(count):
        columns = st.columns([2, 1, 1])
        key = columns[0].selectbox(
            f"Filter {index + 1} feature",
            keys,
            key=f"strategy_filter_feature_{index}",
        )
        capability = features[key]
        operator = columns[1].selectbox(
            f"Filter {index + 1} operator",
            capability.get("operators") or [],
            key=f"strategy_filter_operator_{index}",
        )
        if capability.get("value_type") == "boolean":
            value = columns[2].checkbox(
                f"Filter {index + 1} value",
                key=f"strategy_filter_value_{index}",
            )
            kind = "boolean"
        else:
            value = _number(
                f"Filter {index + 1} value",
                capability.get("threshold") or {},
                key=f"strategy_filter_value_{index}",
                column=columns[2],
                fallback=0.0,
            )
            kind = "numeric"
        predicates.append(
            {
                "kind": kind,
                "feature_key": key,
                "operator": operator,
                "value": value if kind == "boolean" else str(value),
            }
        )
    return predicates


def _number(
    label: str,
    capability: dict[str, Any],
    *,
    key: str,
    column: Any = st,
    fallback: float = 0.0,
) -> float:
    default = capability.get("default")
    value = float(default if default is not None else fallback)
    minimum = float(capability.get("minimum", value))
    maximum = float(capability.get("maximum", max(value, minimum + 1)))
    step = float(capability.get("step", 1))
    return float(
        column.number_input(
            label,
            min_value=minimum,
            max_value=maximum,
            value=min(max(value, minimum), maximum),
            step=step,
            key=key,
        )
    )


def _render_existing(client: Any) -> None:
    result = client.list_strategies(limit=100, offset=0)
    if not result.ok:
        render_api_error(result.error, context="Existing strategies")
        return
    items = list((result.data or {}).get("items") or [])
    st.subheader("Existing strategy families")
    if not items:
        st.info("No strategies have been created yet.")
        return
    st.dataframe(items, use_container_width=True, hide_index=True)
