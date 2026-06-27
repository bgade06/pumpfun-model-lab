import json
import os
import socket
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd
import streamlit as st

API_URL = os.getenv("PUMPFUN_API_URL", "http://127.0.0.1:8000").rstrip("/")

st.set_page_config(
    page_title="Pump.fun Intelligence",
    page_icon="◉",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .stApp { background: #07110d; color: #ecfff6; }
    [data-testid="stSidebar"] { background: #0a1711; border-right: 1px solid #173426; }
    [data-testid="stMetric"] {
        background: linear-gradient(145deg, #0d2017, #0a1711);
        border: 1px solid #1d4b34;
        border-radius: 14px;
        padding: 16px;
    }
    [data-testid="stMetricValue"] { color: #75f5ac; }
    .hero {
        border: 1px solid #1d4b34;
        border-radius: 18px;
        padding: 28px;
        background: radial-gradient(circle at top right, #123f28 0, #0b1c14 38%, #08130e 100%);
        margin-bottom: 22px;
    }
    .eyebrow { color: #65e99f; font-size: 0.78rem; letter-spacing: 0.14em; font-weight: 700; }
    .hero h1 { margin: 7px 0 4px; font-size: 2.25rem; }
    .muted { color: #8daf9c; }
    .status-pill {
        display: inline-block; border-radius: 999px; padding: 5px 10px;
        background: #10261b; border: 1px solid #275c40; color: #8fffc0; font-size: 0.8rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def api_get(path: str, timeout: float = 4) -> Any:
    request = Request(f"{API_URL}{path}", headers={"Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def safe_api_get(path: str, fallback: Any, timeout: float = 6) -> Any:
    # socket.timeout is distinct from TimeoutError on Python 3.9; OSError covers
    # connection refused while the backend restarts. A transient failure should
    # show "offline" and recover on the next refresh, never crash the page.
    try:
        return api_get(path, timeout=timeout)
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError):
        return fallback


def api_is_ready() -> bool:
    health: Dict[str, Any] = safe_api_get("/health/ready", {}, timeout=3)
    return health.get("status") == "ready" and bool(health.get("database"))


def token_age(value: Optional[str]) -> str:
    if not value:
        return "—"
    seen = datetime.fromisoformat(value.replace("Z", "+00:00"))
    seconds = max(0, int((datetime.now(timezone.utc) - seen).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h"


with st.sidebar:
    st.markdown("## ◉ Intelligence")
    st.caption("Pump.fun / Solana command center")
    page = st.radio(
        "Workspace",
        [
            "Live scanner",
            "Opportunities",
            "Wallet intelligence",
            "Paper trading",
            "Model performance",
            "System health",
        ],
        label_visibility="collapsed",
    )
    st.divider()
    st.caption("Execution mode")
    st.success("PAPER ONLY", icon="🛡️")
    if st.button("Refresh data", use_container_width=True):
        st.rerun()

@st.fragment(run_every=5)
def render_dashboard() -> None:
    api_online = api_is_ready()
    summary: Dict[str, Any] = (
        safe_api_get("/dashboard/summary", {}, timeout=30) if api_online else {}
    )
    feed: Dict[str, Any] = safe_api_get("/feed/status", {})
    tokens: List[Dict[str, Any]] = safe_api_get("/tokens?limit=100", [])

    st.markdown(
        f"""
        <div class="hero">
          <div class="eyebrow">REAL-TIME MARKET RESEARCH</div>
          <h1>Pump.fun Intelligence</h1>
          <div class="muted">Explainable signals. Strict risk controls. Paper trading first.</div>
          <br><span class="status-pill">{'API ONLINE' if api_online else 'API OFFLINE'}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not api_online:
        st.error(f"Backend unavailable at `{API_URL}`. Start FastAPI before using the dashboard.")
        return
    if not summary:
        st.warning(
            "Backend is online, but the summary query is still catching up. "
            "Refresh in a moment."
        )
        return

    metrics = st.columns(6)
    metrics[0].metric("Tokens observed", summary.get("tokens", 0))
    metrics[1].metric("Raw events", summary.get("events", 0))
    metrics[2].metric("Events / min", summary.get("events_per_minute", 0))
    metrics[3].metric("Graduated", summary.get("migrated_tokens", 0))
    metrics[4].metric("Feed", "Connected" if summary.get("feed_connected") else "Paused")
    metrics[5].metric("Mode", str(summary.get("trading_mode", "paper")).upper())

    if page == "Live scanner":
        render_scanner(tokens)
    elif page == "Opportunities":
        render_research_queue()
    elif page == "Wallet intelligence":
        render_wallet_intelligence()
    elif page == "Paper trading":
        render_paper_trading()
    elif page == "Model performance":
        render_model_readiness()
    elif page == "System health":
        render_health(feed, summary)
    else:
        st.subheader(page)
        st.info(
            "This view is staged for a later milestone. It will activate when its backing data "
            "pipeline is implemented—no placeholder scores or invented performance numbers."
        )


def render_paper_trading() -> None:
    strategy: Dict[str, Any] = safe_api_get("/paper/strategy", {})
    st.subheader("Paper trading strategy")
    st.caption(
        "Simulated only — no real orders. Rules follow the vault's Risk_Rules / Prompt_05 spec."
    )
    if not strategy:
        st.info("Strategy configuration is temporarily unavailable.")
        return

    cols = st.columns(4)
    cols[0].metric("Max position", f"{strategy.get('max_position_sol', 0)} SOL")
    cols[1].metric("Assumed slippage", f"{strategy.get('slippage_bps', 0) / 100:.1f}%")
    cols[2].metric("Stop-loss", f"-{strategy.get('stop_loss_drawdown', 0):.0%}")
    cols[3].metric("Min model score", f"{strategy.get('min_model_score', 0):.2f}")

    ladder = strategy.get("take_profit_ladder", [])
    st.markdown("**Staged take-profit ladder**")
    rows = [
        {"Sell": f"{int(step['fraction'] * 100)}%", "At multiple": f"{step['multiple']:g}x"}
        for step in ladder
    ]
    rows.append(
        {
            "Sell": f"{int((1 - sum(s['fraction'] for s in ladder)) * 100)}%",
            "At multiple": f"trailing stop ({strategy.get('trailing_stop_drawdown', 0):.0%} off peak)",
        }
    )
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.markdown("**Entry filters (all must pass)**")
    for item in strategy.get("entry_filters", []):
        st.markdown(f"- {item}")

    st.divider()
    st.subheader("Track record")
    st.caption("Simulated positions opened when a token cleared the alpha alert bar.")
    record: Dict[str, Any] = safe_api_get("/paper/trades?limit=200", {})
    summary = record.get("summary", {}) if record else {}
    trades = record.get("trades", []) if record else []
    if not trades:
        st.info(
            "No paper trades yet — none have cleared the alert bar. They open "
            "automatically once a token scores high enough."
        )
    else:
        usd = summary.get("total_pnl_usd")
        sol_px = summary.get("sol_usd_price")
        cols = st.columns(6)
        cols[0].metric("Open", summary.get("open", 0))
        cols[1].metric("Closed", summary.get("closed", 0))
        wr = summary.get("win_rate")
        cols[2].metric("Win rate", f"{wr:.0%}" if wr is not None else "—")
        cols[3].metric("Net PnL (SOL)", f"{summary.get('total_pnl_sol', 0):.4f}")
        cols[4].metric(
            "Net PnL (USD)",
            f"${usd:,.2f}" if usd is not None else "—",
            help=f"SOL ${sol_px}" if sol_px else None,
        )
        cols[5].metric("Best multiple", f"{summary.get('best_multiple', 0):.2f}×")
        st.dataframe(
            [
                {
                    "Opened": token_age(t.get("opened_at")),
                    "Status": t.get("status"),
                    "Entry alpha": t.get("entry_alpha_score"),
                    "Sold": f"{t.get('fraction_sold', 0):.0%}",
                    "Realized x": t.get("realized_multiple") or "—",
                    "PnL (SOL)": round(t.get("realized_pnl_sol", 0), 5),
                    "Peak x": t.get("max_unrealized_multiple") or "—",
                    "Mint": t.get("mint"),
                }
                for t in trades
            ],
            use_container_width=True,
            hide_index=True,
        )

        st.markdown("**Expectancy by entry alpha** — the edge test")
        st.caption(
            "Edge exists only if a higher-alpha bucket is net-positive. All-negative "
            "or flat = the entry signal has no tradeable edge (a valid, money-saving answer)."
        )
        exp: Dict[str, Any] = safe_api_get("/paper/expectancy", {})
        buckets = exp.get("buckets", []) if exp else []
        if not buckets:
            st.info("Not enough closed trades yet.")
        else:
            st.dataframe(
                [
                    {
                        "Alpha bucket": b["alpha_bucket"],
                        "Trades": b["trades"],
                        "Win rate": f"{b['win_rate']:.0%}",
                        "Avg PnL (SOL)": b["avg_pnl_sol"],
                        "Total PnL (SOL)": b["total_pnl_sol"],
                        "Avg realized x": b["avg_realized_multiple"] or "—",
                        "Avg peak x": b["avg_peak_multiple"] or "—",
                    }
                    for b in buckets
                ],
                use_container_width=True,
                hide_index=True,
            )


def render_scanner(tokens: List[Dict[str, Any]]) -> None:
    st.subheader("Live token scanner")
    st.caption("Auto-refreshing every five seconds from immutable launch and migration events.")
    if not tokens:
        st.info("No tokens captured yet. Waiting for the live launch feed.")
        return

    rows = [
        {
            "Name": token.get("name") or "Unknown",
            "Symbol": token.get("symbol") or "—",
            "Age": token_age(token.get("first_seen_at")),
            "Initial MC (SOL)": token.get("initial_market_cap_sol") or "—",
            "Status": token.get("status") or "—",
            "Mint": token.get("mint"),
        }
        for token in tokens
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.subheader("Token detail")
    token_by_mint = {str(token["mint"]): token for token in tokens}
    token_options = list(token_by_mint)
    remembered_mint = st.session_state.get("remembered_token_mint")
    selected_index = token_options.index(remembered_mint) if remembered_mint in token_options else 0
    selected_mint = st.selectbox(
        "Inspect token",
        options=token_options,
        index=selected_index,
        format_func=lambda mint: (
            f"{token_by_mint[mint].get('name') or 'Unknown'} "
            f"({token_by_mint[mint].get('symbol') or '—'})"
        ),
    )
    st.session_state["remembered_token_mint"] = selected_mint
    detail: Dict[str, Any] = safe_api_get(f"/tokens/{quote(selected_mint)}", {})
    if not detail:
        st.warning("Token detail is temporarily unavailable.")
        return

    left, middle, right = st.columns(3)
    left.metric("Initial market cap", f"{detail.get('initial_market_cap_sol') or '—'} SOL")
    middle.metric("Status", str(detail.get("status") or "unknown").upper())
    right.metric("Recorded events", len(detail.get("events", [])))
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


def render_health(feed: Dict[str, Any], summary: Dict[str, Any]) -> None:
    rpc: Dict[str, Any] = safe_api_get("/feed/rpc", {})

    st.subheader("Launch feed — PumpPortal")
    launch = st.columns(4)
    launch[0].metric("Connected", "Yes" if summary.get("feed_connected") else "No")
    launch[1].metric("Tokens observed", summary.get("tokens", 0))
    launch[2].metric("Raw events", summary.get("events", 0))
    launch[3].metric("Events / min", summary.get("events_per_minute", 0))

    st.subheader("On-chain trade feed — Solana RPC (selective)")
    st.caption(
        "Per-token trade streaming for recently launched tokens. Free public RPC; "
        "watched count is bounded for sustainability."
    )
    trade = st.columns(4)
    trade[0].metric("Connected", "Yes" if rpc.get("connected") else "No")
    trade[1].metric("Watching tokens", rpc.get("watched_tokens", 0))
    trade[2].metric("Trades stored", f"{rpc.get('events_stored', 0):,}")
    trade[3].metric("Data pulled", f"{rpc.get('bytes_received', 0) / 1_000_000:.1f} MB")
    if rpc.get("reconnects"):
        st.caption(f"Reconnects: {rpc.get('reconnects')}  ·  last error: {rpc.get('last_error') or '—'}")

    st.markdown(
        """
        **Services** · FastAPI online · PostgreSQL online · Redis online
        · Paid trade stream disabled (using free on-chain) · **Live execution disabled**
        """
    )


def render_wallet_intelligence() -> None:
    creators: List[Dict[str, Any]] = safe_api_get("/wallet/creators?limit=100", [])
    st.subheader("Creator wallet intelligence")
    st.caption(
        "Creator reputation from launch history and realized graduation/rug outcomes. "
        "Trader smart-money scoring activates once trade ingestion is enabled."
    )
    if not creators:
        st.info("No creator wallets observed yet.")
        return

    creator_rows = [
        {
            "Wallet": creator.get("wallet"),
            "Reputation": str(creator.get("reputation_band", "—")).replace("_", " "),
            "Score": creator.get("reputation_score", "—"),
            "Launches": creator.get("launch_count", 0),
            "Graduated": creator.get("graduated_count", 0),
            "Rugged": creator.get("rugged_count", 0),
            "Observed grad rate": f"{creator.get('observed_graduation_rate', 0):.1%}",
            "Avg initial MC (SOL)": creator.get("average_initial_market_cap_sol") or "—",
            "Sample": str(creator.get("data_maturity", "insufficient_sample")).replace("_", " "),
        }
        for creator in creators
    ]
    st.dataframe(creator_rows, use_container_width=True, hide_index=True)

    bands = Counter(str(c.get("reputation_band", "—")) for c in creators)
    band_cols = st.columns(len(bands) or 1)
    for column, (band, count) in zip(band_cols, sorted(bands.items())):
        column.metric(band.replace("_", " "), count)

    st.divider()
    st.subheader("Smart-money & sniper traders")
    st.caption(
        "Trading wallets ranked by how often their early buys graduate, vs how often "
        "they dump. High rug score = sniper/dump behavior."
    )
    traders: List[Dict[str, Any]] = safe_api_get("/wallet/traders?limit=50&min_tokens=3", [])
    if not traders:
        st.info("No trader wallets with enough history yet — accrues as trades stream in.")
    else:
        trader_rows = [
            {
                "Wallet": t.get("wallet"),
                "Band": str(t.get("band", "—")).replace("_", " "),
                "Smart score": t.get("smart_money_score", 0),
                "Rug score": t.get("rug_score", 0),
                "Tokens": t.get("tokens_traded", 0),
                "Winners": t.get("winners_bought", 0),
                "Early entries": t.get("early_entries", 0),
                "Dumps": t.get("dumps", 0),
            }
            for t in traders
        ]
        st.dataframe(trader_rows, use_container_width=True, hide_index=True)

    wallet_by_address = {str(creator["wallet"]): creator for creator in creators}
    wallet_options = list(wallet_by_address)
    remembered_wallet = st.session_state.get("remembered_creator_wallet")
    selected_index = (
        wallet_options.index(remembered_wallet) if remembered_wallet in wallet_options else 0
    )
    selected_wallet = st.selectbox(
        "Inspect creator",
        options=wallet_options,
        index=selected_index,
        format_func=lambda address: (
            f"{address[:6]}…{address[-6:]} · "
            f"{wallet_by_address[address].get('launch_count', 0)} launch(es)"
        ),
    )
    st.session_state["remembered_creator_wallet"] = selected_wallet
    detail: Dict[str, Any] = safe_api_get(f"/wallet/{quote(selected_wallet)}", {})
    if not detail:
        st.warning("Creator detail is temporarily unavailable.")
        return

    metrics = st.columns(4)
    metrics[0].metric("Reputation", str(detail.get("reputation_band", "—")).replace("_", " "))
    metrics[1].metric("Score", detail.get("reputation_score", "—"))
    metrics[2].metric("Launches", detail.get("launch_count", 0))
    metrics[3].metric(
        "Observed graduation rate", f"{detail.get('observed_graduation_rate', 0):.1%}"
    )
    reasons = detail.get("reputation_reasons") or []
    if reasons:
        st.caption("Why: " + "; ".join(reasons))
    st.code(selected_wallet, language=None)
    token_rows = [
        {
            "Name": token.get("name") or "Unknown",
            "Symbol": token.get("symbol") or "—",
            "Age": token_age(token.get("first_seen_at")),
            "Initial MC (SOL)": token.get("initial_market_cap_sol") or "—",
            "Status": token.get("status") or "—",
            "Mint": token.get("mint"),
        }
        for token in detail.get("tokens", [])
    ]
    st.dataframe(token_rows, use_container_width=True, hide_index=True)


def render_research_queue() -> None:
    queue: List[Dict[str, Any]] = safe_api_get("/opportunities?limit=100", [])
    st.subheader("Research queue")
    st.caption(
        "Structural + trade screening. This is risk/eligibility triage, not a buy "
        "recommendation or graduation probability."
    )
    if not queue:
        st.info("Waiting for enough launch history to screen.")
        return

    eligible = sum(1 for item in queue if item.get("trade_eligible"))
    have_trades = sum(1 for item in queue if item.get("trade_count", 0) > 0)
    if have_trades == 0:
        st.info(
            "Screening on creator/structural signals only — buy/sell flow and holder "
            "concentration populate once trade ingestion is enabled."
        )
    else:
        st.success(f"{eligible} token(s) currently pass the trade-eligibility gate.")

    rows = [
        {
            "Name": item.get("name") or "Unknown",
            "Symbol": item.get("symbol") or "—",
            "Age": token_age(item.get("first_seen_at")),
            "Alpha": item.get("alpha_score", 0),
            "Alert": "🚨" if item.get("alpha_alert_eligible") else "",
            "Structural risk": item.get("structural_risk_score", 0),
            "Band": str(item.get("risk_band", "—")).replace("_", " "),
            "Trades": item.get("trade_count", 0),
            "Holders": item.get("estimated_holders", 0),
            "Net SOL": item.get("net_sol_flow", 0),
            "Dev sold": item.get("creator_sold", False),
            "Snipers": item.get("sniper_buyers", 0),
            "Creator launches": item.get("creator_launch_count", 0),
            "Creator graduates": item.get("creator_graduated_count", 0),
            "Why": "; ".join(item.get("reasons", [])),
            "Trade eligible": item.get("trade_eligible", False),
            "Mint": item.get("mint"),
        }
        for item in queue
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    high_risk = sum(1 for item in queue if item.get("risk_band") == "high_structural_risk")
    caution = sum(1 for item in queue if item.get("risk_band") == "caution")
    limited = sum(1 for item in queue if item.get("risk_band") == "limited_evidence")
    counts = st.columns(3)
    counts[0].metric("High structural risk", high_risk)
    counts[1].metric("Caution", caution)
    counts[2].metric("Limited evidence", limited)


def render_model_readiness() -> None:
    readiness: Dict[str, Any] = safe_api_get("/model/readiness", {})
    st.subheader("Graduation model readiness")
    st.caption(
        "Dataset gate for the first chronological graduation model. Training remains disabled "
        "until labels and time-windowed features meet minimum sample requirements."
    )
    if not readiness:
        st.warning("Model readiness data is temporarily unavailable.")
        return

    status_text = "READY FOR TRAINING" if readiness.get("ready_for_training") else "COLLECTING DATA"
    if readiness.get("ready_for_training"):
        st.success(status_text)
    else:
        st.warning(status_text)

    metrics = st.columns(5)
    metrics[0].metric("Tokens", readiness.get("total_tokens", 0))
    metrics[1].metric("Graduated labels", readiness.get("positive_labels", 0))
    metrics[2].metric("Final negative labels", readiness.get("negative_labels", 0))
    metrics[3].metric("Feature rows", readiness.get("feature_rows", 0))
    metrics[4].metric("Label coverage", f"{readiness.get('label_coverage', 0):.1%}")

    requirements = readiness.get("requirements", {})
    progress_rows = [
        {
            "Requirement": name.replace("_", " "),
            "Observed": readiness.get(name, 0),
            "Minimum": minimum,
            "Met": readiness.get(name, 0) >= minimum,
        }
        for name, minimum in requirements.items()
    ]
    st.dataframe(progress_rows, use_container_width=True, hide_index=True)
    feature_windows = readiness.get("feature_windows", {})
    if feature_windows:
        st.markdown("**Stored feature windows**")
        window_columns = st.columns(len(feature_windows))
        for column, (window, count) in zip(window_columns, feature_windows.items()):
            column.metric(f"{window}s", count)
    st.markdown(
        f"**Target:** `{readiness.get('target')}`  ·  "
        f"**Split:** `{readiness.get('split_strategy')}`"
    )

    st.divider()
    st.subheader("Baseline graduation model")
    evaluation: Dict[str, Any] = safe_api_get("/model/evaluation", {}, timeout=25)
    if not evaluation:
        st.info("Model evaluation is temporarily unavailable.")
        return
    if evaluation.get("status") != "trained":
        st.info(
            evaluation.get("note", "Not enough labeled signal to fit the baseline yet.")
            + f"  (samples: {evaluation.get('samples', 0)})"
        )
        return

    st.caption(
        "Dependency-free logistic baseline, chronological train/test split. Early directional "
        "signal on a small positive count — not yet statistically robust."
    )
    cols = st.columns(4)
    cols[0].metric("Test AUC", f"{evaluation.get('test_auc') or 0:.3f}")
    cols[1].metric("Top-bucket lift", f"{evaluation.get('top_bucket_lift_vs_base') or 0:.2f}×")
    cols[2].metric("Test base rate", f"{evaluation.get('test_base_rate', 0):.1%}")
    cols[3].metric("Test samples", evaluation.get("test_size", 0))

    buckets = evaluation.get("lift_buckets", [])
    if buckets:
        st.markdown("**Graduation rate by predicted-score bucket (test set)**")
        st.dataframe(
            [
                {
                    "Bucket": b["bucket"],
                    "Count": b["count"],
                    "Graduation rate": f"{b['graduation_rate']:.1%}",
                    "Lift vs base": b["lift_vs_base"],
                }
                for b in buckets
            ],
            use_container_width=True,
            hide_index=True,
        )
    features = evaluation.get("top_features", [])
    if features:
        st.markdown("**Most influential features (standardized weight)**")
        st.dataframe(
            [{"Feature": f["feature"].replace("_", " "), "Weight": f["weight"]} for f in features],
            use_container_width=True,
            hide_index=True,
        )

    st.divider()
    st.subheader("Edge over time")
    st.caption(
        "Periodic retrain snapshots. Watch AUC and top-bucket lift as positive labels "
        "accumulate — edge is real once these hold up at a meaningful positive count."
    )
    history: List[Dict[str, Any]] = safe_api_get("/model/history?limit=500", [])
    trained = [h for h in history if h.get("status") == "trained" and h.get("test_auc") is not None]
    if len(trained) < 2:
        st.info(
            f"Collecting snapshots ({len(history)} so far). The trend appears once a few "
            "retrains have run — leave the system collecting."
        )
    else:
        frame = pd.DataFrame(
            [
                {
                    "time": h["computed_at"],
                    "Test AUC": h.get("test_auc"),
                    "Top-bucket lift": h.get("top_bucket_lift"),
                    "Positive labels": h.get("positive_labels"),
                }
                for h in trained
            ]
        ).set_index("time")
        st.line_chart(frame[["Test AUC", "Top-bucket lift"]])
        st.line_chart(frame[["Positive labels"]])
        latest = trained[-1]
        cols = st.columns(3)
        cols[0].metric("Latest AUC", f"{latest.get('test_auc') or 0:.3f}")
        cols[1].metric("Latest lift", f"{latest.get('top_bucket_lift') or 0:.2f}×")
        cols[2].metric("Positive labels", latest.get("positive_labels", 0))


render_dashboard()
