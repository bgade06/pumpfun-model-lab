"""Side-by-side comparison of forward-only paper evidence."""

from typing import Any

import pandas as pd
import streamlit as st

from components.feedback import render_api_error
from components.layout import page_header


def render(client: Any) -> None:
    page_header(
        "Paper Outcome Comparison",
        "Compare forward paper deployments; historical evaluation metrics are excluded here.",
    )
    result = client.list_paper_runs(limit=100, offset=0)
    if not result.ok:
        render_api_error(result.error, context="Paper deployments")
        return
    runs = list((result.data or {}).get("items") or [])
    if len(runs) < 2:
        st.info("Create at least two paper deployments before comparing outcomes.")
        return
    by_id = {str(run["id"]): run for run in runs}
    selected = st.multiselect(
        "Paper runs",
        list(by_id),
        default=list(by_id)[:2],
        max_selections=5,
        format_func=lambda run_id: f"{by_id[run_id].get('name')} · {run_id[:8]}",
    )
    if len(selected) < 2:
        st.info("Select between two and five paper runs.")
        return
    comparison = client.compare_paper_runs(selected)
    if not comparison.ok:
        render_api_error(comparison.error, context="Paper comparison")
        return
    items = list((comparison.data or {}).get("items") or [])
    st.dataframe(
        [
            {
                "Run": (item.get("summary") or {}).get("run_name"),
                "Status": item.get("status"),
                "Candidates": (item.get("summary") or {}).get("candidates"),
                "Entries": (item.get("summary") or {}).get("entries"),
                "Closed": (item.get("summary") or {}).get("closed_positions"),
                "Latest equity": (item.get("summary") or {}).get("latest_equity_sol"),
                "Costs": (item.get("summary") or {}).get("cumulative_costs_sol"),
                "Mean realized PnL": (item.get("expectancy") or {}).get("mean_realized_pnl_sol"),
                "Final": (item.get("censoring") or {}).get("outcomes_final"),
            }
            for item in items
        ],
        use_container_width=True,
        hide_index=True,
    )
    series = []
    for item in items:
        name = (item.get("summary") or {}).get("run_name") or "Paper run"
        for point in item.get("equity_curve") or []:
            series.append(
                {
                    "observed_at": point.get("observed_at"),
                    "run": name,
                    "equity_sol": point.get("value_sol"),
                }
            )
    if series:
        frame = pd.DataFrame(series)
        frame["observed_at"] = pd.to_datetime(frame["observed_at"], utc=True)
        pivot = frame.pivot(index="observed_at", columns="run", values="equity_sol")
        st.subheader("Forward paper equity")
        st.line_chart(pivot)
    else:
        st.info("The selected runs do not yet have equity snapshots.")
