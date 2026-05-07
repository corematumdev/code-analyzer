"""GraphStore Protocol and its exception hierarchy.

All pipeline code (scanner, enricher, synthesizer, CLI) accesses the
structural graph **exclusively** through this Protocol — Constitution Hard Gate II
(Backend Abstraction).

No pipeline code may import ``JsonGraphStore`` or ``Neo4jGraphStore`` directly.
The static gate in ``tests/unit/test_imports.py`` enforces this at CI time.

Two interchangeable backend implementations exist:
  • ``JsonGraphStore``   — NetworkX in-memory graph + JGF v2 file serialisation.
  • ``Neo4jGraphStore``  — neo4j Python driver, transaction-bounded writes.

Both must pass identical Protocol-conformance tests (``test_graph_store_protocol.py``)
and the integration ``test_backend_parity`` test.

Error contract (contracts/graph-store.md §Error contract):
  write_node    → NodeAlreadyExistsError     if duplicate id
  write_edge    → EdgeAlreadyExistsError     if duplicate (source, target, kind)
  update_node   → KeyError                   if id does not exist
  get_node      → KeyError                   if id does not exist
  any operation → BackendUnavailableError    if backend unreachable / path unwritable
  any operation → IntegrityError             if inconsistent state detected

Errors are raised, never silently swallowed (Constitution Principle X).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterator

from code_analyzer.graph.models import (
    AnyNode,
    ClassNode,
    Edge,
    MethodNode,
    ModuleNode,
    PackageNode,
)

# ---------------------------------------------------------------------------
# BaseNode — the union of all structural node types (data-model.md §1)
# The Protocol uses this alias to match the terminology in the contract doc.
# ---------------------------------------------------------------------------

BaseNode = AnyNode
"""Union alias: ``ModuleNode | PackageNode | ClassNode | MethodNode | FieldNode``."""


# ---------------------------------------------------------------------------
# Exception hierarchy
# ---------------------------------------------------------------------------


class GraphStoreError(Exception):
    """Base class for all GraphStore-specific errors."""


class NodeAlreadyExistsError(GraphStoreError):
    """Raised by ``write_node()`` when a node with the same ``id`` already exists.

    The caller must use ``update_node()`` if mutation is intended.
    """


class EdgeAlreadyExistsError(GraphStoreError):
    """Raised by ``write_edge()`` when an edge with the same
    ``(source, target, kind)`` triple already exists.
    """


class BackendUnavailableError(GraphStoreError):
    """Raised when the backend cannot be reached or the output path is not writable.

    Examples:
      • Neo4j connection refused or authentication failed.
      • JGF output directory does not exist and cannot be created.
    """


class IntegrityError(GraphStoreError):
    """Raised when an inconsistent graph state is detected.

    Examples:
      • An edge references a source or target node that does not exist.
      • A node's invariants are violated after a round-trip through the backend.
    """


# ---------------------------------------------------------------------------
# GraphStore Protocol (contracts/graph-store.md Interface section)
# ---------------------------------------------------------------------------


class GraphStore(Protocol):
    """Single access point for the structural code graph (Constitution Hard Gate II).

    Both ``JsonGraphStore`` and ``Neo4jGraphStore`` implement this Protocol.
    Pipeline code uses only this interface — never the concrete implementations.

    ``BaseNode`` is the union ``ModuleNode | PackageNode | ClassNode | MethodNode |
    FieldNode``.  The ``kind`` string used by ``get_nodes_by_kind`` is the Python
    class name of the node type (e.g. ``"ClassNode"``, ``"MethodNode"``).
    """

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def write_node(self, node: BaseNode) -> None:
        """Write a new node to the graph.

        Raises:
            NodeAlreadyExistsError: A node with ``node.id`` already exists.
            BackendUnavailableError: Backend cannot be reached.
        """
        ...

    def write_edge(self, edge: Edge) -> None:
        """Write a new directed edge to the graph.

        Raises:
            EdgeAlreadyExistsError: An edge with the same ``(source, target, kind)``
                triple already exists.
            BackendUnavailableError: Backend cannot be reached.
        """
        ...

    def update_node(self, node: BaseNode) -> None:
        """Update an existing node in place.

        This is the **only** mutation operation on nodes after the initial scan.
        It is used exclusively to set ``spec_hash`` and ``audit_status`` on
        ``MethodNode`` instances after enrichment / audit.

        Raises:
            KeyError: ``node.id`` does not exist in the graph.
            BackendUnavailableError: Backend cannot be reached.
        """
        ...

    # ------------------------------------------------------------------
    # Read API — node lookup
    # ------------------------------------------------------------------

    def get_node(self, node_id: str) -> BaseNode:
        """Return the node with the given id.

        Raises:
            KeyError: No node with ``node_id`` exists.
            BackendUnavailableError: Backend cannot be reached.
        """
        ...

    def get_nodes_by_kind(self, kind: str) -> Iterator[BaseNode]:
        """Iterate over all nodes of the given kind.

        ``kind`` is the Python class name of the node type:
        ``"ModuleNode"``, ``"PackageNode"``, ``"ClassNode"``,
        ``"MethodNode"``, or ``"FieldNode"``.

        Order is unspecified; consumers must not rely on it.
        """
        ...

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

        Any combination of ``source``, ``target``, and ``kind`` may be
        supplied; omitting a parameter means "any value for that field".
        Order is unspecified.
        """
        ...

    # ------------------------------------------------------------------
    # Read API — graph navigation helpers
    # ------------------------------------------------------------------

    def get_methods_in_class(self, class_fqn: str) -> Iterator[MethodNode]:
        """Iterate over all ``MethodNode`` instances owned by the given class.

        Implemented via CONTAINS edges from the class to its methods.
        """
        ...

    def get_classes_in_package(self, package_fqn: str) -> Iterator[ClassNode]:
        """Iterate over all ``ClassNode`` instances in the given package.

        Implemented via CONTAINS edges from the package to its classes.
        """
        ...

    def get_classes_in_module(self, module_id: str) -> Iterator[ClassNode]:
        """Iterate over all ``ClassNode`` instances in the given module.

        Traverses CONTAINS edges transitively (module → package → class).
        """
        ...

    def get_packages_in_module(self, module_id: str) -> Iterator[PackageNode]:
        """Iterate over all ``PackageNode`` instances in the given module.

        Implemented via CONTAINS edges from the module to its packages.
        """
        ...

    def get_modules(self) -> Iterator[ModuleNode]:
        """Iterate over all ``ModuleNode`` instances in the graph."""
        ...

    # ------------------------------------------------------------------
    # Read API — call graph traversal
    # ------------------------------------------------------------------

    def get_callers(self, method_fqn: str) -> Iterator[MethodNode]:
        """Iterate over ``MethodNode`` instances that call the given method.

        Traverses INVOKES edges in the **reverse** direction
        (i.e., returns callers of ``method_fqn``).
        """
        ...

    def get_callees(self, method_fqn: str) -> Iterator[MethodNode]:
        """Iterate over ``MethodNode`` instances called by the given method.

        Traverses INVOKES edges in the **forward** direction
        (i.e., returns methods called by ``method_fqn``).
        """
        ...

    # ------------------------------------------------------------------
    # Read API — counts (used by synthesis collapse-threshold logic)
    # ------------------------------------------------------------------

    def count_classes_in_module(self, module_id: str) -> int:
        """Return the number of ``ClassNode`` instances in the given module."""
        ...

    def count_modules(self) -> int:
        """Return the total number of ``ModuleNode`` instances."""
        ...

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Destroy all nodes and edges, returning the store to an empty state.

        Called by the ``scan`` command when ``--reset`` is passed and by
        tests for isolation between test cases.
        """
        ...

    def commit(self) -> None:
        """Persist any buffered writes. Idempotent.

        For ``Neo4jGraphStore``: commits the current transaction.
        For ``JsonGraphStore``: writes the in-memory NetworkX graph to
        the configured ``output/graph.jgf.json`` file.
        """
        ...
