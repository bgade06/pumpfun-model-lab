"""Paper deployment creation, lifecycle, outcomes, and decision drilldown."""

from typing import Any
from uuid import uuid4

import pandas as pd
import streamlit as st

from components.feedback import render_api_error
from components.layout import evidence_identifier, page_header, status_badge
from components.query_state import query_value, set_query_value

_LIVE_STATUSES = {"active", "paused", "stopping"}


def render(client: Any) -> None:
    page_header(
        "Paper Runs",
        "Deploy immutable strategies forward and inspect every simulated entry or rejection.",
    )
    with st.expander("Create a paper deployment"):
        _render_create(client)
    result = client.list_paper_runs(limit=100, offset=0)
    if not result.ok:
        render_api_error(result.error, context="Paper runs")
        return
    runs = list((result.data or {}).get("items") or [])
    if not runs:
        st.info("No paper runs exist. Create a strategy and deployment first.")
        return
    st.dataframe(
        [
            {
                "Name": run.get("name"),
                "Status": run.get("status"),
                "Activated": run.get("activated_at"),
                "Strategy version": run.get("strategy_version_id"),
                "Paper run ID": run.get("id"),
            }
            for run in runs
        ],
        use_container_width=True,
        hide_index=True,
    )
    by_id = {str(run["id"]): run for run in runs}
    linked = query_value("paper_run_id")
    options = list(by_id)
    if linked and linked not in options:
        options.insert(0, linked)
    selected = st.selectbox(
        "Inspect paper run",
        options,
        index=options.index(linked) if linked in options else 0,
        format_func=lambda run_id: (
            f"{by_id[run_id].get('name')} · {by_id[run_id].get('status')} · {run_id[:8]}"
            if run_id in by_id
            else f"Linked paper run · {run_id[:8]}"
        ),
    )
    set_query_value("paper_run_id", selected)
    summary = by_id.get(selected) or {}
    st.divider()
    if summary.get("status") in _LIVE_STATUSES:
        _live_detail(client, selected)
    else:
        _render_detail(client, selected)


def _render_create(client: Any) -> None:
    strategies_result = client.list_strategies(limit=100, offset=0)
    if not strategies_result.ok:
        render_api_error(strategies_result.error, context="Strategies")
        return
    strategies = list((strategies_result.data or {}).get("items") or [])
    if not strategies:
        st.info("Create an immutable strategy in Strategy Builder first.")
        return
    by_id = {str(item["id"]): item for item in strategies}
    strategy_id = st.selectbox(
        "Strategy family",
        list(by_id),
        format_func=lambda value: f"{by_id[value].get('name')} · {value[:8]}",
    )
    versions_result = client.list_strategy_versions(strategy_id, limit=100, offset=0)
    if not versions_result.ok:
        render_api_error(versions_result.error, context="Strategy versions")
        return
    versions = list((versions_result.data or {}).get("items") or [])
    if not versions:
        st.info("The selected strategy has no immutable version.")
        return
    version_by_id = {str(item["id"]): item for item in versions}
    with st.form("paper_run_create"):
        version_id = st.selectbox(
            "Strategy version",
            list(version_by_id),
            format_func=lambda value: (
                f"v{version_by_id[value].get('version')} · artifact "
                f"{str(version_by_id[value].get('model_artifact_id'))[:8]}"
            ),
        )
        name = st.text_input("Paper run name", value=f"{by_id[strategy_id].get('name')} paper")
        initial_cash = st.number_input(
            "Initial cash (SOL)", min_value=0.000001, value=1.0, step=0.1
        )
        submitted = st.form_submit_button("Create draft", type="primary")
    if not submitted:
        return
    request_id = st.session_state.setdefault("paper_run_request_id", str(uuid4()))
    result = client.create_paper_run(
        client_request_id=request_id,
        name=name,
        strategy_version_id=version_id,
        initial_cash_sol=initial_cash,
    )
    if not result.ok:
        render_api_error(result.error, context="Paper run creation")
        return
    st.session_state["paper_run_request_id"] = str(uuid4())
    run = (result.data or {}).get("run") or {}
    st.success("Paper run draft created. Activate it when the live feed is healthy.")
    evidence_identifier("Paper run ID", run.get("id"))


@st.fragment(run_every=5)
def _live_detail(client: Any, paper_run_id: str) -> None:
    _render_detail(client, paper_run_id)


def _render_detail(client: Any, paper_run_id: str) -> None:
    detail = client.get_paper_run(paper_run_id)
    if not detail.ok:
        render_api_error(detail.error, context="Paper run detail")
        return
    run = detail.data or {}
    heading = st.columns([4, 1])
    heading[0].subheader(run.get("name") or "Paper run")
    with heading[1]:
        status_badge(run.get("status") or "unknown")
    evidence_identifier("Paper run ID", run.get("id"))
    evidence_identifier("Strategy version ID", run.get("strategy_version_id"))
    evidence_identifier("Model artifact ID", run.get("model_artifact_id"))
    st.caption(
        f"Activation event cutoff: {run.get('activation_event_id_cutoff', 'not activated')} · "
        f"activated {run.get('activated_at') or '—'}"
    )
    _render_commands(client, run)
    outcomes_tab, decisions_tab, identity_tab = st.tabs(
        ["Forward outcomes", "Decision audit", "Deployment identity"]
    )
    with outcomes_tab:
        _render_outcomes(client, paper_run_id)
    with decisions_tab:
        _render_decisions(client, paper_run_id)
    with identity_tab:
        st.json(run)


def _render_commands(client: Any, run: dict[str, Any]) -> None:
    status = run.get("status")
    commands = {
        "draft": [("Activate", "activate")],
        "active": [("Pause", "pause"), ("Stop safely", "stop")],
        "paused": [("Resume", "resume"), ("Stop safely", "stop")],
    }.get(status, [])
    if not commands:
        if status == "stopping":
            st.info("Stopping: entries are disabled while existing positions finish their exits.")
        return
    columns = st.columns(len(commands) + 1)
    for column, (label, command) in zip(columns, commands, strict=False):
        if column.button(label, key=f"paper_{command}_{run['id']}", use_container_width=True):
            result = client.command_paper_run(run["id"], command)
            if result.ok:
                st.rerun()
            else:
                render_api_error(result.error, context=f"Paper run {command}")
    if columns[-1].button("Refresh", key=f"paper_refresh_{run['id']}", use_container_width=True):
        st.rerun()


def _render_outcomes(client: Any, paper_run_id: str) -> None:
    result = client.get_paper_outcomes(paper_run_id)
    if not result.ok:
        render_api_error(result.error, context="Forward paper outcomes")
        return
    payload = result.data or {}
    summary = payload.get("summary") or {}
    metrics = st.columns(6)
    metrics[0].metric("Candidates", summary.get("candidates", 0))
    metrics[1].metric("Entries", summary.get("entries", 0))
    metrics[2].metric("Open", summary.get("open_positions", 0))
    metrics[3].metric("Closed", summary.get("closed_positions", 0))
    metrics[4].metric("Equity (SOL)", summary.get("latest_equity_sol") or "—")
    metrics[5].metric("Costs (SOL)", summary.get("cumulative_costs_sol") or "—")
    censoring = payload.get("censoring") or {}
    if not censoring.get("outcomes_final"):
        st.warning(
            "These outcomes are incomplete; open positions and future candidates are censored."
        )
    curves = {
        "Equity": payload.get("equity_curve") or [],
        "Drawdown": payload.get("drawdown_curve") or [],
        "Exposure": payload.get("exposure_curve") or [],
        "Fees": payload.get("fee_curve") or [],
    }
    curve_tabs = st.tabs(list(curves))
    for tab, (name, points) in zip(curve_tabs, curves.items(), strict=True):
        with tab:
            if not points:
                st.info(f"No {name.lower()} observations are available yet.")
                continue
            frame = pd.DataFrame(points)
            if name == "Drawdown":
                st.line_chart(frame, x="observed_at", y="drawdown_sol")
            else:
                st.line_chart(frame, x="observed_at", y="value_sol")
    expectancy = payload.get("expectancy") or {}
    st.subheader("Closed-position expectancy")
    if expectancy.get("undefined_reason"):
        st.info("Expectancy is undefined until at least one position closes.")
    else:
        st.json(expectancy)
    st.subheader("Outcome by score bucket")
    buckets = [item for item in payload.get("score_buckets") or [] if item.get("candidates")]
    if buckets:
        st.dataframe(buckets, use_container_width=True, hide_index=True)
    else:
        st.info("No scored candidates exist yet.")
    reasons = payload.get("rejection_reasons") or []
    if reasons:
        st.subheader("Rejection reasons")
        st.dataframe(reasons, use_container_width=True, hide_index=True)


def _render_decisions(client: Any, paper_run_id: str) -> None:
    result = client.list_paper_decisions(paper_run_id, limit=200, offset=0)
    if not result.ok:
        render_api_error(result.error, context="Paper decisions")
        return
    decisions = list((result.data or {}).get("items") or [])
    if not decisions:
        st.info("No candidates have reached a final paper decision.")
        return
    st.dataframe(
        [
            {
                "Time": item.get("decided_at"),
                "Decision": item.get("decision"),
                "Score": item.get("score"),
                "Threshold": item.get("score_threshold"),
                "Completeness": item.get("data_completeness"),
                "Reasons": ", ".join(item.get("rejection_reasons") or []),
                "Decision ID": item.get("id"),
            }
            for item in decisions
        ],
        use_container_width=True,
        hide_index=True,
    )
    by_id = {str(item["id"]): item for item in decisions}
    selected = st.selectbox(
        "Inspect decision",
        list(by_id),
        format_func=lambda value: (
            f"{by_id[value].get('decision')} · score {by_id[value].get('score')} · {value[:8]}"
        ),
    )
    detail = client.get_paper_decision(paper_run_id, selected)
    if not detail.ok:
        render_api_error(detail.error, context="Decision reconstruction")
        return
    payload = detail.data or {}
    st.json(
        {
            "candidate": payload.get("candidate"),
            "model_inputs": (payload.get("decision") or {}).get("model_inputs"),
            "score": (payload.get("decision") or {}).get("score"),
            "gates": (payload.get("decision") or {}).get("gate_results"),
            "rejection_reasons": (payload.get("decision") or {}).get("rejection_reasons"),
            "execution_quote": (payload.get("decision") or {}).get("execution_quote"),
            "position": payload.get("position"),
            "fills": payload.get("fills"),
        }
    )
