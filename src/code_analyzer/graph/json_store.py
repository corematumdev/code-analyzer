"""JsonGraphStore — in-memory graph store with JGF v2 file persistence.

This is the primary graph backend for offline / file-based use and is the
backend used in all unit and integration tests that do not require Neo4j.

Architecture
------------
Two data structures are maintained in parallel:

  ``_nodes: dict[str, AnyNode]``
      O(1) lookup by id.  The authoritative store for all Pydantic node objects.

  ``_graph: networkx.MultiDiGraph``
      Structural index.  Nodes carry ``kind`` attribute.  Edges carry the
      ``key=kind`` so that ``has_edge(u, v, key=kind)`` is O(1).  Used for
      serialisation and structural queries.

  ``_edge_objects: dict[tuple[str, str, str], Edge]``
      Indexed by ``(source, target, kind)`` for O(1) duplicate detection and
      edge round-tripping.

JGF v2 format (research.md §3)
-------------------------------
Serialised to ``output/graph.jgf.json`` (configurable) on ``commit()``.
Content-store paths inside node metadata are stored as relative paths under
``output/`` for portability.  ``JsonGraphStore.load(path)`` reconstructs a
store from a JGF v2 file.

Protocol compliance
-------------------
Implements every method of ``GraphStore`` (contracts/graph-store.md).
Pipeline code must not import this class directly — use ``GraphStore`` only.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import networkx as nx

from code_analyzer.graph.models import (
    AnyNode,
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

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

_JGF_VERSION = "1.0"
_JGF_TYPE = "code-analyzer-graph"

# Maps the Python class name stored in JGF metadata back to the Pydantic class.
_NODE_CLASSES: dict[str, type[BaseModel]] = {
    "ModuleNode": ModuleNode,
    "PackageNode": PackageNode,
    "ClassNode": ClassNode,
    "MethodNode": MethodNode,
    "FieldNode": FieldNode,
}


# ---------------------------------------------------------------------------
# JGF v2 serialisation helpers (module-level pure functions)
# ---------------------------------------------------------------------------


def _node_to_jgf(node: AnyNode) -> dict[str, object]:
    return {
        "id": node.id,
        "metadata": {
            "kind": type(node).__name__,
            "data": node.model_dump(mode="json"),
        },
    }


def _edge_to_jgf(edge: Edge) -> dict[str, object]:
    payload: dict[str, object] = {
        "source": edge.source,
        "target": edge.target,
        "relation": edge.kind,
        "directed": True,
    }
    if edge.attributes:
        payload["metadata"] = {"attributes": dict(edge.attributes)}
    return payload


def _to_jgf(
    nodes: dict[str, AnyNode],
    edges: dict[tuple[str, str, str], Edge],
) -> dict[str, object]:
    return {
        "graph": {
            "directed": True,
            "type": _JGF_TYPE,
            "metadata": {"version": _JGF_VERSION, "format": "jgf-v2"},
            "nodes": [_node_to_jgf(n) for n in nodes.values()],
            "edges": [_edge_to_jgf(e) for e in edges.values()],
        }
    }


def _from_jgf(store: JsonGraphStore, raw: dict[str, object]) -> None:
    """Populate *store* from a parsed JGF v2 dict.

    Raises:
        BackendUnavailableError: The dict is structurally malformed or
            contains an unknown node kind.
    """
    try:
        graph = raw["graph"]
        if not isinstance(graph, dict):
            raise BackendUnavailableError("JGF top-level 'graph' key must be an object.")

        for node_jgf in graph.get("nodes", []):
            meta = node_jgf["metadata"]
            kind: str = meta["kind"]
            node_cls = _NODE_CLASSES.get(kind)
            if node_cls is None:
                raise BackendUnavailableError(
                    f"Unknown node kind {kind!r} encountered while loading JGF."
                )
            node = node_cls.model_validate(meta["data"])
            store.write_node(node)  # type: ignore[arg-type]

        for edge_jgf in graph.get("edges", []):
            attrs: dict[str, str] = {}
            if "metadata" in edge_jgf:
                attrs = edge_jgf["metadata"].get("attributes", {})
            edge = Edge(
                source=edge_jgf["source"],
                target=edge_jgf["target"],
                kind=edge_jgf["relation"],
                attributes=attrs,
            )
            store.write_edge(edge)

    except (KeyError, TypeError, ValueError) as exc:
        raise BackendUnavailableError(f"Malformed JGF file: {exc}") from exc


# ---------------------------------------------------------------------------
# JsonGraphStore
# ---------------------------------------------------------------------------


class JsonGraphStore:
    """In-memory graph store backed by NetworkX MultiDiGraph, serialised to
    JGF v2 on ``commit()``.

    All writes are buffered in memory; nothing is written to disk until
    ``commit()`` is called.  ``reset()`` clears all data without touching the
    on-disk file.

    Args:
        output_path: Path where ``commit()`` writes the JGF file.
            Defaults to ``output/graph.jgf.json`` relative to the working
            directory.  The parent directory is created on demand.
    """

    def __init__(
        self,
        output_path: Path = Path("output/graph.jgf.json"),
    ) -> None:
        self._output_path = output_path
        self._nodes: dict[str, AnyNode] = {}
        self._graph: nx.MultiDiGraph = nx.MultiDiGraph()
        self._edge_objects: dict[tuple[str, str, str], Edge] = {}

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def write_node(self, node: AnyNode) -> None:
        """Write a new node.

        Raises:
            NodeAlreadyExistsError: A node with the same ``id`` already exists.
        """
        if node.id in self._nodes:
            raise NodeAlreadyExistsError(
                f"Node {node.id!r} already exists; use update_node() to mutate."
            )
        self._nodes[node.id] = node
        self._graph.add_node(node.id, kind=type(node).__name__)

    def write_edge(self, edge: Edge) -> None:
        """Write a new directed edge.

        Raises:
            EdgeAlreadyExistsError: An edge with the same
                ``(source, target, kind)`` already exists.
        """
        key = (edge.source, edge.target, edge.kind)
        if key in self._edge_objects:
            raise EdgeAlreadyExistsError(
                f"Edge ({edge.source!r} -[{edge.kind}]-> {edge.target!r}) "
                "already exists."
            )
        self._edge_objects[key] = edge
        self._graph.add_edge(
            edge.source, edge.target, key=edge.kind, **edge.attributes
        )

    def update_node(self, node: AnyNode) -> None:
        """Update an existing node in place.

        Raises:
            KeyError: The node's ``id`` does not exist.
        """
        if node.id not in self._nodes:
            raise KeyError(f"Node {node.id!r} does not exist; cannot update.")
        self._nodes[node.id] = node
        # networkx node metadata (only ``kind``) does not change on update.

    # ------------------------------------------------------------------
    # Read API — node lookup
    # ------------------------------------------------------------------

    def get_node(self, node_id: str) -> AnyNode:
        """Return node by id.

        Raises:
            KeyError: No node with ``node_id`` exists.
        """
        try:
            return self._nodes[node_id]
        except KeyError:
            raise KeyError(f"Node {node_id!r} not found.") from None

    def get_nodes_by_kind(self, kind: str) -> Iterator[AnyNode]:
        """Iterate over all nodes whose Python class name matches *kind*.

        Valid kind strings: ``"ModuleNode"``, ``"PackageNode"``,
        ``"ClassNode"``, ``"MethodNode"``, ``"FieldNode"``.
        Order is not guaranteed.
        """
        for node in self._nodes.values():
            if type(node).__name__ == kind:
                yield node

    # ------------------------------------------------------------------
    # Read API — edges
    # ------------------------------------------------------------------

    def get_edges(
        self,
        source: str | None = None,
        target: str | None = None,
        kind: str | None = None,
    ) -> Iterator[Edge]:
        """Iterate over edges matching all supplied filters.

        Omitting a parameter means "any value".  All three filters may be
        combined.  Order is not guaranteed.
        """
        for (s, t, k), edge in self._edge_objects.items():
            if source is not None and s != source:
                continue
            if target is not None and t != target:
                continue
            if kind is not None and k != kind:
                continue
            yield edge

    # ------------------------------------------------------------------
    # Read API — graph navigation helpers
    # ------------------------------------------------------------------

    def get_methods_in_class(self, class_fqn: str) -> Iterator[MethodNode]:
        """Iterate over MethodNodes owned by the given class (CONTAINS edges)."""
        for edge in self.get_edges(source=class_fqn, kind="CONTAINS"):
            node = self._nodes.get(edge.target)
            if isinstance(node, MethodNode):
                yield node

    def get_classes_in_package(self, package_fqn: str) -> Iterator[ClassNode]:
        """Iterate over ClassNodes in the given package (CONTAINS edges)."""
        for edge in self.get_edges(source=package_fqn, kind="CONTAINS"):
            node = self._nodes.get(edge.target)
            if isinstance(node, ClassNode):
                yield node

    def get_classes_in_module(self, module_id: str) -> Iterator[ClassNode]:
        """Iterate over all ClassNodes in the module (module → pkg → class)."""
        for pkg in self.get_packages_in_module(module_id):
            yield from self.get_classes_in_package(pkg.fqn)

    def get_packages_in_module(self, module_id: str) -> Iterator[PackageNode]:
        """Iterate over PackageNodes in the given module (CONTAINS edges)."""
        for edge in self.get_edges(source=module_id, kind="CONTAINS"):
            node = self._nodes.get(edge.target)
            if isinstance(node, PackageNode):
                yield node

    def get_modules(self) -> Iterator[ModuleNode]:
        """Iterate over all ModuleNodes."""
        for node in self._nodes.values():
            if isinstance(node, ModuleNode):
                yield node

    # ------------------------------------------------------------------
    # Read API — call graph traversal
    # ------------------------------------------------------------------

    def get_callers(self, method_fqn: str) -> Iterator[MethodNode]:
        """Iterate over MethodNodes that call *method_fqn* (reverse INVOKES)."""
        for edge in self.get_edges(target=method_fqn, kind="INVOKES"):
            node = self._nodes.get(edge.source)
            if isinstance(node, MethodNode):
                yield node

    def get_callees(self, method_fqn: str) -> Iterator[MethodNode]:
        """Iterate over MethodNodes called by *method_fqn* (forward INVOKES)."""
        for edge in self.get_edges(source=method_fqn, kind="INVOKES"):
            node = self._nodes.get(edge.target)
            if isinstance(node, MethodNode):
                yield node

    # ------------------------------------------------------------------
    # Read API — counts
    # ------------------------------------------------------------------

    def count_classes_in_module(self, module_id: str) -> int:
        """Return the number of ClassNodes in the given module."""
        return sum(1 for _ in self.get_classes_in_module(module_id))

    def count_modules(self) -> int:
        """Return the total number of ModuleNodes."""
        return sum(1 for _ in self.get_modules())

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Clear all nodes and edges from memory.  Does not touch the JGF file."""
        self._nodes.clear()
        self._edge_objects.clear()
        self._graph.clear()

    def commit(self) -> None:
        """Write the in-memory graph to the configured JGF v2 file.

        Creates parent directories on demand.  Idempotent — calling
        ``commit()`` twice with no intervening writes produces an identical
        file.

        Raises:
            BackendUnavailableError: The output path cannot be written.
        """
        try:
            self._output_path.parent.mkdir(parents=True, exist_ok=True)
            jgf_data = _to_jgf(self._nodes, self._edge_objects)
            self._output_path.write_text(
                json.dumps(jgf_data, indent=2, default=str),
                encoding="utf-8",
            )
        except OSError as exc:
            raise BackendUnavailableError(
                f"Cannot write JGF file to {self._output_path}: {exc}"
            ) from exc

    # ------------------------------------------------------------------
    # Class method — load from existing JGF file
    # ------------------------------------------------------------------

    @classmethod
    def load(cls, path: Path) -> JsonGraphStore:
        """Create a ``JsonGraphStore`` populated from an existing JGF v2 file.

        Args:
            path: Path to the ``.jgf.json`` file to load.

        Returns:
            A ``JsonGraphStore`` whose ``output_path`` is set to *path*,
            ready for further writes or queries.

        Raises:
            BackendUnavailableError: The file cannot be read, is not valid
                JSON, or contains unknown node kinds.
        """
        try:
            raw: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BackendUnavailableError(
                f"Cannot load JGF file from {path}: {exc}"
            ) from exc
        store = cls(output_path=path)
        _from_jgf(store, raw)
        return store

    # ------------------------------------------------------------------
    # Dunder helpers
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"JsonGraphStore("
            f"nodes={len(self._nodes)}, "
            f"edges={len(self._edge_objects)}, "
            f"output_path={self._output_path!r})"
        )
