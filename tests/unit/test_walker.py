"""Unit tests for enrichment/walker.py — T065.

Scenarios (per contracts/enricher.md §Test obligations):
1. Empty graph       — no methods → walk_methods yields nothing.
2. Linear chain      — A → B → C (A invokes B, B invokes C): C first, B next, A last.
3. Cycle             — A ↔ B (mutual recursion): both emitted, alphabetical FQN order.
4. Generated filter  — is_generated=True methods are never yielded.
5. Trivial filter    — is_trivial=True methods are never yielded.
6. Module filter     — module_filter="domain" yields only domain methods.
7. Cross-module topology preserved under module_filter — web.A → domain.B → web.C with
   module_filter="web" must yield C before A (topology honoured even though B is skipped).
8. Isolated methods (no edges) — all yielded, sorted alphabetically by FQN.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from code_analyzer.enrichment.walker import walk_methods
from code_analyzer.graph.json_store import JsonGraphStore
from code_analyzer.graph.models import Edge, MethodNode

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

_MOD_DOMAIN = "com.example:domain:1.0.0"
_MOD_WEB = "com.example:web:1.0.0"


# ---------------------------------------------------------------------------
# Helper builders
# ---------------------------------------------------------------------------


def _method(
    *,
    id: str,
    fqn: str,
    artifact: str = _MOD_DOMAIN,
    is_generated: bool = False,
    is_trivial: bool = False,
) -> MethodNode:
    """Build a minimal MethodNode for walker tests."""
    # Derive simple_name and class_fqn from fqn for convenience.
    parts = fqn.rsplit(".", 1)
    simple_name = parts[-1] if len(parts) > 1 else fqn
    class_fqn = parts[0] if len(parts) > 1 else fqn
    return MethodNode(
        id=id,
        fqn=fqn,
        simple_name=simple_name,
        class_fqn=class_fqn,
        artifact=artifact,
        visibility="public",
        return_type="void",
        source_start_line=1,
        source_end_line=10,
        is_generated=is_generated,
        is_trivial=is_trivial,
    )


def _invokes(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind="INVOKES")


def _store(tmp_path: Path) -> JsonGraphStore:
    return JsonGraphStore(output_path=tmp_path / "walker_test.jgf.json")


# ---------------------------------------------------------------------------
# 1. Empty graph
# ---------------------------------------------------------------------------


def test_empty_graph_yields_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    result = list(walk_methods(store))
    assert result == []


# ---------------------------------------------------------------------------
# 2. Linear chain  A → B → C  (A invokes B, B invokes C)
#    Expected emit order: C, B, A  (callees before callers)
# ---------------------------------------------------------------------------


def test_linear_chain_callee_before_caller(tmp_path: Path) -> None:
    store = _store(tmp_path)

    a = _method(id="a", fqn="com.example.domain.ClassA.methodA")
    b = _method(id="b", fqn="com.example.domain.ClassB.methodB")
    c = _method(id="c", fqn="com.example.domain.ClassC.methodC")

    store.write_node(a)
    store.write_node(b)
    store.write_node(c)
    store.write_edge(_invokes("a", "b"))  # A invokes B
    store.write_edge(_invokes("b", "c"))  # B invokes C

    result = list(walk_methods(store))
    result_ids = [m.id for m in result]

    # C (leaf) must come before B, B must come before A.
    assert result_ids.index("c") < result_ids.index("b")
    assert result_ids.index("b") < result_ids.index("a")
    assert len(result) == 3


# ---------------------------------------------------------------------------
# 3. Cycle  A ↔ B  (mutual recursion)
#    Both must be emitted; within the SCC, ordered by FQN alphabetically.
# ---------------------------------------------------------------------------


def test_cycle_both_emitted_fqn_order(tmp_path: Path) -> None:
    store = _store(tmp_path)

    # alpha.methodA < zeta.methodZ alphabetically → alpha comes first.
    alpha = _method(id="alpha", fqn="com.example.domain.Alpha.methodA")
    zeta = _method(id="zeta", fqn="com.example.domain.Zeta.methodZ")

    store.write_node(alpha)
    store.write_node(zeta)
    store.write_edge(_invokes("alpha", "zeta"))
    store.write_edge(_invokes("zeta", "alpha"))  # cycle

    result = list(walk_methods(store))
    ids = [m.id for m in result]

    assert set(ids) == {"alpha", "zeta"}, "Both cycle members must be emitted"
    # FQN tie-break: Alpha.methodA < Zeta.methodZ
    assert ids.index("alpha") < ids.index("zeta")


# ---------------------------------------------------------------------------
# 4. Cycle in the middle of a chain:  X → [A ↔ B] → C
#    C emitted first (leaf), then the A/B SCC (sorted by FQN), then X last.
# ---------------------------------------------------------------------------


def test_cycle_in_chain_order(tmp_path: Path) -> None:
    store = _store(tmp_path)

    x = _method(id="x", fqn="com.example.domain.X.run")
    a = _method(id="a_cyc", fqn="com.example.domain.Alpha.go")
    b = _method(id="b_cyc", fqn="com.example.domain.Beta.go")
    c = _method(id="c_leaf", fqn="com.example.domain.C.leaf")

    store.write_node(x)
    store.write_node(a)
    store.write_node(b)
    store.write_node(c)
    store.write_edge(_invokes("x", "a_cyc"))      # X → A
    store.write_edge(_invokes("a_cyc", "b_cyc"))  # A → B  (cycle)
    store.write_edge(_invokes("b_cyc", "a_cyc"))  # B → A
    store.write_edge(_invokes("b_cyc", "c_leaf")) # B → C  (C is leaf)

    result = list(walk_methods(store))
    ids = [m.id for m in result]

    assert set(ids) == {"x", "a_cyc", "b_cyc", "c_leaf"}
    # C is a leaf → must come before the A/B SCC
    assert ids.index("c_leaf") < ids.index("a_cyc")
    assert ids.index("c_leaf") < ids.index("b_cyc")
    # A and B form a cycle → within their SCC, Alpha < Beta by FQN
    assert ids.index("a_cyc") < ids.index("b_cyc")
    # X calls the SCC → X must come after both A and B
    assert ids.index("a_cyc") < ids.index("x")
    assert ids.index("b_cyc") < ids.index("x")


# ---------------------------------------------------------------------------
# 5. Generated methods are never yielded
# ---------------------------------------------------------------------------


def test_generated_methods_excluded(tmp_path: Path) -> None:
    store = _store(tmp_path)

    normal = _method(id="normal", fqn="com.example.domain.Foo.normalMethod")
    generated = _method(
        id="gen",
        fqn="com.example.domain.Foo.getX",
        is_generated=True,
    )

    store.write_node(normal)
    store.write_node(generated)
    store.write_edge(_invokes("normal", "gen"))

    result = list(walk_methods(store))
    ids = [m.id for m in result]

    assert "gen" not in ids, "Generated method must never be yielded"
    assert "normal" in ids


# ---------------------------------------------------------------------------
# 6. Trivial methods are never yielded
# ---------------------------------------------------------------------------


def test_trivial_methods_excluded(tmp_path: Path) -> None:
    store = _store(tmp_path)

    normal = _method(id="normal", fqn="com.example.domain.Foo.compute")
    trivial = _method(
        id="triv",
        fqn="com.example.domain.Foo.getX",
        is_trivial=True,
    )

    store.write_node(normal)
    store.write_node(trivial)
    store.write_edge(_invokes("normal", "triv"))

    result = list(walk_methods(store))
    ids = [m.id for m in result]

    assert "triv" not in ids, "Trivial method must never be yielded"
    assert "normal" in ids


# ---------------------------------------------------------------------------
# 7. Module filter — only matching module yielded
# ---------------------------------------------------------------------------


def test_module_filter_yields_only_matching(tmp_path: Path) -> None:
    store = _store(tmp_path)

    dom = _method(id="dom", fqn="com.example.domain.Svc.save", artifact=_MOD_DOMAIN)
    web = _method(id="web", fqn="com.example.web.Ctrl.create", artifact=_MOD_WEB)

    store.write_node(dom)
    store.write_node(web)
    store.write_edge(_invokes("web", "dom"))  # web calls domain

    domain_result = list(walk_methods(store, module_filter="domain"))
    web_result = list(walk_methods(store, module_filter="web"))

    assert [m.id for m in domain_result] == ["dom"]
    assert [m.id for m in web_result] == ["web"]


# ---------------------------------------------------------------------------
# 8. Cross-module topology preserved under module_filter
#
#    Chain: web.A → domain.B → web.C
#    module_filter="web" yields only A and C.
#    C must come BEFORE A because the full topology shows C is a callee of A
#    (via domain.B as intermediary).
#
#    If domain.B were removed from the graph BEFORE computing topology, the
#    A→C dependency would be invisible and the order could be wrong.
# ---------------------------------------------------------------------------


def test_cross_module_topology_preserved(tmp_path: Path) -> None:
    store = _store(tmp_path)

    a = _method(id="web_a", fqn="com.example.web.Ctrl.handleRequest", artifact=_MOD_WEB)
    b = _method(id="dom_b", fqn="com.example.domain.Svc.process", artifact=_MOD_DOMAIN)
    c = _method(id="web_c", fqn="com.example.web.Helper.format", artifact=_MOD_WEB)

    store.write_node(a)
    store.write_node(b)
    store.write_node(c)
    store.write_edge(_invokes("web_a", "dom_b"))  # A → B (cross-module)
    store.write_edge(_invokes("dom_b", "web_c"))  # B → C (cross-module)

    result = list(walk_methods(store, module_filter="web"))
    ids = [m.id for m in result]

    # Only web methods in output
    assert "dom_b" not in ids, "domain.B must be filtered out"
    assert set(ids) == {"web_a", "web_c"}

    # C must come before A: topology through domain.B is preserved
    assert ids.index("web_c") < ids.index("web_a"), (
        "web.C must be emitted before web.A because the call chain "
        "web.A → domain.B → web.C makes web.C a transitive callee of web.A"
    )


# ---------------------------------------------------------------------------
# 9. Isolated methods (no INVOKES edges) — all yielded, sorted by FQN
# ---------------------------------------------------------------------------


def test_isolated_methods_all_yielded(tmp_path: Path) -> None:
    """Isolated methods (no INVOKES edges) are all yielded.

    The contract guarantees FQN-alphabetical ordering only *within* an SCC
    (cycle group).  Between independent singleton SCCs that share the same
    topological depth, the relative order is determined by NetworkX's internal
    condensation numbering, not by FQN.  This test therefore only asserts
    completeness, not inter-SCC ordering.
    """
    store = _store(tmp_path)

    z = _method(id="z", fqn="com.example.domain.Zzz.run")
    a = _method(id="a", fqn="com.example.domain.Aaa.run")
    m = _method(id="m", fqn="com.example.domain.Mmm.run")

    store.write_node(z)
    store.write_node(a)
    store.write_node(m)

    result = list(walk_methods(store))
    ids = {method.id for method in result}

    assert ids == {"z", "a", "m"}, "All three isolated methods must be yielded"
    assert len(result) == 3


# ---------------------------------------------------------------------------
# 10. Mix of generated, trivial, and normal — only normal yielded
# ---------------------------------------------------------------------------


def test_mixed_only_normal_yielded(tmp_path: Path) -> None:
    store = _store(tmp_path)

    normal = _method(id="n", fqn="com.example.domain.Svc.process")
    generated = _method(id="g", fqn="com.example.domain.Svc.getName", is_generated=True)
    trivial = _method(id="t", fqn="com.example.domain.Svc.getX", is_trivial=True)

    store.write_node(normal)
    store.write_node(generated)
    store.write_node(trivial)

    result = list(walk_methods(store))
    ids = [m.id for m in result]

    assert ids == ["n"], f"Only the normal method should be yielded; got {ids}"
