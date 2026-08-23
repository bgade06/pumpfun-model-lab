"""Page-scoped view of normalized live launch evidence."""

from typing import TYPE_CHECKING
from urllib.parse import quote

import streamlit as st

from components.feedback import render_api_error
from components.formatting import token_age

if TYPE_CHECKING:
    from api_client import ApiClient


def render(client: "ApiClient") -> None:
    """Render live research without refreshing unrelated pages."""
    _render_live_fragment(client)


@st.fragment(run_every=5)
def _render_live_fragment(client: "ApiClient") -> None:
    st.title("Live data")
    st.caption("Normalized launch evidence refreshes every five seconds on this page only.")

    summary_result = client.get("/api/v1/market/summary")
    if summary_result.ok:
        summary = summary_result.data
        if isinstance(summary, dict) and summary:
            columns = st.columns(6)
            columns[0].metric("Tokens observed", summary.get("tokens", 0))
            columns[1].metric("Raw events", summary.get("events", 0))
            columns[2].metric("Events / min", summary.get("events_per_minute", 0))
            columns[3].metric("Graduated", summary.get("migrated_tokens", 0))
            feed = summary.get("pumpportal") or {}
            columns[4].metric("Feed", "Connected" if feed.get("connected") else "Paused")
            columns[5].metric("Mode", str(summary.get("trading_mode", "paper")).upper())
        else:
            st.info("No live summary is available yet.")
    else:
        render_api_error(summary_result.error, context="Loading the live summary")

    _render_scanner(client)


def _render_scanner(client: "ApiClient") -> None:
    st.subheader("Live token scanner")
    result = client.get("/api/v1/market/tokens", params={"limit": 100})
    if not result.ok:
        render_api_error(result.error, context="Loading tokens")
        return

    payload = result.data
    tokens = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(tokens, list) or not tokens:
        st.info("No tokens captured yet. Waiting for the launch feed.")
        return

    st.dataframe(
        [
            {
                "Name": token.get("name") or "Unknown",
                "Symbol": token.get("symbol") or "—",
                "Age": token_age(token.get("first_seen_at")),
                "Initial MC (SOL)": token.get("initial_market_cap_sol") or "—",
                "Status": token.get("status") or "—",
                "Mint": token.get("mint"),
            }
            for token in tokens
            if isinstance(token, dict)
        ],
        use_container_width=True,
        hide_index=True,
    )

    token_by_mint = {
        str(token["mint"]): token
        for token in tokens
        if isinstance(token, dict) and token.get("mint")
    }
    if not token_by_mint:
        st.info("Captured tokens do not yet have inspectable mint addresses.")
        return

    st.subheader("Token detail")
    options = list(token_by_mint)
    remembered = st.session_state.get("remembered_token_mint")
    selected = st.selectbox(
        "Inspect token",
        options=options,
        index=options.index(remembered) if remembered in options else 0,
        format_func=lambda mint: (
            f"{token_by_mint[mint].get('name') or 'Unknown'} "
            f"({token_by_mint[mint].get('symbol') or '—'})"
        ),
        key="live_token_selector",
    )
    st.session_state["remembered_token_mint"] = selected

    detail_result = client.get(f"/api/v1/market/tokens/{quote(selected, safe='')}")
    if not detail_result.ok:
        render_api_error(detail_result.error, context="Loading token detail")
        return
    detail = detail_result.data
    if not isinstance(detail, dict) or not detail:
        st.info("No detail is available for this token.")
        return

    left, middle, right = st.columns(3)
    left.metric("Initial market cap", f"{detail.get('initial_market_cap_sol') or '—'} SOL")
    middle.metric("Status", str(detail.get("status") or "unknown").upper())
    right.metric("Recorded events", len(detail.get("events") or []))
    st.code(detail.get("mint", ""), language=None)
    with st.expander("Creator and launch metadata"):
        st.json(
            {
                "creator_wallet": detail.get("creator_wallet"),
                "bonding_curve_address": detail.get("bonding_curve_address"),
                "metadata_uri": detail.get("metadata_uri"),
                "first_seen_at": detail.get("first_seen_at"),
                "migrated_at": detail.get("migrated_at"),
                "amm_pool": detail.get("amm_pool"),
            }
        )
