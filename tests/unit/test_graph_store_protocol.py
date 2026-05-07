"""Protocol-conformance tests — T024.

Parametrized over ``[json, neo4j]`` backends via the ``any_graph_store``
fixture defined in tests/conftest.py.  The same test bodies run against both
backends; any divergence in observable behavior is a Protocol violation that
must be fixed at the Protocol level (contracts/graph-store.md §Test obligations).

The neo4j variant of each test is automatically skipped when no Neo4j
instance is reachable (NEO4J_PASSWORD unset and Docker unavailable).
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
# Test-data builders
# ---------------------------------------------------------------------------

_HASH = "b" * 64
_MOD_ID = "com.proto:app:2.0.0"
_PKG_ID = "com.proto.app.core"
_CLS_ID = "com.proto.app.core.ProtoService"
_MTH_ID = "com.proto.app.core.ProtoService.process():void"
_CALLER_ID = "com.proto.app.core.ProtoService.begin():void"


def _module() -> ModuleNode:
    return ModuleNode(
        id=_MOD_ID,
        group_id="com.proto",
        artifact_id="app",
        version="2.0.0",
        packaging="jar",
        relative_path="app",
        artifact=_MOD_ID,
    )


def _package() -> PackageNode:
    return PackageNode(id=_PKG_ID, fqn=_PKG_ID, artifact=_MOD_ID)


def _class_node() -> ClassNode:
    return ClassNode(
        id=_CLS_ID,
        fqn=_CLS_ID,
        simple_name="ProtoService",
        package=_PKG_ID,
        artifact=_MOD_ID,
        source_file="src/main/java/com/proto/app/core/ProtoService.java",
        source_hash=_HASH,
    )


def _method() -> MethodNode:
    return MethodNode(
        id=_MTH_ID,
        fqn="com.proto.app.core.ProtoService.process",
        simple_name="process",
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
        fqn="com.proto.app.core.ProtoService.begin",
        simple_name="begin",
        class_fqn=_CLS_ID,
        artifact=_MOD_ID,
        visibility="public",
        return_type="void",
        source_start_line=5,
        source_end_line=9,
    )


def _field() -> FieldNode:
    return FieldNode(
        id=f"{_CLS_ID}.svc",
        fqn=f"{_CLS_ID}.svc",
        simple_name="svc",
        class_fqn=_CLS_ID,
        artifact=_MOD_ID,
        type="ProtoRepository",
        visibility="private",
    )


def _contains(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind="CONTAINS")


def _invokes(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind="INVOKES")


def _populate_hierarchy(store: object) -> tuple[ModuleNode, PackageNode, ClassNode, MethodNode]:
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
# Conformance: node write / read
# ---------------------------------------------------------------------------


class TestNodeWriteReadConformance:
    """Both backends must return an equal Pydantic model on get_node after write_node."""

    def test_module_round_trip(self, any_graph_store: object) -> None:
        node = _module()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        assert any_graph_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_package_round_trip(self, any_graph_store: object) -> None:
        node = _package()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        assert any_graph_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_class_round_trip(self, any_graph_store: object) -> None:
        node = _class_node()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        assert any_graph_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_method_round_trip(self, any_graph_store: object) -> None:
        node = _method()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        assert any_graph_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_field_round_trip(self, any_graph_store: object) -> None:
        node = _field()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        assert any_graph_store.get_node(node.id) == node  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: edge write / read
# ---------------------------------------------------------------------------


class TestEdgeWriteReadConformance:
    def test_edge_round_trip(self, any_graph_store: object) -> None:
        any_graph_store.write_node(_module())  # type: ignore[union-attr]
        any_graph_store.write_node(_package())  # type: ignore[union-attr]
        edge = _contains(_MOD_ID, _PKG_ID)
        any_graph_store.write_edge(edge)  # type: ignore[union-attr]
        edges = list(any_graph_store.get_edges())  # type: ignore[union-attr]
        assert edges == [edge]

    def test_edge_filter_by_source(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        edges = list(any_graph_store.get_edges(source=_MOD_ID))  # type: ignore[union-attr]
        assert len(edges) == 1
        assert edges[0].source == _MOD_ID

    def test_edge_filter_by_kind_returns_empty_when_none(
        self, any_graph_store: object
    ) -> None:
        _populate_hierarchy(any_graph_store)
        assert list(any_graph_store.get_edges(kind="INVOKES")) == []  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: get_nodes_by_kind
# ---------------------------------------------------------------------------


class TestGetNodesByKindConformance:
    def test_correct_type_returned(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        classes = list(any_graph_store.get_nodes_by_kind("ClassNode"))  # type: ignore[union-attr]
        assert len(classes) == 1
        assert isinstance(classes[0], ClassNode)

    def test_empty_for_unknown_kind(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        assert list(any_graph_store.get_nodes_by_kind("Ghost")) == []  # type: ignore[union-attr]

    def test_field_node_kind(self, any_graph_store: object) -> None:
        any_graph_store.write_node(_field())  # type: ignore[union-attr]
        fields = list(any_graph_store.get_nodes_by_kind("FieldNode"))  # type: ignore[union-attr]
        assert len(fields) == 1
        assert isinstance(fields[0], FieldNode)


# ---------------------------------------------------------------------------
# Conformance: update_node
# ---------------------------------------------------------------------------


class TestUpdateNodeConformance:
    def test_update_spec_hash(self, any_graph_store: object) -> None:
        node = _method()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        updated = node.model_copy(update={"spec_hash": _HASH})
        any_graph_store.update_node(updated)  # type: ignore[union-attr]
        assert any_graph_store.get_node(node.id) == updated  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: navigation helpers
# ---------------------------------------------------------------------------


class TestNavigationConformance:
    def test_get_methods_in_class(self, any_graph_store: object) -> None:
        _, _, cls, mth = _populate_hierarchy(any_graph_store)
        assert list(any_graph_store.get_methods_in_class(cls.id)) == [mth]  # type: ignore[union-attr]

    def test_get_classes_in_package(self, any_graph_store: object) -> None:
        _, pkg, cls, _ = _populate_hierarchy(any_graph_store)
        assert list(any_graph_store.get_classes_in_package(pkg.id)) == [cls]  # type: ignore[union-attr]

    def test_get_classes_in_module(self, any_graph_store: object) -> None:
        mod, _, cls, _ = _populate_hierarchy(any_graph_store)
        assert list(any_graph_store.get_classes_in_module(mod.id)) == [cls]  # type: ignore[union-attr]

    def test_get_packages_in_module(self, any_graph_store: object) -> None:
        mod, pkg, _, _ = _populate_hierarchy(any_graph_store)
        assert list(any_graph_store.get_packages_in_module(mod.id)) == [pkg]  # type: ignore[union-attr]

    def test_get_modules(self, any_graph_store: object) -> None:
        mod, _, _, _ = _populate_hierarchy(any_graph_store)
        assert list(any_graph_store.get_modules()) == [mod]  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: call graph
# ---------------------------------------------------------------------------


class TestCallGraphConformance:
    def test_get_callees(self, any_graph_store: object) -> None:
        calr, clee = _caller(), _method()
        any_graph_store.write_node(calr)  # type: ignore[union-attr]
        any_graph_store.write_node(clee)  # type: ignore[union-attr]
        any_graph_store.write_edge(_invokes(calr.id, clee.id))  # type: ignore[union-attr]
        assert list(any_graph_store.get_callees(calr.id)) == [clee]  # type: ignore[union-attr]

    def test_get_callers(self, any_graph_store: object) -> None:
        calr, clee = _caller(), _method()
        any_graph_store.write_node(calr)  # type: ignore[union-attr]
        any_graph_store.write_node(clee)  # type: ignore[union-attr]
        any_graph_store.write_edge(_invokes(calr.id, clee.id))  # type: ignore[union-attr]
        assert list(any_graph_store.get_callers(clee.id)) == [calr]  # type: ignore[union-attr]

    def test_no_callees_returns_empty(self, any_graph_store: object) -> None:
        any_graph_store.write_node(_method())  # type: ignore[union-attr]
        assert list(any_graph_store.get_callees(_MTH_ID)) == []  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: counts
# ---------------------------------------------------------------------------


class TestCountsConformance:
    def test_count_classes_in_module(self, any_graph_store: object) -> None:
        mod, _, _, _ = _populate_hierarchy(any_graph_store)
        assert any_graph_store.count_classes_in_module(mod.id) == 1  # type: ignore[union-attr]

    def test_count_modules(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        assert any_graph_store.count_modules() == 1  # type: ignore[union-attr]

    def test_count_modules_empty(self, any_graph_store: object) -> None:
        assert any_graph_store.count_modules() == 0  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: error contracts — BOTH backends must raise the same errors
# ---------------------------------------------------------------------------


class TestErrorContractsConformance:
    """Both backends must raise identical error types per the contract."""

    def test_duplicate_node_raises_node_already_exists(
        self, any_graph_store: object
    ) -> None:
        node = _module()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        with pytest.raises(NodeAlreadyExistsError):
            any_graph_store.write_node(node)  # type: ignore[union-attr]

    def test_duplicate_node_is_subclass_of_graph_store_error(
        self, any_graph_store: object
    ) -> None:
        node = _module()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        with pytest.raises(GraphStoreError):
            any_graph_store.write_node(node)  # type: ignore[union-attr]

    def test_duplicate_edge_raises_edge_already_exists(
        self, any_graph_store: object
    ) -> None:
        any_graph_store.write_node(_module())  # type: ignore[union-attr]
        any_graph_store.write_node(_package())  # type: ignore[union-attr]
        edge = _contains(_MOD_ID, _PKG_ID)
        any_graph_store.write_edge(edge)  # type: ignore[union-attr]
        with pytest.raises(EdgeAlreadyExistsError):
            any_graph_store.write_edge(edge)  # type: ignore[union-attr]

    def test_update_missing_raises_key_error(self, any_graph_store: object) -> None:
        with pytest.raises(KeyError):
            any_graph_store.update_node(_method())  # type: ignore[union-attr]

    def test_get_missing_raises_key_error(self, any_graph_store: object) -> None:
        with pytest.raises(KeyError):
            any_graph_store.get_node("nonexistent::key")  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: reset()
# ---------------------------------------------------------------------------


class TestResetConformance:
    def test_reset_clears_nodes(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        any_graph_store.reset()  # type: ignore[union-attr]
        assert list(any_graph_store.get_modules()) == []  # type: ignore[union-attr]

    def test_reset_clears_edges(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        any_graph_store.reset()  # type: ignore[union-attr]
        assert list(any_graph_store.get_edges()) == []  # type: ignore[union-attr]

    def test_reset_allows_rewrite(self, any_graph_store: object) -> None:
        node = _module()
        any_graph_store.write_node(node)  # type: ignore[union-attr]
        any_graph_store.reset()  # type: ignore[union-attr]
        any_graph_store.write_node(node)  # must not raise
        assert any_graph_store.get_node(node.id) == node  # type: ignore[union-attr]

    def test_reset_on_empty_store_is_noop(self, any_graph_store: object) -> None:
        any_graph_store.reset()  # must not raise  # type: ignore[union-attr]
        assert any_graph_store.count_modules() == 0  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Conformance: commit() is idempotent on both backends
# ---------------------------------------------------------------------------


class TestCommitConformance:
    def test_commit_does_not_raise(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        any_graph_store.commit()  # type: ignore[union-attr]

    def test_commit_twice_does_not_raise(self, any_graph_store: object) -> None:
        _populate_hierarchy(any_graph_store)
        any_graph_store.commit()  # type: ignore[union-attr]
        any_graph_store.commit()  # type: ignore[union-attr]

    def test_data_readable_after_commit(self, any_graph_store: object) -> None:
        mod, _, _, _ = _populate_hierarchy(any_graph_store)
        any_graph_store.commit()  # type: ignore[union-attr]
        assert any_graph_store.get_node(mod.id) == mod  # type: ignore[union-attr]
        assert any_graph_store.count_modules() == 1  # type: ignore[union-attr]
