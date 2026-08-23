"""Finalized model artifact registry and reproducibility evidence page."""

from collections.abc import Callable, Mapping
from typing import Any

import pandas as pd
import streamlit as st

from components.feedback import render_api_error
from components.formatting import decode_metric, format_datetime, short_identifier
from components.layout import evidence_identifier, page_header
from components.query_state import query_value, set_query_value

_PARTITIONS = ["all", "train", "validation", "test"]


def _artifact_label(artifact: Mapping[str, Any]) -> str:
    return (
        f"{artifact.get('model_family', 'model')} · "
        f"{format_datetime(artifact.get('created_at'))} · "
        f"{short_identifier(artifact.get('id'))}"
    )


def _metric_text(metrics: Mapping[str, Any], name: str) -> str:
    value = decode_metric(metrics.get(name))
    if value is not None:
        return f"{value:.4f}"
    metric = metrics.get(name)
    if isinstance(metric, Mapping) and metric.get("undefined_reason"):
        return f"— ({str(metric['undefined_reason']).replace('_', ' ')})"
    return "—"


def _render_evaluations(client: Any, artifact_id: str) -> None:
    result = client.list_artifact_evaluations(artifact_id)
    if not result.ok:
        render_api_error(result.error, context="Artifact evaluations")
        return
    evaluations = list((result.data or {}).get("items") or [])
    if not evaluations:
        st.info("This finalized artifact has no evaluation records.")
        return
    st.caption("Scores are uncalibrated ranking scores, not graduation probabilities.")
    st.dataframe(
        [
            {
                "Partition": item.get("partition"),
                "Rows": item.get("sample_count", 0),
                "Positive": item.get("positive_count", 0),
                "Negative": item.get("negative_count", 0),
                "ROC AUC": _metric_text(item.get("metrics") or {}, "roc_auc"),
                "Average precision": _metric_text(item.get("metrics") or {}, "average_precision"),
                "Log loss": _metric_text(item.get("metrics") or {}, "log_loss"),
                "Brier": _metric_text(item.get("metrics") or {}, "brier_score"),
                "Accuracy": _metric_text(item.get("metrics") or {}, "accuracy"),
                "Precision": _metric_text(item.get("metrics") or {}, "precision"),
                "Recall": _metric_text(item.get("metrics") or {}, "recall"),
                "F1": _metric_text(item.get("metrics") or {}, "f1"),
            }
            for item in evaluations
        ],
        use_container_width=True,
        hide_index=True,
    )
    confusion_rows = []
    for item in evaluations:
        matrix = (item.get("metrics") or {}).get("confusion_matrix") or {}
        confusion_rows.append(
            {
                "Partition": item.get("partition"),
                "True positive": matrix.get("true_positive", 0),
                "False positive": matrix.get("false_positive", 0),
                "True negative": matrix.get("true_negative", 0),
                "False negative": matrix.get("false_negative", 0),
            }
        )
    with st.expander("Confusion matrices"):
        st.dataframe(confusion_rows, use_container_width=True, hide_index=True)


def _render_coefficients(artifact: Mapping[str, Any]) -> None:
    keys = list(artifact.get("selected_feature_keys") or [])
    encoded = list((artifact.get("parameters") or {}).get("coefficients_hex") or [])
    if not keys or len(keys) != len(encoded):
        st.info("Coefficient evidence is unavailable or dimensionally inconsistent.")
        return
    try:
        values = [float.fromhex(str(value)) for value in encoded]
    except ValueError:
        st.error("The artifact contains an invalid hexadecimal coefficient.")
        return
    frame = pd.DataFrame({"Feature": keys, "Coefficient": values}).set_index("Feature")
    st.caption("Standardized linear coefficients; magnitude is not causal importance.")
    st.bar_chart(frame)
    st.dataframe(frame.reset_index(), use_container_width=True, hide_index=True)


def _render_predictions(client: Any, artifact_id: str) -> None:
    st.caption("Score is the artifact's uncalibrated ranking score, not a probability.")
    controls = st.columns([2, 1])
    partition = controls[0].selectbox(
        "Partition", _PARTITIONS, key=f"prediction_partition_{artifact_id}"
    )
    page_number = int(
        controls[1].number_input(
            "Prediction page",
            min_value=1,
            value=1,
            step=1,
            key=f"prediction_page_{artifact_id}",
        )
    )
    page_size = 100
    result = client.list_artifact_predictions(
        artifact_id,
        partition=None if partition == "all" else partition,
        limit=page_size,
        offset=(page_number - 1) * page_size,
    )
    if not result.ok:
        render_api_error(result.error, context="Artifact predictions")
        return
    payload = result.data or {}
    predictions = list(payload.get("items") or [])
    if not predictions:
        st.info("No predictions match this partition/page.")
        return
    st.caption(f"Showing {len(predictions)} of {payload.get('total', len(predictions))} record(s).")
    st.dataframe(
        [
            {
                "Observed": format_datetime(item.get("launch_observed_at")),
                "Mint": item.get("mint"),
                "Partition": item.get("partition"),
                "Fixed label": item.get("fixed_label"),
                "Score": item.get("score"),
                "Decision": item.get("predicted_label"),
                "Exact score": item.get("score_hex"),
            }
            for item in predictions
        ],
        use_container_width=True,
        hide_index=True,
    )


def _render_detail(
    client: Any,
    artifact: dict[str, Any],
    *,
    open_run: Callable[[str], None] | None,
) -> None:
    st.subheader(f"{artifact.get('model_family', 'Model')} artifact")
    metadata = st.columns(4)
    metadata[0].metric("Trainer", artifact.get("trainer_version", "—"))
    metadata[1].metric("Scoring", artifact.get("scoring_version", "—"))
    metadata[2].metric("Threshold", artifact.get("decision_threshold", "—"))
    metadata[3].metric("Code version", artifact.get("code_version", "—"))
    evidence_identifier("Artifact ID", artifact.get("id"))
    evidence_identifier("Artifact fingerprint", artifact.get("artifact_fingerprint"))
    evidence_identifier("Dataset ID", artifact.get("training_dataset_id"))
    if open_run is not None and st.button("Open originating training run"):
        open_run(str(artifact["training_run_id"]))

    evaluation_tab, coefficient_tab, prediction_tab, evidence_tab = st.tabs(
        ["Evaluation", "Coefficients", "Predictions", "Reproducibility"]
    )
    with evaluation_tab:
        _render_evaluations(client, str(artifact["id"]))
    with coefficient_tab:
        _render_coefficients(artifact)
    with prediction_tab:
        _render_predictions(client, str(artifact["id"]))
    with evidence_tab:
        st.json(
            {
                "artifact_schema_version": artifact.get("artifact_schema_version"),
                "training_run_id": artifact.get("training_run_id"),
                "training_dataset_id": artifact.get("training_dataset_id"),
                "serialization_format": artifact.get("serialization_format"),
                "preprocessing_version": artifact.get("preprocessing_version"),
                "evaluator_version": artifact.get("evaluator_version"),
                "spec_hash": artifact.get("spec_hash"),
                "feature_catalog_version": artifact.get("feature_catalog_version"),
                "feature_schema_version": artifact.get("feature_schema_version"),
                "selected_feature_keys": artifact.get("selected_feature_keys"),
                "dataset_fingerprint": artifact.get("dataset_fingerprint"),
                "prediction_set_fingerprint": artifact.get("prediction_set_fingerprint"),
                "evaluation_set_fingerprint": artifact.get("evaluation_set_fingerprint"),
                "runtime_manifest": artifact.get("runtime_manifest"),
                "training_metadata": artifact.get("training_metadata"),
                "preprocessing": artifact.get("preprocessing"),
                "normalized_model_spec": artifact.get("normalized_model_spec"),
            }
        )


def render(
    client: Any,
    *,
    open_run: Callable[[str], None] | None = None,
) -> None:
    page_header(
        "Model Registry",
        "Inspect finalized, immutable model artifacts and the evidence needed to reproduce them.",
    )
    page_number = int(st.number_input("Registry page", min_value=1, value=1, step=1))
    page_size = 25
    result = client.list_model_artifacts(
        limit=page_size,
        offset=(page_number - 1) * page_size,
    )
    if not result.ok:
        render_api_error(result.error, context="Model registry")
        return
    payload = result.data or {}
    artifacts = list(payload.get("items") or [])
    deep_link = query_value("artifact_id")
    if not artifacts and not deep_link:
        st.info("No finalized model artifacts exist yet.")
        return

    if artifacts:
        st.caption(
            f"Showing {len(artifacts)} of {payload.get('total', len(artifacts))} artifact(s)."
        )
        st.dataframe(
            [
                {
                    "Family": item.get("model_family"),
                    "Created": format_datetime(item.get("created_at")),
                    "Run": item.get("training_run_id"),
                    "Features": len(item.get("selected_feature_keys") or []),
                    "Threshold": item.get("decision_threshold"),
                    "Code": item.get("code_version"),
                    "Artifact ID": item.get("id"),
                }
                for item in artifacts
            ],
            use_container_width=True,
            hide_index=True,
        )

    by_id = {str(item["id"]): item for item in artifacts}
    options = list(by_id)
    if deep_link and deep_link not in options:
        options.insert(0, deep_link)
    selected = st.selectbox(
        "Inspect artifact",
        options,
        index=options.index(deep_link) if deep_link in options else 0,
        format_func=lambda artifact_id: (
            _artifact_label(by_id[artifact_id])
            if artifact_id in by_id
            else f"Linked artifact · {short_identifier(artifact_id)}"
        ),
    )
    set_query_value("artifact_id", selected)
    detail = client.get_model_artifact(selected)
    if not detail.ok:
        render_api_error(detail.error, context="Model artifact")
        return
    st.divider()
    _render_detail(client, detail.data or {}, open_run=open_run)
