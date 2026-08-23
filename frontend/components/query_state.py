"""Small URL-state helpers for durable resource selections."""

import streamlit as st


def query_value(key: str) -> str | None:
    value = st.query_params.get(key)
    if isinstance(value, list):
        return str(value[-1]) if value else None
    return str(value) if value else None


def set_query_value(key: str, value: str | None) -> None:
    if value:
        if query_value(key) != value:
            st.query_params[key] = value
    elif key in st.query_params:
        del st.query_params[key]
