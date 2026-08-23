"""Page-scoped API and provider health dashboard."""

from typing import TYPE_CHECKING, Any

import streamlit as st

from components.feedback import render_api_error
from components.formatting import format_datetime

if TYPE_CHECKING:
    from api_client import ApiClient


def render(client: "ApiClient") -> None:
    """Render health snapshots without refreshing unrelated pages."""
    _render_health_fragment(client)


@st.fragment(run_every=5)
def _render_health_fragment(client: "ApiClient") -> None:
    st.title("System health")
    st.caption("Durable process and provider heartbeats refresh every five seconds on this page.")

    live_result = client.get("/health/live")
    ready_result = client.get("/health/ready")
    operations_result = client.get("/api/v1/operations/status")
    summary_result = client.get("/api/v1/market/summary")

    _render_service_health(live_result, ready_result)
    st.divider()
    _render_process_health(operations_result)
    st.divider()
    _render_provider_health(summary_result)
    st.info("Execution mode remains paper-only. Live execution is not implemented.")


def _render_service_health(live_result: Any, ready_result: Any) -> None:
    st.subheader("Services")
    columns = st.columns(3)
    if live_result.ok and isinstance(live_result.data, dict):
        columns[0].metric("FastAPI", "Online")
    else:
        columns[0].metric("FastAPI", "Unavailable")
        render_api_error(live_result.error, context="Checking API liveness")

    if ready_result.ok and isinstance(ready_result.data, dict):
        readiness = ready_result.data
        columns[1].metric("PostgreSQL", "Online" if readiness.get("database") else "Offline")
        columns[2].metric("Ready", "Yes" if readiness.get("status") == "ready" else "No")
    else:
        columns[1].metric("PostgreSQL", "Unknown")
        columns[2].metric("Ready", "No")
        render_api_error(ready_result.error, context="Checking service readiness")


def _render_process_health(result: Any) -> None:
    st.subheader("Process roles")
    if not result.ok:
        render_api_error(result.error, context="Loading durable process heartbeats")
        return
    status = result.data if isinstance(result.data, dict) else {}
    rows = status.get("heartbeats") or []
    if not rows:
        st.info("No service heartbeat has been recorded yet.")
        return
    st.dataframe(
        [
            {
                "Role": row.get("role"),
                "Instance": row.get("instance_id"),
                "Status": row.get("status"),
                "Stale": row.get("stale"),
                "Last seen": format_datetime(row.get("last_seen_at")),
            }
            for row in rows
            if isinstance(row, dict)
        ],
        use_container_width=True,
        hide_index=True,
    )
    anomalies = status.get("cross_provider_anomalies") or []
    if anomalies:
        st.warning(f"{len(anomalies)} cross-provider idempotency anomaly(s) require review.")


def _render_provider_health(summary_result: Any) -> None:
    st.subheader("Launch feed — PumpPortal")
    summary = (
        summary_result.data if summary_result.ok and isinstance(summary_result.data, dict) else {}
    )
    feed = summary.get("pumpportal") or {}

    if not summary_result.ok:
        render_api_error(summary_result.error, context="Loading the market summary")
    elif not summary:
        st.info("No market summary is available yet.")
    if summary_result.ok and not feed:
        st.info("No launch-feed snapshot is available yet.")

    columns = st.columns(5)
    columns[0].metric("Connected", "Yes" if feed.get("connected") else "No")
    columns[1].metric("Tokens observed", summary.get("tokens", 0))
    columns[2].metric("Raw events", summary.get("events", 0))
    columns[3].metric("Events / min", summary.get("events_per_minute", 0))
    columns[4].metric("Rejected", feed.get("events_rejected", 0))
    st.caption(
        f"Last event: {format_datetime(feed.get('last_event_at'))} · "
        f"Reconnects: {feed.get('reconnects', 0)}"
    )
    if feed.get("last_error"):
        st.warning(f"Latest provider error: {feed['last_error']}")

    st.subheader("On-chain trade feed — Solana RPC")
    st.caption("Selective per-token subscriptions; watched-token count is intentionally bounded.")
    rpc = summary.get("solana_rpc") or {}
    if not isinstance(rpc, dict) or not rpc:
        st.info("No RPC-feed snapshot is available yet.")
        return

    columns = st.columns(4)
    columns[0].metric("Connected", "Yes" if rpc.get("connected") else "No")
    columns[1].metric("Watching tokens", rpc.get("watched_tokens", 0))
    columns[2].metric("Trades stored", f"{int(rpc.get('events_stored') or 0):,}")
    columns[3].metric("Data pulled", _megabytes(rpc.get("bytes_received")))
    st.caption(
        f"Last event: {format_datetime(rpc.get('last_event_at'))} · "
        f"Reconnects: {rpc.get('reconnects', 0)}"
    )
    if rpc.get("last_error"):
        st.warning(f"Latest provider error: {rpc['last_error']}")


def _megabytes(value: object) -> str:
    try:
        return f"{float(value) / 1_000_000:.1f} MB"
    except (TypeError, ValueError):
        return "—"
