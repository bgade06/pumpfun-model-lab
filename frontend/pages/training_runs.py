"""Durable training-run list, detail, dataset, and cancellation workflow."""

from collections.abc import Callable, Mapping
from typing import Any

import streamlit as st

from components.feedback import render_api_error
from components.formatting import format_datetime, short_identifier
from components.layout import evidence_identifier, page_header, status_badge
from components.query_state import query_value, set_query_value
from components.run_status import is_active_run, progress_percent, stage_label

_STATUS_OPTIONS = ["all", "queued", "running", "succeeded", "failed", "cancelled"]


def _run_label(run: Mapping[str, Any]) -> str:
    return (
        f"{run.get('name') or 'Unnamed'} · {run.get('status', 'unknown')} · "
        f"{short_identifier(run.get('id'))}"
    )


def _render_dataset(client: Any, run: Mapping[str, Any]) -> None:
    result = client.get_training_dataset(str(run["id"]))
    if not result.ok:
        if result.status_code == 404 and is_active_run(dict(run)):
            st.info("The immutable dataset has not been finalized yet.")
            return
        if result.status_code == 404:
            st.info("This run has no finalized dataset evidence.")
            return
        render_api_error(result.error, context="Training dataset")
        return
    dataset = result.data or {}
    counts = st.columns(5)
    counts[0].metric("Candidates", dataset.get("candidate_count", 0))
    counts[1].metric("Included", dataset.get("included_count", 0))
    counts[2].metric("Excluded", dataset.get("excluded_count", 0))
    counts[3].metric("Positive", dataset.get("positive_count", 0))
    counts[4].metric("Negative", dataset.get("negative_count", 0))
    partitions = dataset.get("partition_summary") or {}
    if partitions:
        st.dataframe(
            [
                {
                    "Partition": name,
                    "Rows": values.get("rows", 0),
                    "Positive": values.get("positives", 0),
                    "Negative": values.get("negatives", 0),
                    "Positive rate": values.get("positive_rate"),
                }
                for name, values in partitions.items()
            ],
            use_container_width=True,
            hide_index=True,
        )
    exclusions = dataset.get("exclusion_summary") or {}
    if exclusions:
        st.caption("Exclusion reasons may overlap when one candidate violates multiple rules.")
        st.dataframe(
            [{"Reason": key, "Rows": value} for key, value in exclusions.items()],
            use_container_width=True,
            hide_index=True,
        )
    evidence_identifier("Dataset fingerprint", dataset.get("fingerprint"))
    with st.expander("Dataset provenance"):
        st.json(dataset)


def _render_events(events: list[dict[str, Any]]) -> None:
    if not events:
        st.info("No lifecycle events were recorded.")
        return
    st.dataframe(
        [
            {
                "Time": format_datetime(event.get("created_at")),
                "Event": str(event.get("event_type", "")).replace("_", " "),
                "Status": event.get("to_status"),
                "Stage": str(event.get("stage", "")).replace("_", " "),
                "Actor": event.get("actor"),
                "Message": event.get("message") or "—",
            }
            for event in events
        ],
        use_container_width=True,
        hide_index=True,
    )


def _render_run_detail(
    client: Any,
    run: dict[str, Any],
    *,
    open_artifact: Callable[[str], None] | None,
    allow_cancel: bool,
) -> None:
    heading = st.columns([4, 1])
    heading[0].subheader(str(run.get("name") or "Training run"))
    with heading[1]:
        status_badge(str(run.get("status") or "unknown"))
    st.progress(progress_percent(run), text=f"{stage_label(run)} · {progress_percent(run)}%")

    metadata = st.columns(4)
    metadata[0].metric("Attempt", run.get("attempt_count", 0))
    metadata[1].metric("Created", format_datetime(run.get("created_at")))
    metadata[2].metric("Data cutoff", format_datetime(run.get("data_cutoff_at")))
    metadata[3].metric("Completion contract", run.get("completion_contract_version", "—"))
    evidence_identifier("Training run ID", run.get("id"))
    with st.expander("Frozen source boundary"):
        st.json(
            {
                "source_event_id_cutoff": run.get("source_event_id_cutoff"),
                "source_watermark_received_at": run.get("source_watermark_received_at"),
                "source_coverage_manifest": run.get("source_coverage_manifest") or [],
            }
        )

    if run.get("error"):
        st.error("The run recorded a structured failure.")
        st.json(run["error"])
    if allow_cancel and is_active_run(run):
        with st.expander("Cancel this run"):
            reason = st.text_input("Reason", key=f"cancel_reason_{run['id']}")
            if st.button("Cancel run", type="secondary", key=f"cancel_{run['id']}"):
                cancelled = client.cancel_training_run(str(run["id"]), reason or None)
                if not cancelled.ok:
                    render_api_error(cancelled.error, context="Run cancellation")
                else:
                    st.success("Run cancelled.")
                    st.rerun()

    dataset_tab, events_tab, specification_tab, artifact_tab = st.tabs(
        ["Dataset", "Lifecycle", "Specification", "Artifact"]
    )
    with dataset_tab:
        _render_dataset(client, run)
    with events_tab:
        _render_events(list(run.get("events") or []))
    with specification_tab:
        st.json(run.get("normalized_spec") or {})
    with artifact_tab:
        artifact = client.get_training_run_artifact(str(run["id"]))
        if artifact.ok:
            payload = artifact.data or {}
            st.success("A finalized model artifact is attached to this run.")
            evidence_identifier("Artifact ID", payload.get("id"))
            if open_artifact is not None and st.button(
                "Open in Model Registry", key=f"open_artifact_{run['id']}"
            ):
                open_artifact(str(payload["id"]))
        elif artifact.status_code == 404:
            st.info("No finalized model artifact is available for this run.")
        else:
            render_api_error(artifact.error, context="Model artifact")


@st.fragment(run_every=5)
def _active_run_fragment(
    client: Any,
    run_id: str,
    open_artifact: Callable[[str], None] | None,
) -> None:
    result = client.get_training_run(run_id)
    if not result.ok:
        render_api_error(result.error, context="Active training run")
        return
    run = result.data or {}
    if not is_active_run(run):
        st.rerun()
    _render_run_detail(client, run, open_artifact=open_artifact, allow_cancel=True)


def render(
    client: Any,
    *,
    open_artifact: Callable[[str], None] | None = None,
) -> None:
    page_header(
        "Training Runs",
        "Follow durable background work and inspect its frozen dataset and lifecycle evidence.",
    )
    controls = st.columns([2, 1, 1])
    status_filter = controls[0].selectbox("Status", _STATUS_OPTIONS)
    page_number = int(controls[1].number_input("Page", min_value=1, value=1, step=1))
    if controls[2].button("Refresh", use_container_width=True):
        st.rerun()
    page_size = 25
    result = client.list_training_runs(
        status=None if status_filter == "all" else status_filter,
        limit=page_size,
        offset=(page_number - 1) * page_size,
    )
    if not result.ok:
        render_api_error(result.error, context="Training runs")
        return
    payload = result.data or {}
    runs = list(payload.get("items") or [])
    if not runs:
        st.info("No training runs match this view. Build one from Experiment Builder.")
        return

    st.caption(f"Showing {len(runs)} of {payload.get('total', len(runs))} run(s).")
    st.dataframe(
        [
            {
                "Name": run.get("name"),
                "Status": run.get("status"),
                "Stage": str(run.get("stage", "")).replace("_", " "),
                "Progress": f"{progress_percent(run)}%",
                "Created": format_datetime(run.get("created_at")),
                "Run ID": run.get("id"),
            }
            for run in runs
        ],
        use_container_width=True,
        hide_index=True,
    )

    by_id = {str(run["id"]): run for run in runs}
    deep_link = query_value("run_id")
    options = list(by_id)
    if deep_link and deep_link not in options:
        options.insert(0, deep_link)
    selected = st.selectbox(
        "Inspect run",
        options,
        index=options.index(deep_link) if deep_link in options else 0,
        format_func=lambda run_id: (
            _run_label(by_id[run_id])
            if run_id in by_id
            else f"Linked run · {short_identifier(run_id)}"
        ),
    )
    set_query_value("run_id", selected)
    st.divider()
    summary = by_id.get(selected)
    if summary is not None and is_active_run(summary):
        _active_run_fragment(client, selected, open_artifact)
        return

    detail = client.get_training_run(selected)
    if not detail.ok:
        render_api_error(detail.error, context="Training-run detail")
        return
    run = detail.data or {}
    if is_active_run(run):
        _active_run_fragment(client, selected, open_artifact)
        return
    _render_run_detail(client, run, open_artifact=open_artifact, allow_cancel=False)
