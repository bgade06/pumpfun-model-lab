"""Historical artifact diagnostics with explicit dataset provenance."""

from typing import Any

import pandas as pd
import streamlit as st

from components.feedback import render_api_error
from components.layout import evidence_identifier, page_header


def render(client: Any) -> None:
    page_header(
        "Historical Evaluation",
        "Diagnostics over the frozen training dataset; this is not forward paper performance.",
    )
    artifacts_result = client.list_model_artifacts(limit=100, offset=0)
    if not artifacts_result.ok:
        render_api_error(artifacts_result.error, context="Historical artifacts")
        return
    artifacts = list((artifacts_result.data or {}).get("items") or [])
    if not artifacts:
        st.info("No finalized artifacts are available for historical evaluation.")
        return
    by_id = {str(item["id"]): item for item in artifacts}
    selected = st.selectbox(
        "Artifact",
        list(by_id),
        format_func=lambda artifact_id: (
            f"{by_id[artifact_id].get('model_family')} · {artifact_id[:8]}"
        ),
    )
    result = client.get_artifact_diagnostics(selected)
    if not result.ok:
        render_api_error(result.error, context="Artifact diagnostics")
        return
    diagnostics = result.data or {}
    identity = diagnostics.get("identity") or {}
    evidence_identifier("Artifact ID", identity.get("model_artifact_id"))
    evidence_identifier("Dataset fingerprint", identity.get("dataset_fingerprint"))
    st.caption(
        f"Historical cutoff: {identity.get('data_cutoff_at', '—')} · "
        f"event #{identity.get('source_event_id_cutoff', '—')}"
    )

    health_tab, curves_tab, calibration_tab, effects_tab = st.tabs(
        ["Dataset health", "ROC and precision-recall", "Calibration and lift", "Feature effects"]
    )
    with health_tab:
        _render_health(diagnostics.get("dataset_health") or {})
    with curves_tab:
        _render_curves(diagnostics)
    with calibration_tab:
        _render_calibration(diagnostics)
    with effects_tab:
        _render_effects(diagnostics.get("feature_effects") or {})


def _render_health(health: dict[str, Any]) -> None:
    counts = health.get("counts") or {}
    columns = st.columns(5)
    for column, label, key in zip(
        columns,
        ("Candidates", "Included", "Excluded", "Positive", "Negative"),
        ("candidates", "included", "excluded", "positives", "negatives"),
        strict=True,
    ):
        column.metric(label, counts.get(key, 0))
    class_balance = health.get("class_balance") or {}
    rate = class_balance.get("positive_rate")
    st.metric("Included positive rate", f"{float(rate):.1%}" if rate is not None else "—")
    missingness = health.get("missingness") or []
    if missingness:
        st.subheader("Selected-feature missingness")
        st.dataframe(missingness, use_container_width=True, hide_index=True)
    exclusions = health.get("exclusions") or {}
    if exclusions:
        st.subheader("Exclusions")
        st.dataframe(
            [{"Reason": key, "Rows": value} for key, value in exclusions.items()],
            use_container_width=True,
            hide_index=True,
        )
    cohorts = health.get("cohorts") or []
    if cohorts:
        st.subheader("Launch cohorts")
        st.dataframe(cohorts, use_container_width=True, hide_index=True)


def _render_curves(diagnostics: dict[str, Any]) -> None:
    roc = diagnostics.get("roc_curve") or {}
    pr = diagnostics.get("precision_recall_curve") or {}
    if roc.get("undefined_reason"):
        st.info(f"ROC is undefined: {roc['undefined_reason'].replace('_', ' ')}.")
    else:
        frame = pd.DataFrame(roc.get("points") or [])
        st.subheader(f"ROC · {roc.get('partition')} partition")
        st.line_chart(frame, x="false_positive_rate", y="true_positive_rate")
    if pr.get("undefined_reason"):
        st.info(f"Precision-recall is undefined: {pr['undefined_reason'].replace('_', ' ')}.")
    else:
        frame = pd.DataFrame(pr.get("points") or [])
        st.subheader(f"Precision-recall · {pr.get('partition')} partition")
        st.line_chart(frame, x="recall", y="precision")
    matrix = diagnostics.get("confusion_matrix") or {}
    counts = matrix.get("counts") or {}
    st.subheader(f"Confusion matrix at score threshold {matrix.get('threshold', '—')}")
    st.dataframe(
        [
            {
                "Actual": "Positive",
                "Predicted positive": counts.get("true_positive"),
                "Predicted negative": counts.get("false_negative"),
            },
            {
                "Actual": "Negative",
                "Predicted positive": counts.get("false_positive"),
                "Predicted negative": counts.get("true_negative"),
            },
        ],
        use_container_width=True,
        hide_index=True,
    )


def _render_calibration(diagnostics: dict[str, Any]) -> None:
    calibration = diagnostics.get("calibration") or {}
    st.warning("Scores are uncalibrated rankings; the reliability plot is diagnostic only.")
    buckets = [item for item in calibration.get("buckets") or [] if item.get("count")]
    if buckets:
        st.line_chart(pd.DataFrame(buckets), x="mean_score", y="observed_rate")
        st.dataframe(buckets, use_container_width=True, hide_index=True)
    else:
        st.info("No populated calibration buckets are available.")
    lift = diagnostics.get("lift") or {}
    populated = [item for item in lift.get("buckets") or [] if item.get("count")]
    st.subheader("Score-bucket lift")
    if populated:
        st.dataframe(populated, use_container_width=True, hide_index=True)
    else:
        st.info("Lift is undefined because no populated score buckets exist.")


def _render_effects(effects: dict[str, Any]) -> None:
    st.caption("Standardized coefficients describe association, not causal importance.")
    items = effects.get("items") or []
    if not items:
        st.info("No feature-effect evidence is available.")
        return
    frame = pd.DataFrame(items)
    st.bar_chart(frame.set_index("feature_key")["standardized_coefficient"])
    st.dataframe(items, use_container_width=True, hide_index=True)
