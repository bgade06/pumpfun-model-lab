"""Application-wide Streamlit styles kept separate from page behavior."""

import streamlit as st


def apply_global_styles() -> None:
    """Apply the small shared visual system used by every page."""

    st.markdown(
        """
        <style>
        .stApp { background: #07110d; color: #ecfff6; }
        [data-testid="stSidebar"] {
            background: #0a1711;
            border-right: 1px solid #173426;
        }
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
        .eyebrow {
            color: #65e99f;
            font-size: 0.78rem;
            letter-spacing: 0.14em;
            font-weight: 700;
        }
        .hero h1 { margin: 7px 0 4px; font-size: 2.25rem; }
        .muted { color: #8daf9c; }
        .status-pill {
            display: inline-block;
            border: 1px solid #275c40;
            border-radius: 999px;
            padding: 5px 10px;
            background: #10261b;
            color: #8fffc0;
            font-size: 0.8rem;
        }
        .status-failed, .status-cancelled {
            border-color: #7d3434;
            background: #2a1515;
            color: #ffb1b1;
        }
        .status-queued, .status-running {
            border-color: #7a6329;
            background: #29220f;
            color: #ffe093;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
