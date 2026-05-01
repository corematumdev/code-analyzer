# Contract: `GraphStore` Protocol

**Module**: `src/code_analyzer/graph/store.py` | **Plan**: [../plan.md](../plan.md)
**Constitutional Gates**: Hard Gate I (Layered Storage), Hard Gate II (Backend Abstraction)

## Purpose

`GraphStore` is the single Protocol through which all pipeline code (scanner, enricher, synthesizer, CLI) accesses the structural graph. It supports two interchangeable backend implementations — `Neo4jGraphStore` (default, neo4j Python driver) and `JsonGraphStore` (NetworkX + JGF v2 serialization). Both are first-class implementations of this Protocol from build prompt §12 step 3 of Pass 1; both pass identical Protocol-conformance unit tests and the integration `test_backend_parity`.

This Protocol is what makes Hard Gate II enforceable. Pipeline code that bypasses the Protocol creates invisible coupling to one backend and breaks under backend-swap.

## Interface

```python
class GraphStore(Protocol):
    # Write API
    def write_node(self, node: BaseNode) -> None: ...
    def write_edge(self, edge: Edge) -> None: ...
    def update_node(self, node: BaseNode) -> None:
        """Update an existing node in place. Used to set spec_hash and
        audit_status after enrichment / audit. The only mutation operation
        on existing nodes."""

    # Read API — node lookup
    def get_node(self, node_id: str) -> BaseNode: ...
    def get_nodes_by_kind(self, kind: str) -> Iterator[BaseNode]: ...

    # Read API — edges
    def get_edges(
        self,
        source: str | None = None,
        target: str | None = None,
        kind: str | None = None,
    ) -> Iterator[Edge]: ...

    # Read API — graph navigation helpers
    def get_methods_in_class(self, class_fqn: str) -> Iterator[MethodNode]: ...
    def get_classes_in_package(self, package_fqn: str) -> Iterator[ClassNode]: ...
    def get_classes_in_module(self, module_id: str) -> Iterator[ClassNode]: ...
    def get_packages_in_module(self, module_id: str) -> Iterator[PackageNode]: ...
    def get_modules(self) -> Iterator[ModuleNode]: ...

    # Read API — call graph traversal
    def get_callers(self, method_fqn: str) -> Iterator[MethodNode]: ...
    def get_callees(self, method_fqn: str) -> Iterator[MethodNode]: ...

    # Read API — counts (used by synthesis collapse-threshold logic)
    def count_classes_in_module(self, module_id: str) -> int: ...
    def count_modules(self) -> int: ...

    # Lifecycle
    def reset(self) -> None:
        """Clear all data. Used for fresh scans (--reset flag) and tests."""
    def commit(self) -> None:
        """Persist any buffered writes. For Neo4j, commits the current
        transaction. For JGF, writes the in-memory graph to the configured
        output file."""
```

`BaseNode` is the union of `ModuleNode | PackageNode | ClassNode | MethodNode | FieldNode`; node `kind` is inferred from the node's Python type (build prompt §5.1 + plan data-model.md §1).

## Semantics

**Write semantics.**
- `write_node(node)` writes a new node. If a node with the same `id` already exists, raises `NodeAlreadyExistsError` (no implicit upsert).
- `write_edge(edge)` writes a new edge. If an edge with the same `(source, target, kind)` already exists, raises `EdgeAlreadyExistsError` (no implicit upsert).
- `update_node(node)` updates an existing node in place. The node's `id` must exist; otherwise raises `KeyError`. Used exclusively to set `spec_hash` and `audit_status` on `MethodNode`s after enrichment / audit.
- All writes are buffered until `commit()` is called. For Neo4j, this is the transaction boundary. For JGF, this is the file-write boundary.

**Read semantics.**
- `get_node(node_id)` returns the node or raises `KeyError`.
- `get_nodes_by_kind(kind)` is an iterator; consumers must not assume order.
- `get_edges(source=None, target=None, kind=None)` returns all edges matching the (optional) filter. Any combination of filters is supported.
- `get_methods_in_class()`, `get_classes_in_package()`, etc., are convenience methods over the underlying CONTAINS edges; they exist for query clarity and to let backends optimize their own indexes.
- `get_callers()` / `get_callees()` traverse INVOKES edges in the reverse / forward direction respectively.

**Lifecycle.**
- `reset()` is destructive — clears all nodes and edges. Called by the scan command when `--reset` is passed; called by tests for cleanup.
- `commit()` is idempotent.

## Error contract

| Operation | Error | When raised |
|---|---|---|
| `write_node` | `NodeAlreadyExistsError` | duplicate `id` |
| `write_edge` | `EdgeAlreadyExistsError` | duplicate `(source, target, kind)` |
| `update_node` | `KeyError` | node `id` does not exist |
| `get_node` | `KeyError` | node `id` does not exist |
| any | `BackendUnavailableError` | Neo4j connection failure, JGF file path unwritable |
| any | `IntegrityError` | inconsistent state detected (e.g., edge references a node that doesn't exist) |

Errors are raised, not silently swallowed (Constitution Principle X). The pipeline catches them at the stage boundary and surfaces them in the verification / audit / cost reports per FR-031, FR-033.

## Test obligations

**Unit tests** (per implementation, in `tests/unit/test_json_store.py` and `tests/unit/test_neo4j_store.py`):

- Each Protocol method exercised against the implementation.
- Round-trip tests: write a node / edge, read it back, assert equality.
- Error-contract tests: duplicate writes raise the expected errors; missing-node updates raise `KeyError`.
- `reset()` clears all data verifiably.
- `commit()` is idempotent.

**Protocol-conformance tests** (in `tests/unit/test_graph_store_protocol.py`):

- Parametrized over `[json_store, neo4j_store]` fixtures, runs the same test bodies against both backends. Any divergence in behavior is a Protocol violation that must be fixed at the Protocol level (add a clarifying method or raise the same error from both backends).

**Integration tests** (in `tests/integration/test_multimodule_fixture.py`):

- `test_graph_no_content_embedded` — runs the full pipeline against the fixture with the JGF backend, then inspects the JGF file and asserts:
  - No distinctive method-body text from any source file appears in the JGF.
  - No distinctive `MethodSpec` text appears.
  - No distinctive summary text or Markdown headings appear.
  - The Neo4j-backend equivalent runs Cypher `MATCH (n) RETURN n.* ` and asserts no node property contains content fragments.
- `test_backend_parity` — runs scan against the fixture with both backends, asserts:
  - Node count matches.
  - Edge count by kind matches.
  - Stereotype distribution matches (count of controllers / services / repositories).
  - For a sample of nodes, structural fields are equivalent (`fqn`, `stereotype`, `extends`, `implements`).

**Static check** (in `tests/unit/test_imports.py`):

- AST-scans the codebase under `src/code_analyzer/` (excluding `src/code_analyzer/graph/`). Asserts that no import of `JsonGraphStore` or `Neo4jGraphStore` appears outside `graph/`. Asserts that no `isinstance(_, GraphStore)` or backend-specific isinstance checks appear in pipeline code. This is the static gate for Hard Gate II.
