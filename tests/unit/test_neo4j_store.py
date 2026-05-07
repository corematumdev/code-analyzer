"""Unit tests for Neo4jGraphStore — T023.

Same test shape as test_json_store.py (T022); all tests are gated with
``@pytest.mark.requires_neo4j`` and use the ``neo4j_store`` fixture from
conftest.py, which skips automatically when Neo4j is not reachable.

The conftest.py fixture tries:
  1. Developer's local Neo4j (NEO4J_PASSWORD env var)
  2. Testcontainers ephemeral Neo4j (Docker must be available)
  3. pytest.skip() if neither works

commit() on Neo4jGraphStore commits the current transaction to the database,
so there is no file-based load() round-trip. Instead we verify that
commit() followed by fresh reads within the same session is consistent,
and that calling commit() twice does not raise.
"""

from __future__ import annotations

import pytest

from code_analyzer.graph.models import (
    ClassNode,
    Edge,
    FieldNode,
    MethodNode,
    ModuleNode,
    PackageNode,
)
from code_analyzer.graph.store import (
    EdgeAlreadyExistsError,
    GraphStoreError,
    NodeAlreadyExistsError,
)

# ---------------------------------------------------------------------------
# Test-data builders (mirrors test_json_store.py helpers)
# ---------------------------------------------------------------------------

_HASH = "a" * 64
_MOD_ID = "com.example:neo4j-core:1.0.0"
_PKG_ID = "com.example.neo4jcore.svc"
_CLS_ID = "com.example.neo4jcore.svc.BarService"
_MTH_ID = "com.example.neo4jcore.svc.BarService.execute():void"
_CALLER_ID = "com.example.neo4jcore.svc.BarService.init():void"
_FLD_ID = "com.example.neo4jcore.svc.BarService.dao"


def _module() -> ModuleNode:
    return ModuleNode(
        id=_MOD_ID,
        group_id="com.example",
        artifact_id="neo4j-core",
        version="1.0.0",
        packaging="jar",
        relative_path="neo4j-core",
        artifact=_MOD_ID,
    )


def _package() -> PackageNode:
    return PackageNode(id=_PKG_ID, fqn=_PKG_ID, artifact=_MOD_ID)


def _class_node() -> ClassNode:
    return ClassNode(
        id=_CLS_ID,
        fqn=_CLS_ID,
        simple_name="BarService",
        package=_PKG_ID,
        artifact=_MOD_ID,
        source_file="src/main/java/com/example/neo4jcore/svc/BarService.java",
        source_hash=_HASH,
    )


def _method() -> MethodNode:
    return MethodNode(
        id=_MTH_ID,
        fqn="com.example.neo4jcore.svc.BarService.execute",
        simple_name="execute",
        class_fqn=_CLS_ID,
        artifact=_MOD_ID,
        visibility="public",
        return_type="void",
        source_start_line=10,
        source_end_line=20,
    )


def _caller() -> MethodNode:
    return MethodNode(
        id=_CALLER_ID,
        fqn="com.example.neo4jcore.svc.BarService.init",
        simple_name="init",
        class_fqn=_CLS_ID,
        artifact=_MOD_ID,
        visibility="public",
        return_type="void",
        source_start_line=5,
        source_end_line=9,
    )


def _field() -> FieldNode:
    return FieldNode(
        id=_FLD_ID,
        fqn=_FLD_ID,
        simple_name="dao",
        class_fqn=_CLS_ID,
        artifact=_MOD_ID,
        type="BarDao",
        visibility="private",
    )


def _contains(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind="CONTAINS")


def _invokes(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind="INVOKES")


def _populate_hierarchy(store: object) -> tuple[ModuleNode, PackageNode, ClassNode, MethodNode]:
    """Write module → package → class → method hierarchy to *store*."""
    mod, pkg, cls, mth = _module(), _package(), _class_node(), _method()
    store.write_node(mod)  # type: ignore[union-attr]
    store.write_node(pkg)  # type: ignore[union-attr]
    store.write_node(cls)  # type: ignore[union-attr]
    store.write_node(mth)  # type: ignore[union-attr]
    store.write_edge(_contains(mod.id, pkg.id))  # type: ignore[union-attr]
    store.write_edge(_contains(pkg.id, cls.id))  # type: ignore[union-attr]
    store.write_edge(_contains(cls.id, mth.id))  # type: ignore[union-attr]
    return mod, pkg, cls, mth


# ---------------------------------------------------------------------------
# Node round-trips
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestNodeRoundTrips:
    def test_module_node(self, neo4j_store: object) -> None:
        node = _module()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        assert neo4j_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_package_node(self, neo4j_store: object) -> None:
        node = _package()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        assert neo4j_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_class_node(self, neo4j_store: object) -> None:
        node = _class_node()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        assert neo4j_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_method_node(self, neo4j_store: object) -> None:
        node = _method()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        assert neo4j_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_field_node(self, neo4j_store: object) -> None:
        node = _field()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        assert neo4j_store.get_node(node.id) == node  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Edge round-trips
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestEdgeRoundTrips:
    def test_write_and_get_edge(self, neo4j_store: object) -> None:
        neo4j_store.write_node(_module())  # type: ignore[union-attr]
        neo4j_store.write_node(_package())  # type: ignore[union-attr]
        edge = _contains(_MOD_ID, _PKG_ID)
        neo4j_store.write_edge(edge)  # type: ignore[union-attr]
        edges = list(neo4j_store.get_edges())  # type: ignore[union-attr]
        assert edges == [edge]

    def test_filter_by_source(self, neo4j_store: object) -> None:
        neo4j_store.write_node(_module())  # type: ignore[union-attr]
        neo4j_store.write_node(_package())  # type: ignore[union-attr]
        edge = _contains(_MOD_ID, _PKG_ID)
        neo4j_store.write_edge(edge)  # type: ignore[union-attr]
        assert list(neo4j_store.get_edges(source=_MOD_ID)) == [edge]  # type: ignore[union-attr]
        assert list(neo4j_store.get_edges(source="nobody")) == []  # type: ignore[union-attr]

    def test_filter_by_kind(self, neo4j_store: object) -> None:
        neo4j_store.write_node(_module())  # type: ignore[union-attr]
        neo4j_store.write_node(_package())  # type: ignore[union-attr]
        neo4j_store.write_edge(_contains(_MOD_ID, _PKG_ID))  # type: ignore[union-attr]
        assert len(list(neo4j_store.get_edges(kind="CONTAINS"))) == 1  # type: ignore[union-attr]
        assert list(neo4j_store.get_edges(kind="INVOKES")) == []  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# get_nodes_by_kind
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestGetNodesByKind:
    def test_returns_correct_type(self, neo4j_store: object) -> None:
        _populate_hierarchy(neo4j_store)
        classes = list(neo4j_store.get_nodes_by_kind("ClassNode"))  # type: ignore[union-attr]
        assert len(classes) == 1
        assert isinstance(classes[0], ClassNode)

    def test_empty_for_unknown_kind(self, neo4j_store: object) -> None:
        _populate_hierarchy(neo4j_store)
        assert list(neo4j_store.get_nodes_by_kind("Ghost")) == []  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# update_node
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestUpdateNode:
    def test_update_sets_spec_hash(self, neo4j_store: object) -> None:
        node = _method()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        enriched = node.model_copy(update={"spec_hash": _HASH})
        neo4j_store.update_node(enriched)  # type: ignore[union-attr]
        assert neo4j_store.get_node(node.id) == enriched  # type: ignore[union-attr]

    def test_update_audit_status(self, neo4j_store: object) -> None:
        node = _method()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        enriched = node.model_copy(update={"spec_hash": _HASH, "audit_status": "passed"})
        neo4j_store.update_node(enriched)  # type: ignore[union-attr]
        assert neo4j_store.get_node(node.id) == enriched  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Navigation helpers
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestNavigation:
    def test_get_methods_in_class(self, neo4j_store: object) -> None:
        _, _, cls, mth = _populate_hierarchy(neo4j_store)
        methods = list(neo4j_store.get_methods_in_class(cls.id))  # type: ignore[union-attr]
        assert methods == [mth]

    def test_get_classes_in_package(self, neo4j_store: object) -> None:
        _, pkg, cls, _ = _populate_hierarchy(neo4j_store)
        classes = list(neo4j_store.get_classes_in_package(pkg.id))  # type: ignore[union-attr]
        assert classes == [cls]

    def test_get_classes_in_module(self, neo4j_store: object) -> None:
        mod, _, cls, _ = _populate_hierarchy(neo4j_store)
        classes = list(neo4j_store.get_classes_in_module(mod.id))  # type: ignore[union-attr]
        assert classes == [cls]

    def test_get_packages_in_module(self, neo4j_store: object) -> None:
        mod, pkg, _, _ = _populate_hierarchy(neo4j_store)
        pkgs = list(neo4j_store.get_packages_in_module(mod.id))  # type: ignore[union-attr]
        assert pkgs == [pkg]

    def test_get_modules(self, neo4j_store: object) -> None:
        mod, _, _, _ = _populate_hierarchy(neo4j_store)
        modules = list(neo4j_store.get_modules())  # type: ignore[union-attr]
        assert modules == [mod]


# ---------------------------------------------------------------------------
# Call graph
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestCallGraph:
    def test_get_callees(self, neo4j_store: object) -> None:
        calr, clee = _caller(), _method()
        neo4j_store.write_node(calr)  # type: ignore[union-attr]
        neo4j_store.write_node(clee)  # type: ignore[union-attr]
        neo4j_store.write_edge(_invokes(calr.id, clee.id))  # type: ignore[union-attr]
        assert list(neo4j_store.get_callees(calr.id)) == [clee]  # type: ignore[union-attr]

    def test_get_callers(self, neo4j_store: object) -> None:
        calr, clee = _caller(), _method()
        neo4j_store.write_node(calr)  # type: ignore[union-attr]
        neo4j_store.write_node(clee)  # type: ignore[union-attr]
        neo4j_store.write_edge(_invokes(calr.id, clee.id))  # type: ignore[union-attr]
        assert list(neo4j_store.get_callers(clee.id)) == [calr]  # type: ignore[union-attr]

    def test_no_callees_returns_empty(self, neo4j_store: object) -> None:
        neo4j_store.write_node(_method())  # type: ignore[union-attr]
        assert list(neo4j_store.get_callees(_MTH_ID)) == []  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Counts
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestCounts:
    def test_count_classes_in_module(self, neo4j_store: object) -> None:
        mod, _, _, _ = _populate_hierarchy(neo4j_store)
        assert neo4j_store.count_classes_in_module(mod.id) == 1  # type: ignore[union-attr]

    def test_count_modules(self, neo4j_store: object) -> None:
        _populate_hierarchy(neo4j_store)
        assert neo4j_store.count_modules() == 1  # type: ignore[union-attr]

    def test_count_modules_empty(self, neo4j_store: object) -> None:
        assert neo4j_store.count_modules() == 0  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Error contracts
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestErrorContracts:
    def test_duplicate_node_raises(self, neo4j_store: object) -> None:
        node = _module()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        with pytest.raises(NodeAlreadyExistsError):
            neo4j_store.write_node(node)  # type: ignore[union-attr]

    def test_duplicate_node_is_graph_store_error(self, neo4j_store: object) -> None:
        node = _module()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        with pytest.raises(GraphStoreError):
            neo4j_store.write_node(node)  # type: ignore[union-attr]

    def test_duplicate_edge_raises(self, neo4j_store: object) -> None:
        neo4j_store.write_node(_module())  # type: ignore[union-attr]
        neo4j_store.write_node(_package())  # type: ignore[union-attr]
        edge = _contains(_MOD_ID, _PKG_ID)
        neo4j_store.write_edge(edge)  # type: ignore[union-attr]
        with pytest.raises(EdgeAlreadyExistsError):
            neo4j_store.write_edge(edge)  # type: ignore[union-attr]

    def test_update_missing_node_raises_key_error(self, neo4j_store: object) -> None:
        with pytest.raises(KeyError):
            neo4j_store.update_node(_method())  # type: ignore[union-attr]

    def test_get_missing_node_raises_key_error(self, neo4j_store: object) -> None:
        with pytest.raises(KeyError):
            neo4j_store.get_node("nonexistent::id")  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# reset()
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestReset:
    def test_reset_clears_nodes(self, neo4j_store: object) -> None:
        _populate_hierarchy(neo4j_store)
        neo4j_store.reset()  # type: ignore[union-attr]
        assert list(neo4j_store.get_modules()) == []  # type: ignore[union-attr]

    def test_reset_clears_edges(self, neo4j_store: object) -> None:
        _populate_hierarchy(neo4j_store)
        neo4j_store.reset()  # type: ignore[union-attr]
        assert list(neo4j_store.get_edges()) == []  # type: ignore[union-attr]

    def test_reset_allows_rewrite(self, neo4j_store: object) -> None:
        node = _module()
        neo4j_store.write_node(node)  # type: ignore[union-attr]
        neo4j_store.reset()  # type: ignore[union-attr]
        neo4j_store.write_node(node)  # must not raise
        assert neo4j_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_reset_on_empty_store_is_noop(self, neo4j_store: object) -> None:
        neo4j_store.reset()  # must not raise  # type: ignore[union-attr]
        assert neo4j_store.count_modules() == 0  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# commit() — Neo4j-specific: commits transaction; calling twice must not raise
# ---------------------------------------------------------------------------


@pytest.mark.requires_neo4j
class TestCommit:
    def test_commit_does_not_raise(self, neo4j_store: object) -> None:
        _populate_hierarchy(neo4j_store)
        neo4j_store.commit()  # type: ignore[union-attr]

    def test_commit_is_idempotent(self, neo4j_store: object) -> None:
        """Calling commit() twice must not raise and data must persist."""
        _populate_hierarchy(neo4j_store)
        neo4j_store.commit()  # type: ignore[union-attr]
        # After commit, reads within the same session are valid
        assert neo4j_store.count_modules() == 1  # type: ignore[union-attr]
        neo4j_store.commit()  # second call must not raise  # type: ignore[union-attr]

    def test_data_visible_after_commit(self, neo4j_store: object) -> None:
        mod, _, cls, _ = _populate_hierarchy(neo4j_store)
        neo4j_store.commit()  # type: ignore[union-attr]
        assert neo4j_store.get_node(mod.id) == mod  # type: ignore[union-attr]
        assert neo4j_store.count_classes_in_module(mod.id) == 1  # type: ignore[union-attr]
