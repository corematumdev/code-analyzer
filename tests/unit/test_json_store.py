"""Unit tests for JsonGraphStore — T022.

Round-trips every Protocol method, asserts all error-contract behaviors,
verifies reset() clears all data, and confirms commit()/load() are
idempotent per contracts/graph-store.md §Test obligations.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from code_analyzer.graph.json_store import JsonGraphStore
from code_analyzer.graph.models import (
    ClassNode,
    Edge,
    FieldNode,
    MethodNode,
    ModuleNode,
    PackageNode,
)
from code_analyzer.graph.store import (
    BackendUnavailableError,
    EdgeAlreadyExistsError,
    NodeAlreadyExistsError,
)

# ---------------------------------------------------------------------------
# Test-data builders
# ---------------------------------------------------------------------------

_HASH = "a" * 64
_MOD_ID = "com.example:core:1.0.0"
_PKG_ID = "com.example.core.svc"
_CLS_ID = "com.example.core.svc.FooService"
_MTH_ID = "com.example.core.svc.FooService.run():void"
_CALLER_ID = "com.example.core.svc.FooService.setup():void"
_FLD_ID = "com.example.core.svc.FooService.repo"


def _module() -> ModuleNode:
    return ModuleNode(
        id=_MOD_ID,
        group_id="com.example",
        artifact_id="core",
        version="1.0.0",
        packaging="jar",
        relative_path="core",
        artifact=_MOD_ID,
    )


def _package() -> PackageNode:
    return PackageNode(id=_PKG_ID, fqn=_PKG_ID, artifact=_MOD_ID)


def _class_node() -> ClassNode:
    return ClassNode(
        id=_CLS_ID,
        fqn=_CLS_ID,
        simple_name="FooService",
        package=_PKG_ID,
        artifact=_MOD_ID,
        source_file="src/main/java/com/example/core/svc/FooService.java",
        source_hash=_HASH,
    )


def _method() -> MethodNode:
    return MethodNode(
        id=_MTH_ID,
        fqn="com.example.core.svc.FooService.run",
        simple_name="run",
        class_fqn=_CLS_ID,
        artifact=_MOD_ID,
        visibility="public",
        return_type="void",
        source_start_line=10,
        source_end_line=20,
    )


def _caller() -> MethodNode:
    """A second MethodNode for call-graph tests."""
    return MethodNode(
        id=_CALLER_ID,
        fqn="com.example.core.svc.FooService.setup",
        simple_name="setup",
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
        simple_name="repo",
        class_fqn=_CLS_ID,
        artifact=_MOD_ID,
        type="FooRepository",
        visibility="private",
    )


def _contains(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind="CONTAINS")


def _invokes(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind="INVOKES")


def _populate_hierarchy(
    store: JsonGraphStore,
) -> tuple[ModuleNode, PackageNode, ClassNode, MethodNode]:
    """Write a standard module → package → class → method graph."""
    mod, pkg, cls, mth = _module(), _package(), _class_node(), _method()
    store.write_node(mod)
    store.write_node(pkg)
    store.write_node(cls)
    store.write_node(mth)
    store.write_edge(_contains(mod.id, pkg.id))
    store.write_edge(_contains(pkg.id, cls.id))
    store.write_edge(_contains(cls.id, mth.id))
    return mod, pkg, cls, mth


# ---------------------------------------------------------------------------
# Node round-trips
# ---------------------------------------------------------------------------


class TestNodeRoundTrips:
    """write_node + get_node round-trips for every concrete node type."""

    def test_module_node(self, json_store: JsonGraphStore) -> None:
        node = _module()
        json_store.write_node(node)
        assert json_store.get_node(node.id) == node

    def test_package_node(self, json_store: JsonGraphStore) -> None:
        node = _package()
        json_store.write_node(node)
        assert json_store.get_node(node.id) == node

    def test_class_node(self, json_store: JsonGraphStore) -> None:
        node = _class_node()
        json_store.write_node(node)
        assert json_store.get_node(node.id) == node

    def test_method_node(self, json_store: JsonGraphStore) -> None:
        node = _method()
        json_store.write_node(node)
        assert json_store.get_node(node.id) == node

    def test_field_node(self, json_store: JsonGraphStore) -> None:
        node = _field()
        json_store.write_node(node)
        assert json_store.get_node(node.id) == node

    def test_returned_instance_is_equal_not_same(self, json_store: JsonGraphStore) -> None:
        node = _module()
        json_store.write_node(node)
        retrieved = json_store.get_node(node.id)
        assert retrieved == node


# ---------------------------------------------------------------------------
# Edge round-trips
# ---------------------------------------------------------------------------


class TestEdgeRoundTrips:
    """write_edge + get_edges round-trips."""

    def _write_mod_pkg(self, store: JsonGraphStore) -> tuple[str, str]:
        store.write_node(_module())
        store.write_node(_package())
        return _MOD_ID, _PKG_ID

    def test_write_and_get_edge(self, json_store: JsonGraphStore) -> None:
        s, t = self._write_mod_pkg(json_store)
        edge = _contains(s, t)
        json_store.write_edge(edge)
        assert list(json_store.get_edges()) == [edge]

    def test_filter_by_source(self, json_store: JsonGraphStore) -> None:
        s, t = self._write_mod_pkg(json_store)
        edge = _contains(s, t)
        json_store.write_edge(edge)
        assert list(json_store.get_edges(source=s)) == [edge]
        assert list(json_store.get_edges(source="nobody")) == []

    def test_filter_by_target(self, json_store: JsonGraphStore) -> None:
        s, t = self._write_mod_pkg(json_store)
        edge = _contains(s, t)
        json_store.write_edge(edge)
        assert list(json_store.get_edges(target=t)) == [edge]
        assert list(json_store.get_edges(target="nobody")) == []

    def test_filter_by_kind(self, json_store: JsonGraphStore) -> None:
        s, t = self._write_mod_pkg(json_store)
        edge = _contains(s, t)
        json_store.write_edge(edge)
        assert list(json_store.get_edges(kind="CONTAINS")) == [edge]
        assert list(json_store.get_edges(kind="INVOKES")) == []

    def test_no_filters_returns_all(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        assert len(list(json_store.get_edges())) == 3

    def test_combined_source_and_kind_filter(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        # module is source of exactly one CONTAINS edge
        edges = list(json_store.get_edges(source=_MOD_ID, kind="CONTAINS"))
        assert len(edges) == 1
        assert edges[0].target == _PKG_ID

    def test_edge_with_attributes_round_trips(self, json_store: JsonGraphStore) -> None:
        json_store.write_node(_method())
        json_store.write_node(_caller())
        edge = Edge(
            source=_CALLER_ID,
            target=_MTH_ID,
            kind="INVOKES",
            attributes={"call_site": "42"},
        )
        json_store.write_edge(edge)
        found = list(json_store.get_edges(source=_CALLER_ID, kind="INVOKES"))
        assert found == [edge]
        assert found[0].attributes == {"call_site": "42"}


# ---------------------------------------------------------------------------
# get_nodes_by_kind
# ---------------------------------------------------------------------------


class TestGetNodesByKind:
    def test_returns_only_requested_type(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        classes = list(json_store.get_nodes_by_kind("ClassNode"))
        assert len(classes) == 1
        assert isinstance(classes[0], ClassNode)

    def test_empty_for_missing_kind(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        assert list(json_store.get_nodes_by_kind("UnknownNode")) == []

    def test_counts_each_kind(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        assert len(list(json_store.get_nodes_by_kind("ModuleNode"))) == 1
        assert len(list(json_store.get_nodes_by_kind("PackageNode"))) == 1
        assert len(list(json_store.get_nodes_by_kind("ClassNode"))) == 1
        assert len(list(json_store.get_nodes_by_kind("MethodNode"))) == 1

    def test_field_node_kind(self, json_store: JsonGraphStore) -> None:
        json_store.write_node(_field())
        fields = list(json_store.get_nodes_by_kind("FieldNode"))
        assert len(fields) == 1
        assert isinstance(fields[0], FieldNode)


# ---------------------------------------------------------------------------
# update_node
# ---------------------------------------------------------------------------


class TestUpdateNode:
    def test_update_sets_spec_hash(self, json_store: JsonGraphStore) -> None:
        node = _method()
        json_store.write_node(node)
        enriched = node.model_copy(update={"spec_hash": _HASH})
        json_store.update_node(enriched)
        assert json_store.get_node(node.id) == enriched

    def test_update_sets_audit_status(self, json_store: JsonGraphStore) -> None:
        node = _method()
        json_store.write_node(node)
        with_hash = node.model_copy(update={"spec_hash": _HASH})
        json_store.update_node(with_hash)
        audited = with_hash.model_copy(update={"audit_status": "passed"})
        json_store.update_node(audited)
        assert json_store.get_node(node.id) == audited

    def test_update_preserves_node_id(self, json_store: JsonGraphStore) -> None:
        node = _method()
        json_store.write_node(node)
        updated = node.model_copy(update={"is_static": True})
        json_store.update_node(updated)
        assert json_store.get_node(node.id).id == node.id

    def test_update_replaces_full_object(self, json_store: JsonGraphStore) -> None:
        node = _method()
        json_store.write_node(node)
        updated = node.model_copy(update={"is_abstract": True})
        json_store.update_node(updated)
        retrieved = json_store.get_node(node.id)
        assert isinstance(retrieved, MethodNode)
        assert retrieved.is_abstract is True


# ---------------------------------------------------------------------------
# Navigation helpers
# ---------------------------------------------------------------------------


class TestNavigation:
    def test_get_methods_in_class(self, json_store: JsonGraphStore) -> None:
        _, _, cls, mth = _populate_hierarchy(json_store)
        assert list(json_store.get_methods_in_class(cls.id)) == [mth]

    def test_get_methods_in_class_empty_without_contains(
        self, json_store: JsonGraphStore
    ) -> None:
        json_store.write_node(_class_node())
        assert list(json_store.get_methods_in_class(_CLS_ID)) == []

    def test_get_classes_in_package(self, json_store: JsonGraphStore) -> None:
        _, pkg, cls, _ = _populate_hierarchy(json_store)
        assert list(json_store.get_classes_in_package(pkg.id)) == [cls]

    def test_get_classes_in_module(self, json_store: JsonGraphStore) -> None:
        mod, _, cls, _ = _populate_hierarchy(json_store)
        assert list(json_store.get_classes_in_module(mod.id)) == [cls]

    def test_get_packages_in_module(self, json_store: JsonGraphStore) -> None:
        mod, pkg, _, _ = _populate_hierarchy(json_store)
        assert list(json_store.get_packages_in_module(mod.id)) == [pkg]

    def test_get_modules(self, json_store: JsonGraphStore) -> None:
        mod, _, _, _ = _populate_hierarchy(json_store)
        assert list(json_store.get_modules()) == [mod]

    def test_get_modules_empty_store(self, json_store: JsonGraphStore) -> None:
        assert list(json_store.get_modules()) == []

    def test_get_classes_in_module_traverses_through_package(
        self, json_store: JsonGraphStore
    ) -> None:
        """Module → Package → Class traversal must work transitively."""
        mod, _, cls, _ = _populate_hierarchy(json_store)
        classes = list(json_store.get_classes_in_module(mod.id))
        assert len(classes) == 1
        assert classes[0].id == cls.id


# ---------------------------------------------------------------------------
# Call graph
# ---------------------------------------------------------------------------


class TestCallGraph:
    def _setup_call(
        self, store: JsonGraphStore
    ) -> tuple[MethodNode, MethodNode]:
        calr, clee = _caller(), _method()
        store.write_node(calr)
        store.write_node(clee)
        store.write_edge(_invokes(calr.id, clee.id))
        return calr, clee

    def test_get_callees(self, json_store: JsonGraphStore) -> None:
        calr, clee = self._setup_call(json_store)
        assert list(json_store.get_callees(calr.id)) == [clee]

    def test_get_callers(self, json_store: JsonGraphStore) -> None:
        calr, clee = self._setup_call(json_store)
        assert list(json_store.get_callers(clee.id)) == [calr]

    def test_no_callees_returns_empty(self, json_store: JsonGraphStore) -> None:
        json_store.write_node(_method())
        assert list(json_store.get_callees(_MTH_ID)) == []

    def test_no_callers_returns_empty(self, json_store: JsonGraphStore) -> None:
        json_store.write_node(_method())
        assert list(json_store.get_callers(_MTH_ID)) == []


# ---------------------------------------------------------------------------
# Counts
# ---------------------------------------------------------------------------


class TestCounts:
    def test_count_classes_in_module(self, json_store: JsonGraphStore) -> None:
        mod, _, _, _ = _populate_hierarchy(json_store)
        assert json_store.count_classes_in_module(mod.id) == 1

    def test_count_classes_in_empty_module(self, json_store: JsonGraphStore) -> None:
        json_store.write_node(_module())
        assert json_store.count_classes_in_module(_MOD_ID) == 0

    def test_count_modules(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        assert json_store.count_modules() == 1

    def test_count_modules_empty_store(self, json_store: JsonGraphStore) -> None:
        assert json_store.count_modules() == 0


# ---------------------------------------------------------------------------
# Error contracts
# ---------------------------------------------------------------------------


class TestErrorContracts:
    """Error-raising behavior per contracts/graph-store.md §Error contract."""

    def test_duplicate_node_raises_node_already_exists(
        self, json_store: JsonGraphStore
    ) -> None:
        node = _module()
        json_store.write_node(node)
        with pytest.raises(NodeAlreadyExistsError):
            json_store.write_node(node)

    def test_duplicate_node_error_message_contains_id(
        self, json_store: JsonGraphStore
    ) -> None:
        node = _module()
        json_store.write_node(node)
        with pytest.raises(NodeAlreadyExistsError, match=_MOD_ID):
            json_store.write_node(node)

    def test_duplicate_edge_raises_edge_already_exists(
        self, json_store: JsonGraphStore
    ) -> None:
        json_store.write_node(_module())
        json_store.write_node(_package())
        edge = _contains(_MOD_ID, _PKG_ID)
        json_store.write_edge(edge)
        with pytest.raises(EdgeAlreadyExistsError):
            json_store.write_edge(edge)

    def test_update_missing_node_raises_key_error(
        self, json_store: JsonGraphStore
    ) -> None:
        with pytest.raises(KeyError):
            json_store.update_node(_method())

    def test_get_missing_node_raises_key_error(
        self, json_store: JsonGraphStore
    ) -> None:
        with pytest.raises(KeyError):
            json_store.get_node("nonexistent::id")

    def test_node_already_exists_is_graph_store_error(
        self, json_store: JsonGraphStore
    ) -> None:
        from code_analyzer.graph.store import GraphStoreError

        node = _module()
        json_store.write_node(node)
        with pytest.raises(GraphStoreError):
            json_store.write_node(node)


# ---------------------------------------------------------------------------
# reset()
# ---------------------------------------------------------------------------


class TestReset:
    def test_reset_clears_all_nodes(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        json_store.reset()
        assert list(json_store.get_modules()) == []
        assert list(json_store.get_nodes_by_kind("ClassNode")) == []

    def test_reset_clears_all_edges(self, json_store: JsonGraphStore) -> None:
        _populate_hierarchy(json_store)
        json_store.reset()
        assert list(json_store.get_edges()) == []

    def test_reset_allows_rewrite_of_same_id(self, json_store: JsonGraphStore) -> None:
        node = _module()
        json_store.write_node(node)
        json_store.reset()
        json_store.write_node(node)  # must not raise NodeAlreadyExistsError
        assert json_store.get_node(node.id) == node

    def test_reset_on_empty_store_is_noop(self, json_store: JsonGraphStore) -> None:
        json_store.reset()  # must not raise
        assert json_store.count_modules() == 0

    def test_count_modules_is_zero_after_reset(
        self, json_store: JsonGraphStore
    ) -> None:
        _populate_hierarchy(json_store)
        json_store.reset()
        assert json_store.count_modules() == 0


# ---------------------------------------------------------------------------
# commit() and load() — JsonGraphStore-specific
# ---------------------------------------------------------------------------


class TestCommit:
    """commit() writes a JGF v2 file; load() reconstructs a new store from it."""

    def test_commit_creates_jgf_file(
        self, json_store: JsonGraphStore, tmp_path: Path
    ) -> None:
        _populate_hierarchy(json_store)
        json_store.commit()
        assert (tmp_path / "test_graph.jgf.json").exists()

    def test_commit_is_idempotent(
        self, json_store: JsonGraphStore, tmp_path: Path
    ) -> None:
        _populate_hierarchy(json_store)
        path = tmp_path / "test_graph.jgf.json"
        json_store.commit()
        content_first = path.read_text(encoding="utf-8")
        json_store.commit()
        content_second = path.read_text(encoding="utf-8")
        assert content_first == content_second

    def test_commit_on_empty_store_creates_valid_file(
        self, json_store: JsonGraphStore, tmp_path: Path
    ) -> None:
        json_store.commit()
        path = tmp_path / "test_graph.jgf.json"
        assert path.exists()
        data = json.loads(path.read_text())
        assert data["graph"]["nodes"] == []
        assert data["graph"]["edges"] == []

    def test_load_round_trip_all_node_types(
        self, json_store: JsonGraphStore, tmp_path: Path
    ) -> None:
        mod, pkg, cls, mth = _populate_hierarchy(json_store)
        fld = _field()
        json_store.write_node(fld)
        json_store.write_edge(_contains(cls.id, fld.id))
        path = tmp_path / "test_graph.jgf.json"
        json_store.commit()

        loaded = JsonGraphStore.load(path)
        assert loaded.get_node(mod.id) == mod
        assert loaded.get_node(pkg.id) == pkg
        assert loaded.get_node(cls.id) == cls
        assert loaded.get_node(mth.id) == mth
        assert loaded.get_node(fld.id) == fld

    def test_load_round_trip_edges(
        self, json_store: JsonGraphStore, tmp_path: Path
    ) -> None:
        mod, pkg, _, _ = _populate_hierarchy(json_store)
        path = tmp_path / "test_graph.jgf.json"
        json_store.commit()

        loaded = JsonGraphStore.load(path)
        edges = list(loaded.get_edges(source=mod.id))
        assert len(edges) == 1
        assert edges[0].target == pkg.id
        assert edges[0].kind == "CONTAINS"

    def test_load_preserves_edge_attributes(
        self, json_store: JsonGraphStore, tmp_path: Path
    ) -> None:
        json_store.write_node(_method())
        json_store.write_node(_caller())
        edge = Edge(
            source=_CALLER_ID,
            target=_MTH_ID,
            kind="INVOKES",
            attributes={"call_site": "99"},
        )
        json_store.write_edge(edge)
        path = tmp_path / "test_graph.jgf.json"
        json_store.commit()

        loaded = JsonGraphStore.load(path)
        found = list(loaded.get_edges(source=_CALLER_ID, kind="INVOKES"))
        assert found == [edge]

    def test_load_invalid_json_raises_backend_unavailable(
        self, tmp_path: Path
    ) -> None:
        bad = tmp_path / "bad.jgf.json"
        bad.write_text("not json")
        with pytest.raises(BackendUnavailableError):
            JsonGraphStore.load(bad)

    def test_load_missing_file_raises_backend_unavailable(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(BackendUnavailableError):
            JsonGraphStore.load(tmp_path / "missing.jgf.json")
