"""Caller-depth walker for the enrichment stage.

``walk_methods`` returns non-generated, non-trivial methods in
reverse-topological order (callees before callers) so that each method's
enrichment prompt can reference the already-computed specs of the methods it
invokes.

Cycles are handled via strongly-connected-component (SCC) condensation: each
SCC is treated as an atomic unit and its members are ordered by FQN for
determinism.  The condensed DAG is then reverse-topologically sorted so that
leaf SCCs (pure callees) are emitted first.

Algorithm (contracts/enricher.md §Semantics §Walker order):
1. Collect all non-generated, non-trivial MethodNodes.
2. Build a directed call graph from INVOKES edges.
3. Compute SCC condensation (NetworkX ``condensation``).
4. Reverse-topologically sort the condensed DAG.
5. Within each SCC, sort method IDs by FQN for determinism.
6. Emit only methods that pass the optional ``module_filter``.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

import networkx as nx
import structlog

from code_analyzer.graph.models import MethodNode
from code_analyzer.logging_events import EVENT_ENRICHMENT_WALKER_STARTED

if TYPE_CHECKING:
    from code_analyzer.graph.store import GraphStore

logger = structlog.get_logger(__name__)


def walk_methods(
    graph_store: GraphStore,
    module_filter: str | None = None,
) -> Iterator[MethodNode]:
    """Yield enrichment-eligible methods in caller-depth (reverse-topological) order.

    Args:
        graph_store: Graph backend to query for nodes and edges.
        module_filter: Optional substring matched against ``method.artifact``
            (the Maven module coordinate).  Methods whose ``artifact`` does not
            contain this string are silently skipped at emit time; they are
            *still* included when computing the call-graph topology so that
            cross-module INVOKES edges contribute to the correct ordering of
            in-scope methods.

    Yields:
        :class:`~code_analyzer.graph.models.MethodNode` instances in
        caller-depth order.  Generated (``is_generated=True``) and trivial
        (``is_trivial=True``) methods are never yielded.
    """
    # ------------------------------------------------------------------
    # Step 1: collect all non-generated, non-trivial MethodNodes.
    # ------------------------------------------------------------------
    all_methods: dict[str, MethodNode] = {}
    for node in graph_store.get_nodes_by_kind("MethodNode"):
        if not isinstance(node, MethodNode):
            continue
        if not node.is_generated and not node.is_trivial:
            all_methods[node.id] = node

    logger.info(
        EVENT_ENRICHMENT_WALKER_STARTED,
        total_eligible=len(all_methods),
        module_filter=module_filter,
    )

    if not all_methods:
        return

    # ------------------------------------------------------------------
    # Step 2: build the directed call graph.
    # Nodes = method IDs.  An edge source → target means "source invokes target".
    # ------------------------------------------------------------------
    call_graph: nx.DiGraph = nx.DiGraph()
    call_graph.add_nodes_from(all_methods)

    for edge in graph_store.get_edges(kind="INVOKES"):
        # Include only edges where *both* endpoints are eligible methods so
        # that the condensation stays consistent with our node set.
        if edge.source in all_methods and edge.target in all_methods:
            call_graph.add_edge(edge.source, edge.target)

    # ------------------------------------------------------------------
    # Steps 3–5: SCC condensation → reverse-topological sort → FQN tie-break.
    # ``nx.condensation`` builds a DAG whose nodes represent SCCs and whose
    # ``members`` attribute holds the set of original node IDs in each SCC.
    # ``nx.topological_sort`` visits sources first; reversing it gives leaves
    # (callees) first, which is the caller-depth order we want.
    # ------------------------------------------------------------------
    condensed: nx.DiGraph = nx.condensation(call_graph)

    for scc_node in reversed(list(nx.topological_sort(condensed))):  # type: ignore[call-overload, func-returns-value]
        members: frozenset[str] = condensed.nodes[scc_node]["members"]

        # Sort within each SCC by FQN for determinism.
        for method_id in sorted(members, key=lambda mid: all_methods[mid].fqn):
            method = all_methods[method_id]

            # ------------------------------------------------------------------
            # Step 6: apply module filter at emit time only.
            # ------------------------------------------------------------------
            if module_filter is not None and module_filter not in method.artifact:
                continue

            yield method
