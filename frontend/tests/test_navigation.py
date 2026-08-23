"""Navigation contract for the model and forward-paper workflows."""

from navigation import PAGE_GROUPS, PAGE_TITLES


def test_navigation_exposes_model_and_paper_lab_workflows() -> None:
    assert PAGE_GROUPS["Model Lab"] == (
        "Data Catalog",
        "Experiment Builder",
        "Training Runs",
        "Model Registry",
        "Historical Evaluation",
    )
    assert PAGE_GROUPS["Paper Lab"] == (
        "Strategy Builder",
        "Paper Runs",
        "Outcome Comparison",
    )
    assert set(PAGE_TITLES) == {
        "Data Catalog",
        "Experiment Builder",
        "Training Runs",
        "Model Registry",
        "Historical Evaluation",
        "Strategy Builder",
        "Paper Runs",
        "Outcome Comparison",
        "Live Data",
        "System Health",
    }
    assert PAGE_GROUPS["Market Data"] == ("Live Data",)
