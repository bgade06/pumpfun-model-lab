from pumpfun_intelligence.operators import (
    INFRA_CHILD_CAP,
    cluster_operators,
    cobuy_edges,
    funding_edges,
    operator_stats,
)


def test_funding_edges_link_siblings_through_parent() -> None:
    rows = [("kid1", "funder", "resolved"), ("kid2", "funder", "resolved")]
    membership = cluster_operators([funding_edges(rows)])
    assert membership["kid1"] == membership["kid2"]


def test_cex_parents_never_form_edges() -> None:
    rows = [("kid1", "CEX", "resolved"), ("kid2", "CEX", "resolved")]
    assert funding_edges(rows, known_cex={"CEX"}) == []


def test_infra_hubs_excluded_by_child_cap() -> None:
    rows = [(f"kid{i}", "hub", "resolved") for i in range(INFRA_CHILD_CAP + 1)]
    assert funding_edges(rows) == []


def test_non_resolved_rows_ignored() -> None:
    assert funding_edges([("kid", "parent", "deep")]) == []


def test_cobuy_requires_repeated_mints() -> None:
    # a+b co-buy in-slot on 3 mints -> edge; a+c only once -> no edge
    buys = []
    for i, mint in enumerate(("m1", "m2", "m3")):
        buys += [(mint, 100 + i, "a"), (mint, 100 + i, "b")]
    buys += [("m4", 200, "a"), ("m4", 200, "c")]
    edges = cobuy_edges(buys)
    assert ("a", "b") in edges
    assert ("a", "c") not in edges


def test_cobuy_ignores_large_organic_groups() -> None:
    buys = [("m1", 100, f"w{i}") for i in range(10)]
    assert cobuy_edges(buys, min_mints=1) == []


def test_two_hop_funding_chain_forms_one_operator() -> None:
    rows = [("mid", "top", "resolved"), ("leaf", "mid", "resolved")]
    membership = cluster_operators([funding_edges(rows)])
    assert membership["leaf"] == membership["top"]


def test_operator_stats_aggregate_across_creator_wallets() -> None:
    rows = [("c1", "funder", "resolved"), ("c2", "funder", "resolved")]
    membership = cluster_operators([funding_edges(rows)])
    stats = operator_stats(membership, [("c1", 5, 1), ("c2", 3, 2)])
    op = stats[membership["c1"]]
    assert op.creators == 2
    assert op.launches == 8
    assert op.graduations == 3
    assert op.graduation_rate == 3 / 8
