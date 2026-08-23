"""Capability-driven data catalog page."""

from typing import Any

import streamlit as st

from components.feedback import render_api_error
from components.layout import page_header


def render(client: Any) -> None:
    page_header(
        "Data Catalog",
        "Inspect the point-in-time signals the backend can safely materialize for a run.",
    )
    result = client.experiment_capabilities()
    if not result.ok:
        render_api_error(result.error, context="Data catalog")
        return

    capabilities = result.data or {}
    features = capabilities.get("features") or []
    versions = st.columns(4)
    versions[0].metric("Catalog", capabilities.get("feature_catalog_version", "—"))
    versions[1].metric("Feature schema", capabilities.get("feature_schema_version", "—"))
    versions[2].metric("Experiment schema", capabilities.get("experiment_schema_version", "—"))
    versions[3].metric("Selectable signals", len(features))

    horizons = capabilities.get("observation_horizons_seconds") or []
    st.caption(
        "Observation horizons: "
        + (", ".join(f"{value}s" for value in horizons) if horizons else "not reported")
    )
    if not features:
        st.info("The backend returned a valid catalog with no selectable features.")
        return

    controls = st.columns([2, 1, 1])
    search = controls[0].text_input("Search features", placeholder="wallet, flow, market cap…")
    sources = sorted({str(item.get("source") or "Unknown") for item in features})
    source = controls[1].selectbox("Source", ["All", *sources])
    horizon = controls[2].selectbox("Available by", ["Any", *horizons])

    filtered = []
    for feature in features:
        searchable = " ".join(
            str(feature.get(key) or "")
            for key in ("key", "label", "description", "source", "caveat")
        ).lower()
        if search and search.lower() not in searchable:
            continue
        if source != "All" and feature.get("source") != source:
            continue
        if horizon != "Any" and feature.get("minimum_observation_seconds", 0) > horizon:
            continue
        filtered.append(feature)

    if not filtered:
        st.info("No features match the current filters.")
        return

    st.dataframe(
        [
            {
                "Feature": item.get("label"),
                "Key": item.get("key"),
                "Type": item.get("value_type"),
                "Unit": item.get("unit") or "—",
                "Available after": f"{item.get('minimum_observation_seconds', 0)}s",
                "Nullable": bool(item.get("nullable")),
                "Source": item.get("source"),
                "Description": item.get("description"),
            }
            for item in filtered
        ],
        use_container_width=True,
        hide_index=True,
    )

    caveated = [item for item in filtered if item.get("caveat")]
    if caveated:
        with st.expander(f"Provider and interpretation limitations ({len(caveated)})"):
            for item in caveated:
                st.markdown(f"**{item.get('label')}** — {item.get('caveat')}")

    with st.expander("Raw capability contract"):
        st.json(capabilities)
