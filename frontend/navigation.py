"""Native Streamlit navigation for the model and forward-paper workflows."""

from collections.abc import Callable

import streamlit as st

from api_client import ApiClient
from pages import (
    data_catalog,
    evaluation,
    experiment_builder,
    live_data,
    model_registry,
    outcomes,
    paper_runs,
    strategy_builder,
    system_health,
    training_runs,
)

PAGE_GROUPS = {
    "Model Lab": (
        "Data Catalog",
        "Experiment Builder",
        "Training Runs",
        "Model Registry",
        "Historical Evaluation",
    ),
    "Paper Lab": ("Strategy Builder", "Paper Runs", "Outcome Comparison"),
    "Market Data": ("Live Data",),
    "Operations": ("System Health",),
}
PAGE_TITLES = tuple(title for titles in PAGE_GROUPS.values() for title in titles)


def _page_renderer(render: Callable[..., None], client: ApiClient, **kwargs: object):
    """Bind one API client and navigation callbacks to a no-argument page."""

    return lambda: render(client, **kwargs)


def build_navigation(client: ApiClient):
    """Build the page graph and durable-resource cross-links."""

    def open_run(run_id: str) -> None:
        st.switch_page(training_page, query_params={"run_id": run_id})

    def open_artifact(artifact_id: str) -> None:
        st.switch_page(registry_page, query_params={"artifact_id": artifact_id})

    catalog_page = st.Page(
        _page_renderer(data_catalog.render, client),
        title="Data Catalog",
        url_path="data-catalog",
        default=True,
    )
    builder_page = st.Page(
        _page_renderer(experiment_builder.render, client, open_run=open_run),
        title="Experiment Builder",
        url_path="experiment-builder",
    )
    training_page = st.Page(
        _page_renderer(training_runs.render, client, open_artifact=open_artifact),
        title="Training Runs",
        url_path="training-runs",
    )
    registry_page = st.Page(
        _page_renderer(model_registry.render, client, open_run=open_run),
        title="Model Registry",
        url_path="model-registry",
    )
    evaluation_page = st.Page(
        _page_renderer(evaluation.render, client),
        title="Historical Evaluation",
        url_path="historical-evaluation",
    )
    pages = {
        "Model Lab": [
            catalog_page,
            builder_page,
            training_page,
            registry_page,
            evaluation_page,
        ],
        "Paper Lab": [
            st.Page(
                _page_renderer(strategy_builder.render, client),
                title="Strategy Builder",
                url_path="strategy-builder",
            ),
            st.Page(
                _page_renderer(paper_runs.render, client),
                title="Paper Runs",
                url_path="paper-runs",
            ),
            st.Page(
                _page_renderer(outcomes.render, client),
                title="Outcome Comparison",
                url_path="outcome-comparison",
            ),
        ],
        "Market Data": [
            st.Page(
                _page_renderer(live_data.render, client),
                title="Live Data",
                url_path="live-data",
            ),
        ],
        "Operations": [
            st.Page(
                _page_renderer(system_health.render, client),
                title="System Health",
                url_path="system-health",
            )
        ],
    }
    return st.navigation(pages, position="sidebar", expanded=True)


__all__ = ["PAGE_GROUPS", "PAGE_TITLES", "build_navigation"]
