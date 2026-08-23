"""Streamlit composition root; durable application state stays behind FastAPI."""

import streamlit as st

from api_client import ApiClient
from navigation import build_navigation
from styles import apply_global_styles


def main() -> None:
    """Configure the shell, build navigation, and run the selected page."""

    st.set_page_config(
        page_title="Pump.fun Model Lab",
        page_icon="◉",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    apply_global_styles()
    client = ApiClient()
    navigation = build_navigation(client)

    with st.sidebar:
        st.divider()
        st.caption("Execution mode")
        st.success("PAPER ONLY", icon="🛡️")
        st.caption(f"API: {client.base_url}")
        if st.button("Refresh current page", use_container_width=True):
            st.rerun()

    navigation.run()


if __name__ == "__main__":
    main()
