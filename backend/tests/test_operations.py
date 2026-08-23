"""Pure operational identity and metric-format checks."""

from pumpfun_intelligence.operations.leadership import leadership_key
from pumpfun_intelligence.operations.metrics import HttpMetrics


def test_leadership_keys_are_stable_and_role_specific() -> None:
    assert leadership_key("ingestion") == leadership_key("ingestion")
    assert leadership_key("ingestion") != leadership_key("worker")
    assert -(2**63) <= leadership_key("ingestion") < 2**63


def test_http_metrics_have_bounded_route_labels() -> None:
    metrics = HttpMetrics()
    metrics.observe(
        method="GET",
        path="/api/v1/training-runs/{run_id}",
        status_code=200,
        duration=0.25,
    )

    rendered = metrics.render()

    assert "pumpfun_http_requests_total" in rendered
    assert 'path="/api/v1/training-runs/{run_id}"' in rendered
    assert " 1\n" in rendered
    assert " 0.250000000\n" in rendered
