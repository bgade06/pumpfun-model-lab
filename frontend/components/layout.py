"""Shared visual structure for thin-client pages."""

from html import escape

import streamlit as st


def page_header(title: str, description: str, *, eyebrow: str = "MODEL LAB") -> None:
    """Render one consistent page introduction."""

    st.markdown(
        f"""
        <div class="hero">
          <div class="eyebrow">{escape(eyebrow)}</div>
          <h1>{escape(title)}</h1>
          <div class="muted">{escape(description)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def status_badge(status: str) -> None:
    """Display a backend-owned lifecycle status without changing its meaning."""

    normalized = status.replace("_", " ").upper()
    st.markdown(
        f'<span class="status-pill status-{escape(status)}">{escape(normalized)}</span>',
        unsafe_allow_html=True,
    )


def evidence_identifier(label: str, value: object) -> None:
    """Show immutable IDs and fingerprints in a copyable form."""

    st.caption(label)
    st.code(str(value or "—"), language=None)
