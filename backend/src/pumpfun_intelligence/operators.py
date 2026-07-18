"""Operator clustering (Wallet_Graph_Plan Phase C).

Groups wallets into OPERATORS — the entities behind rotating wallets — from
two edge types:

1. Funding edges: wallets sharing a funding parent (wallet_lineage), with
   guards so infrastructure cannot glue unrelated wallets together: known
   CEX parents never form edges, and parents funding more than
   ``INFRA_CHILD_CAP`` tracked wallets are treated as infra, not operators.
2. Same-slot co-buy edges: wallet pairs that buy the same mint in the same
   slot across >= ``COBUY_MIN_MINTS`` distinct mints (bundled execution
   fingerprint). Only small same-slot groups count — large groups are
   organic rushes, not bundles.

Pure functions over plain rows so clustering is unit-testable and the
Phase D study can rebuild clusters from time-filtered edges (point-in-time
discipline: pass only edges observed before the decision moment).
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import combinations
from typing import Optional

INFRA_CHILD_CAP = 150   # funder with more tracked children = infra, not operator
COBUY_MIN_MINTS = 3     # pair must co-buy in-slot on >= this many mints
COBUY_MAX_GROUP = 6     # same-slot buyer groups larger than this are organic


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:  # path compression
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def funding_edges(
    lineage_rows: Iterable[tuple[str, Optional[str], str]],
    known_cex: frozenset[str] | set[str] = frozenset(),
) -> list[tuple[str, str]]:
    """(wallet, funded_by, status) rows -> operator-safe funding edges."""
    children: dict[str, list[str]] = defaultdict(list)
    for wallet, funded_by, status in lineage_rows:
        if status != "resolved" or not funded_by or funded_by in known_cex:
            continue
        children[funded_by].append(wallet)
    edges: list[tuple[str, str]] = []
    for funder, kids in children.items():
        if len(kids) > INFRA_CHILD_CAP:
            continue  # infra hub: would glue unrelated wallets together
        for kid in kids:
            edges.append((funder, kid))
    return edges


def cobuy_edges(
    buys: Iterable[tuple[str, int, str]],
    min_mints: int = COBUY_MIN_MINTS,
    max_group: int = COBUY_MAX_GROUP,
) -> list[tuple[str, str]]:
    """(mint, slot, wallet) buy rows -> repeated same-slot co-buy edges."""
    groups: dict[tuple[str, int], set[str]] = defaultdict(set)
    for mint, slot, wallet in buys:
        groups[(mint, slot)].add(wallet)
    pair_mints: dict[tuple[str, str], set[str]] = defaultdict(set)
    for (mint, _slot), wallets in groups.items():
        if not 2 <= len(wallets) <= max_group:
            continue
        for a, b in combinations(sorted(wallets), 2):
            pair_mints[(a, b)].add(mint)
    return [pair for pair, mints in pair_mints.items() if len(mints) >= min_mints]


@dataclass
class OperatorStats:
    operator_id: str
    wallets: int = 0
    creators: int = 0
    launches: int = 0
    graduations: int = 0
    creator_wallets: list[str] = field(default_factory=list)

    @property
    def graduation_rate(self) -> Optional[float]:
        return self.graduations / self.launches if self.launches else None


def cluster_operators(
    edge_sets: Iterable[Iterable[tuple[str, str]]],
) -> dict[str, str]:
    """Union all edge sets -> {wallet: operator_id}. Singletons excluded."""
    uf = UnionFind()
    for edges in edge_sets:
        for a, b in edges:
            uf.union(a, b)
    return {wallet: uf.find(wallet) for wallet in list(uf.parent)}


def operator_stats(
    membership: dict[str, str],
    creator_launches: Iterable[tuple[str, int, int]],
) -> dict[str, OperatorStats]:
    """membership + (creator_wallet, launches, graduations) -> per-operator stats."""
    stats: dict[str, OperatorStats] = {}
    members_by_op = Counter(membership.values())
    for _wallet, op in membership.items():
        entry = stats.setdefault(op, OperatorStats(operator_id=op))
        entry.wallets = members_by_op[op]
    for creator, launches, grads in creator_launches:
        op = membership.get(creator)
        if op is None:
            continue
        entry = stats[op]
        entry.creators += 1
        entry.launches += launches
        entry.graduations += grads
        entry.creator_wallets.append(creator)
    return stats
