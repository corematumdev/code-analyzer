# Contract: `SourceStore`, `SpecStore`, `SummaryStore` (content-addressed stores)

**Modules**: `src/code_analyzer/graph/source_store.py`, `spec_store.py`, `summary_store.py` | **Plan**: [../plan.md](../plan.md)
**Constitutional Gates**: Hard Gate I (Layered Storage), Hard Gate IV (Content Addressing for Cost Recovery)

## Purpose

Three content-addressed Protocols whose combined effect is **layered storage**: the structural graph carries only references; content lives in these stores. They exist for two reasons:

1. **Hard Gate I** — the graph never embeds content; it only references it.
2. **Hard Gate IV** — re-runs on unchanged source make zero LLM calls, granular re-enrichment after a single change regenerates only the affected dependency chain.

Each store is filesystem-backed under `output/`, content-addressed (keyed by SHA-256 of the addressed content), and idempotent on repeated `put_*`.

---

## 1. `SourceStore`

### Interface

```python
class SourceStore(Protocol):
    def put_file(self, path: Path) -> str:
        """Read the file at `path`, compute SHA-256 of its content, write
        to storage keyed by the hash. Idempotent — same content writes
        once. Returns the source_hash."""

    def get_file(self, source_hash: str) -> str:
        """Return the full content of the file at this hash. Raises
        KeyError if absent."""

    def get_method_source(
        self, source_hash: str, start_line: int, end_line: int
    ) -> str:
        """Return the slice of the file at this hash, between start_line
        and end_line inclusive (1-indexed). The bytes returned by this
        method are the input to SHA-256 for spec_hash (build prompt §5.6;
        plan data-model.md §3.4 Property A)."""

    def has(self, source_hash: str) -> bool: ...
```

### Storage layout

`output/source/<first-2-hex-chars>/<full-hash>.java`

Files are stored as raw bytes; the analyzer treats them as UTF-8 for line-extraction purposes. Files with non-UTF-8 encodings (rare in compliant Java sources) trigger a clear error per Constitution Principle X.

### Semantics

- `put_file(path)` is idempotent. The hash is computed over the file's entire byte content. If a file with the same hash already exists in storage, the operation is a no-op and returns the existing hash.
- `get_method_source(source_hash, start_line, end_line)` returns the byte-faithful slice. Line numbers are 1-indexed; `start_line == end_line` returns one line. The returned text is the input to `spec_hash` computation.
- The store does NOT cache method line ranges across scans (data-model.md §3.4 Property A). Each scan re-extracts line ranges from the current source file.

### Error contract

| Operation | Error | When raised |
|---|---|---|
| `put_file` | `FileNotFoundError` | path doesn't exist |
| `put_file` | `EncodingError` | file is not valid UTF-8 |
| `get_file` | `KeyError` | hash not in store |
| `get_method_source` | `KeyError` | hash not in store |
| `get_method_source` | `ValueError` | line range out of bounds for the file |

### Test obligations (in `tests/unit/test_source_store.py`)

- Round-trip: `put_file → get_file` returns identical content.
- Idempotency: putting the same file twice writes once.
- Method-source slicing: `get_method_source` returns the correct slice for known fixtures (1-line, multi-line, last-line-of-file).
- Two files with identical content produce the same hash and share storage.
- Boundary errors: `start_line > end_line`, `start_line < 1`, `end_line > line_count` all raise `ValueError`.

---

## 2. `SpecStore`

### Interface

```python
class SpecStore(Protocol):
    def put(self, spec_hash: str, spec: MethodSpec) -> str:
        """Store a MethodSpec keyed by spec_hash. Idempotent — storing
        the same spec at the same hash twice writes once. Returns the
        spec_hash for convenience."""

    def get(self, spec_hash: str) -> MethodSpec:
        """Retrieve a MethodSpec. Raises KeyError if absent."""

    def has(self, spec_hash: str) -> bool: ...

    def all_hashes(self) -> Iterator[str]:
        """Iterate over all stored spec_hashes. Used by the standalone
        audit command and by the verification report."""
```

### Storage layout

`output/specs/<first-2-hex-chars>/<full-hash>.json`

`MethodSpec` instances are serialized via `pydantic.model_dump_json(indent=2)`. The JSON is human-readable and loadable back via `MethodSpec.model_validate_json(...)`.

### Semantics

- `spec_hash` is defined as `SHA-256(method_source_bytes)` per data-model.md §6.2. The caller computes `spec_hash` from `SourceStore.get_method_source(...)` and passes it to `put`. The store does not recompute the hash (that would couple it to the source-extraction logic).
- Two methods with byte-identical source share a single `MethodSpec` (data-model.md §3.4 Property B). The shared spec's `method_fqn` records one such method; consumers recover the actual FQN from the graph node.
- `put` is idempotent — repeated calls with the same `(spec_hash, spec)` write once.

### Error contract

| Operation | Error | When raised |
|---|---|---|
| `put` | `ValueError` | `spec_hash` doesn't match `spec.spec_hash` (consistency check) |
| `get` | `KeyError` | hash not in store |
| `get` | `ValidationError` | stored JSON fails Pydantic re-validation (corrupt store) |

### Test obligations (in `tests/unit/test_spec_store.py`)

- Round-trip with a sample `MethodSpec`.
- Idempotency.
- Consistency check: `put(hash, spec)` raises if `hash != spec.spec_hash`.
- Two specs with identical content produce identical JSON (deterministic serialization for reproducibility).
- `all_hashes()` returns the expected set for a known store state.

---

## 3. `SummaryStore`

### Interface

```python
class SummaryStore(Protocol):
    # Write API
    def put_class(self, inputs_hash: str, summary: ClassSummary) -> str: ...
    def put_package(self, inputs_hash: str, summary: PackageSummary) -> str: ...
    def put_subsystem(self, inputs_hash: str, summary: SubsystemSummary) -> str: ...

    # Read API
    def get_class(self, inputs_hash: str) -> ClassSummary: ...
    def get_package(self, inputs_hash: str) -> PackageSummary: ...
    def get_subsystem(self, inputs_hash: str) -> SubsystemSummary: ...

    # Existence
    def has_class(self, inputs_hash: str) -> bool: ...
    def has_package(self, inputs_hash: str) -> bool: ...
    def has_subsystem(self, inputs_hash: str) -> bool: ...
```

### Storage layout

```
output/summaries/
├── class/<full-hash>.json
├── package/<full-hash>.json
└── subsystem/<full-hash>.json
```

### Semantics

- `inputs_hash` is computed by the synthesizer per the recursive definitions in data-model.md §6.3. The store does not compute it (decoupling).
- The three sub-namespaces (class / package / subsystem) prevent hash collisions between summary kinds (theoretically negligible at 64 hex chars but kept clean by namespacing).
- All `put_*` operations are idempotent.
- Confidence rollup is performed by the synthesizer using `rollup_confidence(...)` from data-model.md §7; the result is stored on the summary's `confidence` field.

### Error contract

| Operation | Error | When raised |
|---|---|---|
| `put_*` | `ValueError` | summary's required fields missing or inconsistent |
| `get_*` | `KeyError` | hash not in store |
| `get_*` | `ValidationError` | stored JSON fails re-validation |

### Test obligations (in `tests/unit/test_summary_store.py`)

- Round-trip for each summary kind.
- Idempotency.
- Sub-namespace isolation: a `ClassSummary` and a `PackageSummary` with the same `inputs_hash` (degenerate case) coexist without overwriting each other.
- Consistency: `summary.confidence` matches `rollup_confidence(constituent_confidences)`.
- Confidence rollup tests in `tests/unit/test_confidence_rollup.py` exercise the rule in isolation per data-model.md §7.

---

## 4. Cross-cutting properties

### Idempotency

All three stores are idempotent on `put_*`. This is what makes Hard Gate IV work — re-running enrichment / synthesis on unchanged inputs produces zero new LLM calls because the cache is hit.

### Filesystem layout invariants

- All store paths are under `output/` (gitignored).
- Hash sub-directories use the first 2 hex chars to distribute load across directories (avoids one directory with 100k entries on large projects).
- File extensions are descriptive (`.java`, `.json`).

### No content in graph nodes

The graph's `MethodNode.spec_hash`, `ClassNode.source_hash`, and summary references on the synthesizer side are the only ways content appears in the graph. Content itself lives only in the stores. This is **Hard Gate I made concrete**.

### Test obligations spanning all three stores

**Integration test `test_idempotent_rerun`** (in `tests/integration/test_multimodule_fixture.py`):
- Runs the full pipeline (`scan + enrich + synthesize` with mocked LLM) on the fixture.
- Re-runs the same pipeline on unchanged source.
- Asserts the second run made zero new LLM calls (verified by the mock fixture's request counter).
- Asserts the produced Markdown is byte-identical between runs.
- This test simultaneously verifies Hard Gate IV (zero new LLM calls) and Strong Principle V (reproducibility via cache).

**Integration test `test_incremental_rerun`**:
- Runs the pipeline once on the fixture.
- Mutates one method's source (one byte changed).
- Re-runs.
- Asserts:
  - Exactly one fresh enrichment call (the mutated method).
  - The class summary for the mutated method's class regenerated.
  - The module document for that class's module regenerated.
  - Other class summaries, other module documents, and unaffected summaries reused from cache.
- This verifies FR-012 and FR-020 (granular re-enrichment and incremental synthesis).
