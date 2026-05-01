# Contract: jQAssistant subprocess integration

**Module**: `src/code_analyzer/scanner/jqassistant.py` | **Plan**: [../plan.md](../plan.md)
**Constitutional Principle**: VII (Static Analysis Boundary), VIII (Single Integration Points)

## Purpose

`scanner/jqassistant.py` is the single integration point for jQAssistant. It owns the subprocess invocation of the `jqassistant.sh` CLI, the management of the embedded Neo4j store that jQAssistant populates, and the dispatch of the Cypher queries from build prompt §8.4 against that store. No other module in the analyzer talks to jQAssistant.

This contract codifies the embedded-server-mode decision from research.md §1.

## Interface

```python
class JqassistantSession:
    """Manages a single jQAssistant scan session with a shared embedded
    Neo4j store. Used as a context manager."""

    def __init__(self, config: JqassistantConfig) -> None: ...

    def __enter__(self) -> "JqassistantSession":
        """Start the embedded jQAssistant Neo4j server. Allocate a Bolt
        port. Verify the binary is on PATH."""

    def __exit__(self, *args) -> None:
        """Stop the embedded server. Optionally clean up the local store."""

    def scan_module(self, module: ModuleNode, classes_dir: Path) -> ScanResult:
        """Invoke `jqassistant scan` against the module's compiled
        target/classes directory. Accumulates into the shared store
        (does not reset between modules)."""

    def query(self, cypher: str, **params) -> list[dict]:
        """Run a Cypher query against the accumulated store. Returns a
        list of records (each a dict mapping column name to value)."""

    def reset_store(self) -> None:
        """Clear the embedded jQAssistant store. Called only at session
        start when --reset is passed."""

@dataclass
class ScanResult:
    module_id: str
    classes_scanned: int
    methods_discovered: int
    duration_ms: int
    succeeded: bool
    error: str | None              # populated when succeeded == False
```

## Semantics

### Subprocess invocation

The implementation shells out to `jqassistant.sh` via `subprocess.run` with explicit timeout (default 300s per module, configurable). Invocation:

```bash
jqassistant.sh scan -f <classes_dir> --store-uri bolt://localhost:<allocated_port>
```

The store URI is held by the `JqassistantSession` for the duration of the scan; subsequent module scans within the same session reuse the same URI, accumulating facts.

### Embedded server lifecycle

- On `__enter__`: allocate a free local port (using `socket.bind(('127.0.0.1', 0))` to find one), launch the embedded jQAssistant Neo4j on that port via `jqassistant.sh server start --bolt-port <port>`. Wait for readiness (poll until `bolt://localhost:<port>` accepts connections, with a 30s timeout).
- On `__exit__`: shut down the server cleanly (`jqassistant.sh server stop`). On abnormal exit, also kill any orphaned process by pid.
- Concurrency: the analyzer is single-process within a run, but the port-allocation strategy avoids collisions if multiple `code-analyzer` invocations run on the same machine.

### Cypher query dispatch

The Cypher queries from build prompt §8.4 are stored as constants in `scanner/cypher_queries.py` and dispatched through `JqassistantSession.query(cypher, **params)`. Each query runs once after all modules are scanned.

The five queries (paraphrased — full text in `scanner/cypher_queries.py`):

1. **Classes with annotations.** `MATCH (t:Type) OPTIONAL MATCH (t)-[:ANNOTATED_BY]->(a:Annotation) RETURN t, collect(a) as annotations`
2. **Methods with line ranges, annotations, parameters.** `MATCH (m:Method)<-[:DECLARES]-(t:Type) OPTIONAL MATCH (m)-[:ANNOTATED_BY]->(a:Annotation) OPTIONAL MATCH (m)-[:HAS_PARAMETER]->(p:Parameter) RETURN m, t, collect(a), collect(p)`
3. **Method invocations.** `MATCH (caller:Method)-[i:INVOKES]->(callee:Method) RETURN caller, callee`
4. **Field accesses.** `MATCH (m:Method)-[r:READS|WRITES]->(f:Field) RETURN m, f, type(r) as access_type`
5. **Inheritance and interfaces.** `MATCH (sub:Type)-[:EXTENDS]->(super:Type) RETURN sub, super` and `MATCH (impl:Type)-[:IMPLEMENTS]->(intf:Type) RETURN impl, intf`
6. **Annotation attribute values.** `MATCH (a:Annotation)-[:HAS_VALUE]->(v:Value) RETURN a, v`

Translator code (`scanner/translator.py`) consumes these query results and produces Pydantic `ClassNode` / `MethodNode` / `Edge` instances.

### Error handling (Constitution Principle X)

- **Binary not on PATH.** Raised at `__enter__` as `JqassistantBinaryNotFoundError` with a clear message pointing at install docs.
- **Embedded server fails to start.** Raised as `JqassistantServerError` carrying the stderr from the failed start.
- **Per-module scan failure.** Recorded on the `ScanResult` with `succeeded=False, error=<message>`. The pipeline continues with subsequent modules; the failure is included in the verification report per FR-033.
- **Cypher query returns malformed data.** Logged with full context as `error.scan.cypher_query`; the offending row is skipped; the issue is included in the verification report's "Findings" section per FR-033.
- **Embedded server doesn't shut down cleanly.** Logged as a warning; the orphaned process is killed by pid. Does not fail the run.

No silent fallback. No `except Exception: pass`.

## Error contract

| Operation | Error | When raised |
|---|---|---|
| `__enter__` | `JqassistantBinaryNotFoundError` | `jqassistant.sh` not on PATH |
| `__enter__` | `JqassistantServerError` | embedded Neo4j fails to start within 30s |
| `scan_module` | (none — failures recorded on `ScanResult.succeeded`) | per-module compile / scan failure |
| `query` | `JqassistantQueryError` | Cypher syntax error or runtime error |
| `query` | (warning, not error) | malformed query result row — logged and skipped |
| `__exit__` | (none — best-effort cleanup) | server fails to stop cleanly |

## Test obligations

**Unit tests** (in `tests/unit/test_jqassistant.py`):
- `JqassistantSession` lifecycle: `__enter__` allocates a port and starts the server; `__exit__` stops it cleanly.
- Binary-not-found error path: monkeypatch `subprocess.run` to raise `FileNotFoundError`, assert `JqassistantBinaryNotFoundError`.
- Server-start-failure error path.
- `scan_module` returns a `ScanResult` with the right counts and `succeeded=True` for a known fixture.
- `scan_module` returns `succeeded=False` with an error message when given a non-existent classes directory.

**Integration test** (in `tests/integration/test_multimodule_fixture.py`):
- A real jQAssistant binary at `~/tools/jqassistant` is required (the test skips with a clear message if not). Runs `JqassistantSession` against the multimodule-fixture's compiled classes (after `mvn compile` in the fixture). Asserts the queries return non-empty results for known fixture classes (`GreetingController`, `GreetingService`, `GreetingRepository`, `Greeting`).

This integration test is the "spike" referenced in build prompt §12 step 2; it validates the embedded-server-mode decision against real jQAssistant.
