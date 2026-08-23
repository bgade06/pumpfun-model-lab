"""Capability-driven experiment validation and submission page."""

import hashlib
import json
from collections.abc import Callable, Mapping, MutableMapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import uuid4

import streamlit as st

from components.feedback import render_api_error
from components.layout import page_header

_STATE_PREFIX = "experiment_builder"


def build_experiment_spec(
    *,
    capabilities: Mapping[str, Any],
    name: str,
    training_start: datetime,
    training_end: datetime,
    observation_horizon_seconds: int,
    minimum_completeness: float,
    features: list[str],
    family: str,
    class_weighting: str,
    calibration: str,
    missing_value_strategy: str,
    random_seed: int,
    epochs: int,
    learning_rate: float,
    l2: float,
    split: str,
    validation_fraction: float,
    test_fraction: float,
    decision_threshold: float,
) -> dict[str, Any]:
    """Build only fields advertised by the versioned backend contract."""

    return {
        "schema_version": capabilities["experiment_schema_version"],
        "feature_catalog_version": capabilities["feature_catalog_version"],
        "feature_schema_version": capabilities["feature_schema_version"],
        "name": name.strip(),
        "dataset": {
            "training_start": training_start.astimezone(UTC).isoformat(),
            "training_end": training_end.astimezone(UTC).isoformat(),
            "observation_horizon_seconds": observation_horizon_seconds,
            "target": dict(capabilities["supported_target"]),
            "minimum_completeness": minimum_completeness,
        },
        "features": list(features),
        "model": {
            "family": family,
            "class_weighting": class_weighting,
            "calibration": calibration,
            "missing_value_strategy": missing_value_strategy,
            "random_seed": random_seed,
            "hyperparameters": {
                "epochs": epochs,
                "learning_rate": learning_rate,
                "l2": l2,
            },
        },
        "evaluation": {
            "split": split,
            "validation_fraction": validation_fraction,
            "test_fraction": test_fraction,
            "decision_threshold": decision_threshold,
        },
    }


def draft_fingerprint(spec: Mapping[str, Any]) -> str:
    payload = json.dumps(spec, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def submission_identity(
    spec: Mapping[str, Any],
    state: MutableMapping[str, Any],
) -> str:
    """Keep one request ID for retries of the exact normalized specification."""

    fingerprint = draft_fingerprint(spec)
    if state.get(f"{_STATE_PREFIX}_fingerprint") != fingerprint:
        state[f"{_STATE_PREFIX}_fingerprint"] = fingerprint
        state[f"{_STATE_PREFIX}_request_id"] = str(uuid4())
    return str(state[f"{_STATE_PREFIX}_request_id"])


def _utc(date_value: date, time_value: time) -> datetime:
    return datetime.combine(date_value, time_value, tzinfo=UTC)


def _number_input(label: str, metadata: Mapping[str, Any], *, key: str) -> int | float:
    default = metadata["default"]
    integer = isinstance(default, int) and not isinstance(default, bool)
    minimum = metadata["minimum"]
    maximum = metadata["maximum"]
    step = metadata["step"]
    if metadata.get("minimum_exclusive"):
        minimum += step
    if metadata.get("maximum_exclusive"):
        maximum -= step
    help_text = None
    if metadata.get("minimum_exclusive") or metadata.get("maximum_exclusive"):
        left = "(" if metadata.get("minimum_exclusive") else "["
        right = ")" if metadata.get("maximum_exclusive") else "]"
        help_text = f"Accepted interval: {left}{metadata['minimum']}, {metadata['maximum']}{right}"
    value = st.number_input(
        label,
        min_value=int(minimum) if integer else float(minimum),
        max_value=int(maximum) if integer else float(maximum),
        value=int(default) if integer else float(default),
        step=int(step) if integer else float(step),
        key=key,
        help=help_text,
    )
    return int(value) if integer else float(value)


def _render_validation(validation: Mapping[str, Any]) -> None:
    if validation.get("valid"):
        st.success("The normalized specification is executable.")
    else:
        st.error("The backend rejected this specification.")
    for issue in validation.get("errors") or []:
        st.error(f"{issue.get('field')}: {issue.get('message')}")
    warnings = validation.get("warnings") or []
    if warnings:
        with st.expander(f"Warnings and data limitations ({len(warnings)})", expanded=True):
            for issue in warnings:
                st.warning(f"{issue.get('field')}: {issue.get('message')}")


def render(
    client: Any,
    *,
    open_run: Callable[[str], None] | None = None,
) -> None:
    page_header(
        "Experiment Builder",
        "Define a fixed-horizon dataset and deterministic baseline without writing model code.",
    )
    capability_result = client.experiment_capabilities()
    if not capability_result.ok:
        render_api_error(capability_result.error, context="Experiment capabilities")
        return
    capabilities = capability_result.data or {}
    numeric = capabilities.get("numeric_parameters")
    if not isinstance(numeric, dict):
        st.error("The backend capability contract is older than this experiment builder.")
        return
    required_choices = (
        "observation_horizons_seconds",
        "model_families",
        "class_weightings",
        "calibrations",
        "missing_value_strategies",
        "evaluation_splits",
    )
    missing_choices = [key for key in required_choices if not capabilities.get(key)]
    if missing_choices:
        st.error("The backend currently exposes no executable experiment configuration.")
        st.caption("Missing capability choices: " + ", ".join(missing_choices))
        return

    target_seconds = int(capabilities["supported_target"]["horizon_seconds"])
    default_end = (datetime.now(UTC) - timedelta(seconds=target_seconds, minutes=5)).replace(
        second=0,
        microsecond=0,
    )
    default_start = default_end - timedelta(days=30)

    observation_horizons = capabilities["observation_horizons_seconds"]
    observation_horizon = st.selectbox(
        "Observation horizon",
        options=observation_horizons,
        index=observation_horizons.index(60) if 60 in observation_horizons else 0,
        format_func=lambda value: f"{value} seconds after launch",
        help=(
            "Every selected feature is reconstructed using only information available "
            "by this point."
        ),
    )
    feature_definitions = capabilities.get("features") or []
    eligible = [
        item
        for item in feature_definitions
        if int(item.get("minimum_observation_seconds", 0)) <= int(observation_horizon)
    ]
    eligible_keys = [str(item["key"]) for item in eligible]
    if not eligible_keys:
        st.error("No selectable features are available at this observation horizon.")
        return
    feature_by_key = {str(item["key"]): item for item in eligible}
    feature_state_key = f"{_STATE_PREFIX}_features"
    remembered = st.session_state.get(feature_state_key)
    if remembered is not None:
        st.session_state[feature_state_key] = [key for key in remembered if key in eligible_keys]
    feature_default = eligible_keys if remembered is None else None

    with st.form("experiment_specification"):
        st.subheader("Historical dataset")
        name = st.text_input("Run name", value="Graduation baseline")
        start_columns = st.columns(2)
        start_date = start_columns[0].date_input("Training start date", value=default_start.date())
        start_time = start_columns[1].time_input(
            "Training start time (UTC)", value=default_start.time()
        )
        end_columns = st.columns(2)
        end_date = end_columns[0].date_input("Training end date", value=default_end.date())
        end_time = end_columns[1].time_input("Training end time (UTC)", value=default_end.time())
        minimum_completeness = _number_input(
            "Minimum row completeness",
            numeric["dataset"]["minimum_completeness"],
            key=f"{_STATE_PREFIX}_minimum_completeness",
        )
        features = st.multiselect(
            "Features",
            options=eligible_keys,
            default=feature_default,
            key=feature_state_key,
            format_func=lambda key: feature_by_key[key]["label"],
            help="Only features available by the selected observation horizon are listed.",
        )

        st.subheader("Model")
        model_columns = st.columns(3)
        family = model_columns[0].selectbox("Family", capabilities["model_families"])
        class_weighting = model_columns[1].selectbox(
            "Class weighting", capabilities["class_weightings"]
        )
        calibration = model_columns[2].selectbox("Calibration", capabilities["calibrations"])
        missing_value_strategy = st.selectbox(
            "Missing-value strategy", capabilities["missing_value_strategies"]
        )
        model_parameters = numeric["logistic_regression"]
        hyperparameter_columns = st.columns(4)
        with hyperparameter_columns[0]:
            epochs = _number_input(
                "Epochs", model_parameters["epochs"], key=f"{_STATE_PREFIX}_epochs"
            )
        with hyperparameter_columns[1]:
            learning_rate = _number_input(
                "Learning rate",
                model_parameters["learning_rate"],
                key=f"{_STATE_PREFIX}_learning_rate",
            )
        with hyperparameter_columns[2]:
            l2 = _number_input("L2 penalty", model_parameters["l2"], key=f"{_STATE_PREFIX}_l2")
        with hyperparameter_columns[3]:
            random_seed = _number_input(
                "Random seed",
                model_parameters["random_seed"],
                key=f"{_STATE_PREFIX}_random_seed",
            )

        st.subheader("Chronological evaluation")
        evaluation_parameters = numeric["evaluation"]
        evaluation_columns = st.columns(4)
        split = evaluation_columns[0].selectbox("Split", capabilities["evaluation_splits"])
        with evaluation_columns[1]:
            validation_fraction = _number_input(
                "Validation fraction",
                evaluation_parameters["validation_fraction"],
                key=f"{_STATE_PREFIX}_validation_fraction",
            )
        with evaluation_columns[2]:
            test_fraction = _number_input(
                "Test fraction",
                evaluation_parameters["test_fraction"],
                key=f"{_STATE_PREFIX}_test_fraction",
            )
        with evaluation_columns[3]:
            decision_threshold = _number_input(
                "Decision threshold",
                evaluation_parameters["decision_threshold"],
                key=f"{_STATE_PREFIX}_decision_threshold",
            )
        st.caption(
            "Validation + test must be at most "
            f"{evaluation_parameters['split_fraction_sum_maximum']:.0%}; "
            "the remainder is training data."
        )
        actions = st.columns(2)
        validate_clicked = actions[0].form_submit_button(
            "Validate specification", use_container_width=True
        )
        submit_clicked = actions[1].form_submit_button(
            "Submit training run", type="primary", use_container_width=True
        )

    if st.button(
        "Use a new submission identity", help="Allows a deliberate new run of the same spec."
    ):
        st.session_state.pop(f"{_STATE_PREFIX}_fingerprint", None)
        st.session_state.pop(f"{_STATE_PREFIX}_request_id", None)
        st.rerun()

    if not (validate_clicked or submit_clicked):
        prior = st.session_state.get(f"{_STATE_PREFIX}_validation")
        if prior:
            _render_validation(prior)
        return

    spec = build_experiment_spec(
        capabilities=capabilities,
        name=name,
        training_start=_utc(start_date, start_time),
        training_end=_utc(end_date, end_time),
        observation_horizon_seconds=int(observation_horizon),
        minimum_completeness=float(minimum_completeness),
        features=features,
        family=family,
        class_weighting=class_weighting,
        calibration=calibration,
        missing_value_strategy=missing_value_strategy,
        random_seed=int(random_seed),
        epochs=int(epochs),
        learning_rate=float(learning_rate),
        l2=float(l2),
        split=split,
        validation_fraction=float(validation_fraction),
        test_fraction=float(test_fraction),
        decision_threshold=float(decision_threshold),
    )
    validation_result = client.validate_experiment_spec(spec)
    if not validation_result.ok:
        render_api_error(validation_result.error, context="Specification validation")
        return
    validation = validation_result.data or {}
    st.session_state[f"{_STATE_PREFIX}_validation"] = validation
    _render_validation(validation)
    if not submit_clicked or not validation.get("valid"):
        return

    normalized_spec = validation["normalized_spec"]
    request_id = submission_identity(normalized_spec, st.session_state)
    creation = client.create_training_run(request_id, normalized_spec)
    if not creation.ok:
        render_api_error(creation.error, context="Training-run submission")
        st.info(f"Retrying this exact specification will reuse request ID `{request_id}`.")
        return

    run = creation.data or {}
    run_id = str(run.get("id"))
    st.success(f"Durable training run accepted: `{run_id}`")
    st.session_state["selected_training_run_id"] = run_id
    if open_run is not None:
        open_run(run_id)
