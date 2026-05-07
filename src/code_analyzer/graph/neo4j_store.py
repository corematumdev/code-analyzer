"""Neo4jGraphStore — graph store backed by a Neo4j database.

Uses the official ``neo4j`` Python driver with explicit transaction control.
All writes and reads within a session share a single open transaction, which
is committed on ``commit()`` and rolled back on ``reset()`` / ``close()``.

Serialisation strategy
----------------------
Every node is stored as a Neo4j node with:
  - a label matching its Python class name (e.g. ``:ClassNode``)
  - a native ``id`` property (indexed, used for all lookups)
  - a ``__kind__`` property (redundant but useful for cross-type MATCH)
  - a ``__data__`` property (full ``model_dump(mode="json")`` JSON string)

Every edge is stored as a Neo4j relationship whose type matches the edge
``kind`` (e.g. ``:CONTAINS``, ``:INVOKES``).  The relationship carries a
``__data__`` property with the full ``Edge.model_dump(mode="json")`` JSON
string so round-trips are lossless.

Edge ``kind`` values are validated before being interpolated into Cypher
queries.  Only the seven kinds defined in ``data-model.md §2`` are allowed.

Transaction lifecycle
---------------------
``_get_tx()`` lazily opens a Neo4j session and begins an explicit write
transaction.  Subsequent writes and reads share this transaction.  On
``commit()`` the transaction is committed and the session is closed.  On
``reset()`` the transaction is rolled back, then a fresh session deletes
all nodes/edges.

Protocol compliance
-------------------
Implements every method of ``GraphStore`` (contracts/graph-store.md).
Pipeline code must not import this class directly — use ``GraphStore`` only.
"""
from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import neo4j
from neo4j import GraphDatabase, Transaction
from neo4j.exceptions import AuthError, ServiceUnavailable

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
    IntegrityError,
    NodeAlreadyExistsError,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from code_analyzer.config import Neo4jConfig

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Permissible edge kinds — used to guard against Cypher injection via
# f-string interpolation of the relationship type.
_VALID_EDGE_KINDS: frozenset[str] = frozenset(
    {"CONTAINS", "DEPENDS_ON", "EXTENDS", "IMPLEMENTS", "INVOKES", "ACCESSES", "INJECTS"}
)

_NODE_CLASSES: dict[str, type] = {
    "ModuleNode": ModuleNode,
    "PackageNode": PackageNode,
    "ClassNode": ClassNode,
    "MethodNode": MethodNode,
    "FieldNode": FieldNode,
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _safe_kind(kind: str) -> str:
    """Return *kind* if it is a valid edge kind, else raise ``ValueError``.

    Guards against Cypher injection via the relationship-type interpolation
    in f-string queries.
    """
    if kind not in _VALID_EDGE_KINDS:
        raise ValueError(
            f"Unknown edge kind {kind!r}. "
            f"Valid kinds: {sorted(_VALID_EDGE_KINDS)}"
        )
    return kind


def _node_from_record(record: neo4j.Record) -> AnyNode:
    """Reconstruct an ``AnyNode`` from a Neo4j ``Record`` that exposes
    ``kind`` and ``data`` columns."""
    kind: str = record["kind"]
    data: dict[str, object] = json.loads(record["data"])
    node_cls = _NODE_CLASSES.get(kind)
    if node_cls is None:
        raise IntegrityError(f"Unknown node kind {kind!r} returned from Neo4j.")
    return node_cls.model_validate(data)  # type: ignore[attr-defined, no-any-return]


# ---------------------------------------------------------------------------
# Neo4jGraphStore
# ---------------------------------------------------------------------------


class Neo4jGraphStore:
    """Graph store backed by a Neo4j database.

    All writes and reads share one explicit transaction, committed on
    ``commit()``.  A new transaction is begun lazily on the next operation
    after each commit.

    Args:
        config: ``Neo4jConfig`` with ``uri``, ``user``, ``database``, and
            ``password_env`` (name of the env var that holds the password).

    Raises:
        BackendUnavailableError: Neo4j is unreachable or authentication fails
            at construction time (``verify_connectivity()`` is called).
    """

    def __init__(self, config: Neo4jConfig) -> None:
        password = os.environ.get(config.password_env, "")
        try:
            self._driver: neo4j.Driver = GraphDatabase.driver(
                config.uri, auth=(config.user, password)
            )
            self._driver.verify_connectivity()
        except (ServiceUnavailable, AuthError) as exc:
            raise BackendUnavailableError(
                f"Cannot connect to Neo4j at {config.uri}: {exc}"
            ) from exc
        self._config = config
        self._session: neo4j.Session | None = None
        self._tx: Transaction | None = None

    # ------------------------------------------------------------------
    # Internal transaction management
    # ------------------------------------------------------------------

    def _get_tx(self) -> Transaction:
        """Return the active write transaction, opening one if needed.

        Raises:
            BackendUnavailableError: Neo4j session cannot be opened.
        """
        try:
            if self._session is None:
                self._session = self._driver.session(
                    database=self._config.database
                )
            if self._tx is None:
                self._tx = self._session.begin_transaction()
            return self._tx
        except (ServiceUnavailable, AuthError) as exc:
            raise BackendUnavailableError(
                f"Cannot open Neo4j transaction: {exc}"
            ) from exc

    def _close_session(self) -> None:
        """Discard the current transaction handle and close the session."""
        self._tx = None
        if self._session is not None:
            self._session.close()
            self._session = None

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def write_node(self, node: AnyNode) -> None:
        """Write a new node.

        Uses ``MATCH`` first to detect duplicates before ``CREATE``,
        satisfying the error-contract requirement while avoiding silent
        upserts.

        Raises:
            NodeAlreadyExistsError: A node with the same ``id`` already exists.
            BackendUnavailableError: Neo4j is unreachable.
        """
        tx = self._get_tx()
        result = tx.run(
            "MATCH (n {id: $id}) RETURN n.id AS id LIMIT 1", id=node.id
        )
        if result.single() is not None:
            raise NodeAlreadyExistsError(
                f"Node {node.id!r} already exists; use update_node() to mutate."
            )
        kind = type(node).__name__
        data_json = json.dumps(node.model_dump(mode="json"))
        tx.run(
            f"CREATE (n:{kind} {{id: $id, __kind__: $kind, __data__: $data}})",
            id=node.id,
            kind=kind,
            data=data_json,
        )

    def write_edge(self, edge: Edge) -> None:
        """Write a new directed edge.

        Raises:
            EdgeAlreadyExistsError: An edge with the same
                ``(source, target, kind)`` already exists.
            BackendUnavailableError: Neo4j is unreachable.
            ValueError: ``edge.kind`` is not a recognised edge kind.
        """
        _safe_kind(edge.kind)
        tx = self._get_tx()
        result = tx.run(
            f"MATCH ({{id: $source}})-[r:{edge.kind}]->({{id: $target}}) "
            "RETURN r LIMIT 1",
            source=edge.source,
            target=edge.target,
        )
        if result.single() is not None:
            raise EdgeAlreadyExistsError(
                f"Edge ({edge.source!r} -[{edge.kind}]-> {edge.target!r}) "
                "already exists."
            )
        data_json = json.dumps(edge.model_dump(mode="json"))
        tx.run(
            f"MATCH (a {{id: $source}}), (b {{id: $target}}) "
            f"CREATE (a)-[r:{edge.kind} {{__data__: $data}}]->(b)",
            source=edge.source,
            target=edge.target,
            data=data_json,
        )

    def update_node(self, node: AnyNode) -> None:
        """Update an existing node's ``__data__`` property in place.

        Raises:
            KeyError: The node's ``id`` does not exist.
            BackendUnavailableError: Neo4j is unreachable.
        """
        tx = self._get_tx()
        result = tx.run(
            "MATCH (n {id: $id}) RETURN n.id AS id LIMIT 1", id=node.id
        )
        if result.single() is None:
            raise KeyError(f"Node {node.id!r} does not exist; cannot update.")
        kind = type(node).__name__
        data_json = json.dumps(node.model_dump(mode="json"))
        tx.run(
            "MATCH (n {id: $id}) SET n.__data__ = $data, n.__kind__ = $kind",
            id=node.id,
            data=data_json,
            kind=kind,
        )

    # ------------------------------------------------------------------
    # Read API — node lookup
    # ------------------------------------------------------------------

    def get_node(self, node_id: str) -> AnyNode:
        """Return node by id.

        Raises:
            KeyError: No node with ``node_id`` exists.
            BackendUnavailableError: Neo4j is unreachable.
        """
        tx = self._get_tx()
        result = tx.run(
            "MATCH (n {id: $id}) RETURN n.__kind__ AS kind, n.__data__ AS data",
            id=node_id,
        )
        record = result.single()
        if record is None:
            raise KeyError(f"Node {node_id!r} not found.")
        return _node_from_record(record)

    def get_nodes_by_kind(self, kind: str) -> Iterator[AnyNode]:
        """Iterate over all nodes whose label matches *kind*.

        Valid kind strings: ``"ModuleNode"``, ``"PackageNode"``,
        ``"ClassNode"``, ``"MethodNode"``, ``"FieldNode"``.
        Order is not guaranteed.
        """
        if kind not in _NODE_CLASSES:
            return
        tx = self._get_tx()
        result = tx.run(
            f"MATCH (n:{kind}) RETURN n.__kind__ AS kind, n.__data__ AS data"
        )
        for record in result:
            yield _node_from_record(record)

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

        Any combination of ``source``, ``target``, ``kind`` may be supplied;
        omitting a parameter means "any value".  Order is not guaranteed.

        Raises:
            ValueError: *kind* is not a recognised edge kind.
        """
        tx = self._get_tx()
        rel_pattern = f"[r:{_safe_kind(kind)}]" if kind else "[r]"
        where: list[str] = []
        params: dict[str, str] = {}
        if source is not None:
            where.append("a.id = $source")
            params["source"] = source
        if target is not None:
            where.append("b.id = $target")
            params["target"] = target
        where_clause = (" WHERE " + " AND ".join(where)) if where else ""
        query = (
            f"MATCH (a)-{rel_pattern}->(b)"
            f"{where_clause} "
            "RETURN r.__data__ AS data"
        )
        result = tx.run(query, **params)  # type: ignore[arg-type]
        for record in result:
            yield Edge.model_validate_json(record["data"])

    # ------------------------------------------------------------------
    # Read API — graph navigation helpers
    # ------------------------------------------------------------------

    def get_methods_in_class(self, class_fqn: str) -> Iterator[MethodNode]:
        """Iterate over MethodNodes owned by the given class (CONTAINS edges)."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH ({id: $fqn})-[:CONTAINS]->(m:MethodNode) "
            "RETURN m.__kind__ AS kind, m.__data__ AS data",
            fqn=class_fqn,
        )
        for record in result:
            node = _node_from_record(record)
            if isinstance(node, MethodNode):
                yield node

    def get_classes_in_package(self, package_fqn: str) -> Iterator[ClassNode]:
        """Iterate over ClassNodes in the given package (CONTAINS edges)."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH ({id: $fqn})-[:CONTAINS]->(c:ClassNode) "
            "RETURN c.__kind__ AS kind, c.__data__ AS data",
            fqn=package_fqn,
        )
        for record in result:
            node = _node_from_record(record)
            if isinstance(node, ClassNode):
                yield node

    def get_classes_in_module(self, module_id: str) -> Iterator[ClassNode]:
        """Iterate over all ClassNodes in the module (module → pkg → class)."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH ({id: $mid})-[:CONTAINS]->(:PackageNode)-[:CONTAINS]->(c:ClassNode) "
            "RETURN c.__kind__ AS kind, c.__data__ AS data",
            mid=module_id,
        )
        for record in result:
            node = _node_from_record(record)
            if isinstance(node, ClassNode):
                yield node

    def get_packages_in_module(self, module_id: str) -> Iterator[PackageNode]:
        """Iterate over PackageNodes in the given module (CONTAINS edges)."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH ({id: $mid})-[:CONTAINS]->(p:PackageNode) "
            "RETURN p.__kind__ AS kind, p.__data__ AS data",
            mid=module_id,
        )
        for record in result:
            node = _node_from_record(record)
            if isinstance(node, PackageNode):
                yield node

    def get_modules(self) -> Iterator[ModuleNode]:
        """Iterate over all ModuleNodes."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH (m:ModuleNode) "
            "RETURN m.__kind__ AS kind, m.__data__ AS data"
        )
        for record in result:
            node = _node_from_record(record)
            if isinstance(node, ModuleNode):
                yield node

    # ------------------------------------------------------------------
    # Read API — call graph traversal
    # ------------------------------------------------------------------

    def get_callers(self, method_fqn: str) -> Iterator[MethodNode]:
        """Iterate over MethodNodes that call *method_fqn* (reverse INVOKES)."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH (caller:MethodNode)-[:INVOKES]->({id: $fqn}) "
            "RETURN caller.__kind__ AS kind, caller.__data__ AS data",
            fqn=method_fqn,
        )
        for record in result:
            node = _node_from_record(record)
            if isinstance(node, MethodNode):
                yield node

    def get_callees(self, method_fqn: str) -> Iterator[MethodNode]:
        """Iterate over MethodNodes called by *method_fqn* (forward INVOKES)."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH ({id: $fqn})-[:INVOKES]->(callee:MethodNode) "
            "RETURN callee.__kind__ AS kind, callee.__data__ AS data",
            fqn=method_fqn,
        )
        for record in result:
            node = _node_from_record(record)
            if isinstance(node, MethodNode):
                yield node

    # ------------------------------------------------------------------
    # Read API — counts
    # ------------------------------------------------------------------

    def count_classes_in_module(self, module_id: str) -> int:
        """Return the number of ClassNodes in the given module."""
        tx = self._get_tx()
        result = tx.run(
            "MATCH ({id: $mid})-[:CONTAINS]->(:PackageNode)-[:CONTAINS]->(c:ClassNode) "
            "RETURN count(c) AS cnt",
            mid=module_id,
        )
        record = result.single()
        return int(record["cnt"]) if record else 0

    def count_modules(self) -> int:
        """Return the total number of ModuleNodes."""
        tx = self._get_tx()
        result = tx.run("MATCH (m:ModuleNode) RETURN count(m) AS cnt")
        record = result.single()
        return int(record["cnt"]) if record else 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Delete every node and relationship from the database.

        Rolls back any open write transaction before issuing the delete.

        Raises:
            BackendUnavailableError: Neo4j is unreachable.
        """
        if self._tx is not None:
            self._tx.rollback()
        self._close_session()
        try:
            with self._driver.session(database=self._config.database) as session:
                session.run("MATCH (n) DETACH DELETE n")
        except (ServiceUnavailable, AuthError) as exc:
            raise BackendUnavailableError(
                f"Neo4j reset failed: {exc}"
            ) from exc

    def commit(self) -> None:
        """Commit the current write transaction and close the session.

        Idempotent — calling ``commit()`` with no pending writes is a no-op.

        Raises:
            BackendUnavailableError: The commit fails.
        """
        if self._tx is None:
            return
        try:
            self._tx.commit()
        except (ServiceUnavailable, AuthError) as exc:
            raise BackendUnavailableError(
                f"Neo4j commit failed: {exc}"
            ) from exc
        finally:
            self._close_session()

    def close(self) -> None:
        """Roll back any pending transaction and close the driver.

        Call this when the store is no longer needed (e.g. end of CLI
        command) to release the Neo4j connection pool.
        """
        if self._tx is not None:
            self._tx.rollback()
        self._close_session()
        self._driver.close()

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    def __enter__(self) -> Neo4jGraphStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return (
            f"Neo4jGraphStore("
            f"uri={self._config.uri!r}, "
            f"database={self._config.database!r}, "
            f"tx_open={self._tx is not None})"
        )
