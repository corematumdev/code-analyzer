# Data Model — code-analyzer MVP

**Feature**: 001-mvp-pipeline | **Date**: 2026-04-30 | **Plan**: [plan.md](./plan.md)

This document specifies the data model for the analyzer in narrative form, anchored to `code-analyzer-build-prompt.md` §5 with cross-references to spec functional requirements and constitutional principles. All models are **Pydantic v2** with `model_config = ConfigDict(frozen=True)` to enforce immutability after construction.

The data model is partitioned into four layers per Constitution Hard Gate I:

1. **Structural graph** (Neo4j or JGF) — modules, packages, classes, methods, fields, plus typed edges. Carries only structural information and reference hashes; never embeds source / spec / summary / Markdown content.
2. **`SourceStore`** (filesystem, content-addressed) — Java source files keyed by SHA-256 of file content.
3. **`SpecStore`** (filesystem, content-addressed) — `MethodSpec` objects keyed by SHA-256 of method-source-text bytes.
4. **`SummaryStore`** (filesystem, content-addressed) — class / package / subsystem summaries keyed by recursive hashes of their inputs.

Markdown synthesis output is written to `output/docs/` and is regenerated on each synthesize run from the cached intermediate summaries; it is not part of the data model.

---

## 1. Graph nodes

### 1.1 `ModuleNode`

Represents a Maven module in the reactor.

| Field | Type | Source / Notes |
|---|---|---|
| `id` | `str` | Maven coordinate `groupId:artifactId:version`; primary key |
| `group_id` | `str` | from POM |
| `artifact_id` | `str` | from POM |
| `version` | `str` | from POM (effective, after `mvn help:effective-pom`) |
| `packaging` | `str` | `"jar"`, `"pom"`, `"war"`. `"pom"` modules are aggregators — synthesis skips them per FR-018 |
| `relative_path` | `str` | path from project root |
| `artifact` | `str` | denormalized = `id`, used for query convenience |
| `java_version` | `str \| None` | `"17"`, `"21"`, or `None` if unparseable; surfaces version warning per FR-001 / G-2 |
| `spring_boot_version` | `str \| None` | parsed from `<parent>` or `<dependency>` (`spring-boot-starter-parent`) |

### 1.2 `PackageNode`

Represents a Java package within a module.

| Field | Type | Source / Notes |
|---|---|---|
| `id` | `str` | FQN; primary key |
| `fqn` | `str` | same as `id`, denormalized |
| `artifact` | `str` | owning module's coordinate |

### 1.3 `ClassNode`

Represents a Java class or interface.

| Field | Type | Source / Notes |
|---|---|---|
| `id` | `str` | FQN; primary key |
| `fqn` | `str` | same as `id`, denormalized |
| `simple_name` | `str` | last segment of FQN |
| `package` | `str` | FQN of containing package |
| `artifact` | `str` | owning module's coordinate |
| `stereotype` | `str \| None` | `"controller"`, `"service"`, `"repository"`, `"component"`, `"configuration"`, `"entity"`, `"value_object"`, or `None`; computed from annotations (build prompt §8.2) |
| `annotations` | `list[Annotation]` | structural metadata, not text |
| `is_abstract` | `bool` |  |
| `is_interface` | `bool` |  |
| `extends` | `str \| None` | FQN of superclass (None for `Object` or interfaces) |
| `implements` | `list[str]` | FQNs of interfaces |
| `source_file` | `str` | module-relative path to `.java` file (always under `src/main/java` per G-1) |
| `source_hash` | `str` | SHA-256 of file content; reference into `SourceStore` |

### 1.4 `MethodNode`

Represents a method (including constructors).

| Field | Type | Source / Notes |
|---|---|---|
| `id` | `str` | FQN-with-signature; primary key (e.g., `com.example.Foo.bar(int,String):void`) |
| `fqn` | `str` | FQN without signature, for human readability |
| `simple_name` | `str` | method name |
| `class_fqn` | `str` | owning class |
| `artifact` | `str` | owning module's coordinate |
| `visibility` | `str` | `"public"`, `"protected"`, `"private"`, `"package"` |
| `is_static` | `bool` |  |
| `is_abstract` | `bool` |  |
| `parameters` | `list[Parameter]` | name + type + annotations per parameter |
| `return_type` | `str` | type name (could be FQN or short name depending on context) |
| `annotations` | `list[Annotation]` |  |
| `request_mapping` | `RequestMapping \| None` | populated for REST endpoints (`@GetMapping`, `@PostMapping`, etc.) |
| `source_start_line` | `int` | 1-indexed; re-extracted on every scan (build prompt §5.6 — not cached across scans) |
| `source_end_line` | `int` | 1-indexed |
| `is_generated` | `bool` | set by `scanner/generated_detector.py` per FR-003 |
| `generated_by` | `str \| None` | `"lombok"`, `"mapstruct"`, `"jpa_metamodel"`, `"annotated_generated"`, `"unknown_synthetic"`, or `None` |
| `is_trivial` | `bool` | set by `scanner/trivial_detector.py` per FR-036 (in MVP — see plan Complexity Tracking C-1) |
| `trivial_reason` | `str \| None` | `"a"` (empty body), `"b"` (field accessor), `"c"` (delegate), `"d"` (return constant), `"e"` (constructor), or `None` |
| `spec_hash` | `str \| None` | reference into `SpecStore`; `None` until enriched |
| `audit_status` | `str \| None` | `"passed"`, `"failed"`, or `None` (not audited) |

**Excluded from MethodNode (Hard Gate I):** `source_text`, `method_spec`, `summary_text`, `markdown`. None of these belong on the node; they live in their respective content stores.

### 1.5 `FieldNode`

Represents a class field.

| Field | Type | Source / Notes |
|---|---|---|
| `id` | `str` | FQN of the field |
| `fqn` | `str` |  |
| `simple_name` | `str` |  |
| `class_fqn` | `str` | owning class |
| `artifact` | `str` |  |
| `type` | `str` | type name |
| `annotations` | `list[Annotation]` |  |
| `visibility` | `str` |  |
| `is_static` | `bool` |  |
| `is_final` | `bool` |  |

### 1.6 Value objects

#### `Annotation`

| Field | Type | Notes |
|---|---|---|
| `fqn` | `str` | annotation type FQN, e.g., `"org.springframework.web.bind.annotation.GetMapping"` |
| `attributes` | `dict[str, str]` | attribute name → string-encoded value |

#### `Parameter`

| Field | Type | Notes |
|---|---|---|
| `name` | `str` |  |
| `type` | `str` |  |
| `annotations` | `list[Annotation]` |  |

#### `RequestMapping`

| Field | Type | Notes |
|---|---|---|
| `method` | `str` | `"GET"`, `"POST"`, `"PUT"`, `"DELETE"`, `"PATCH"` |
| `path` | `str` | path pattern (Spring's path expression, e.g., `/users/{id}`) |

---

## 2. Graph edges

Edges are simple typed records:

```python
class Edge:
    source: str                    # source node id
    target: str                    # target node id
    kind: str                      # see edge kinds below
    attributes: dict[str, str]     # optional metadata
```

The seven edge kinds and their permissible source/target pairs:

| Kind | Source kind | Target kind | Meaning |
|---|---|---|---|
| `CONTAINS` | `Module` | `Package` | module contains package |
| `CONTAINS` | `Package` | `Class` | package contains class |
| `CONTAINS` | `Class` | `Method` | class declares method |
| `CONTAINS` | `Class` | `Field` | class declares field |
| `DEPENDS_ON` | `Module` | `Module` | Maven dependency (sibling module dependency) |
| `EXTENDS` | `Class` | `Class` | inheritance |
| `IMPLEMENTS` | `Class` | `Class` | interface implementation (target is the interface class) |
| `INVOKES` | `Method` | `Method` | method invocation |
| `ACCESSES` | `Method` | `Field` | field read or write (`attributes["access_type"] = "read" \| "write"`) |
| `INJECTS` | `Field` | `Class` | dependency-injection target (field has `@Autowired` or constructor-injection target) |

Cross-module relationships (`DEPENDS_ON`, plus `INVOKES` / `ACCESSES` / `EXTENDS` / `IMPLEMENTS` whose source and target live in different modules) are first-class — the synthesizer queries them to populate the "Inter-module dependencies" and "Cross-module method calls" sections of module documents per build prompt §11.3.

---

## 3. `MethodSpec` — the enrichment output

The structured per-method specification produced by enrichment. Stored in `SpecStore`, keyed by `spec_hash`.

### 3.1 Confidence

```python
class FieldConfidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
```

### 3.2 `GradedField[T]`

Generic wrapper for any spec field that carries graded confidence:

```python
class GradedField(Generic[T]):
    value: T
    confidence: FieldConfidence
    rationale: str | None      # one-sentence justification for the confidence assignment, optional
```

Per Constitution Principle III, every content field in `MethodSpec` is wrapped in `GradedField`. This is not optional.

### 3.3 `MethodSpec`

```python
class MethodSpec:
    method_fqn: str
    purpose: GradedField[str]                          # one or two sentences
    inputs: list[GradedField[InputDescription]]
    outputs: GradedField[OutputDescription]
    side_effects: list[GradedField[str]]
    exceptions: list[GradedField[ExceptionDescription]]
    business_logic_summary: GradedField[str]           # one paragraph
    flags: list[str]                                   # "cross-module", "trivial", "generated", etc.

    # Metadata (Constitution Principle V — Reproducibility)
    spec_hash: str                                     # SHA-256 of method source bytes
    model: str                                         # e.g., "claude-sonnet-4-5"
    prompt_version: str                                # versioned prompt template id
    generated_at: datetime
    audit_status: str | None                           # "passed", "failed", None
    audit_rationale: str | None                        # populated if audit failed
```

### 3.4 Two non-obvious properties of `spec_hash`

Both are essential to correctness and are reflected in the `SpecStore` contract (`contracts/content-stores.md`).

**Property A: Method line ranges are not cached across scans.**

The scanner re-extracts each method's `source_start_line` and `source_end_line` from the current source file on every `scan` run. When a file is edited above an unchanged method, the method's line range shifts but its source bytes are unchanged. The `spec_hash` (SHA-256 of method source bytes) is therefore unchanged, and the `SpecStore` lookup hits without an LLM call.

If line ranges were cached, an edit above the method would shift the method's stored range without changing the cache key, and a subsequent re-scan would extract bytes from the wrong range — producing a hash mismatch and a needless LLM call. Re-extracting line ranges from current source is the correct behavior; caching them is a footgun.

**Property B: Two methods with byte-identical source share a single `MethodSpec`.**

If two distinct methods (different FQNs) have byte-identical source text, they produce the same `spec_hash` and share storage in `SpecStore`. The shared spec's `method_fqn` field records one of the two FQNs (whichever was processed first); consumers who need the FQN of a specific method use the graph node's `id` / `fqn` field, not the spec.

This is rare but real (boilerplate methods that escape the trivial detector, identical CRUD methods across modules). Sharing is correct because the specs would be identical anyway. The build prompt §5.6 calls this out explicitly.

### 3.5 `spec_hash` is not what some intuitions suggest

For clarity, `spec_hash` is **not**:

- **The file's `source_hash`** — too coarse; every method in a file would share the same hash.
- **A derived combination `hash(source_hash + line_range)`** — brittle when line ranges shift due to edits elsewhere in the file.
- **The hash of the method's signature** — semantically unrelated to source content.

`spec_hash` is `SHA-256(method_source_bytes)`, where `method_source_bytes` is the slice of the file at lines `[source_start_line, source_end_line]` inclusive, byte-faithful to the file's current encoding (UTF-8 for compliant Java sources).

### 3.6 Subordinate types

```python
class InputDescription:
    name: str
    type: str
    role: str                  # one-line description of what this parameter does

class OutputDescription:
    type: str
    role: str                  # what the return value represents

class ExceptionDescription:
    type: str                  # exception class FQN
    when: str                  # one-sentence trigger
```

---

## 4. `SourceStore` data shape

`SourceStore` is filesystem-backed under `output/source/`. Files are stored as raw bytes, keyed by SHA-256 of file content.

**Layout.** `output/source/<first-2-hex-chars>/<full-hash>.java`

**Operations** (per `contracts/content-stores.md`):

- `put_file(path: Path) -> str` — read file, compute SHA-256, write to storage if absent. Idempotent. Returns hash.
- `get_file(source_hash: str) -> str` — return full content, raise `KeyError` if absent.
- `get_method_source(source_hash: str, start_line: int, end_line: int) -> str` — return the slice between `start_line` and `end_line` inclusive (1-indexed). This is the function whose output is the input to `SHA-256` for `spec_hash`.
- `has(source_hash: str) -> bool` — existence check.

**Why content-addressed.** Multiple `ClassNode`s can reference the same file (rare in Java but possible — multiple top-level classes in one file). Content addressing means the file is stored once. More importantly, re-scans of unchanged files don't write anything new; the hash matches the existing entry and `put_file` is a no-op.

---

## 5. Summary data shapes (in `SummaryStore`)

### 5.1 `ClassSummary`

```python
class ClassSummary:
    class_fqn: str
    summary_text: str              # narrative summary of the class (Markdown body)
    public_methods: list[str]      # FQNs of public methods, drawn from class membership
    dependencies: list[str]        # FQNs of classes this class depends on
    confidence: FieldConfidence    # rolled up from constituent method specs (modal-with-low-floor)
    inputs_hash: str               # see §6 Hashing definitions
    model: str
    prompt_version: str
    generated_at: datetime
```

### 5.2 `PackageSummary`

```python
class PackageSummary:
    package_fqn: str
    summary_text: str
    classes: list[str]             # FQNs of classes in this package
    confidence: FieldConfidence    # rolled up from constituent class summaries
    inputs_hash: str
    model: str
    prompt_version: str
    generated_at: datetime
```

### 5.3 `SubsystemSummary`

```python
class SubsystemSummary:
    subsystem_id: str              # synthesized identifier (the prefix from naming-prefix clustering)
    summary_text: str
    modules: list[str]             # module coordinates in this subsystem
    confidence: FieldConfidence    # rolled up from constituent module fingerprints
    inputs_hash: str
    model: str
    prompt_version: str
    generated_at: datetime
```

### 5.4 `SummaryStore` operations

```python
class SummaryStore(Protocol):
    def put_class(self, inputs_hash: str, summary: ClassSummary) -> str: ...
    def put_package(self, inputs_hash: str, summary: PackageSummary) -> str: ...
    def put_subsystem(self, inputs_hash: str, summary: SubsystemSummary) -> str: ...

    def get_class(self, inputs_hash: str) -> ClassSummary: ...
    def get_package(self, inputs_hash: str) -> PackageSummary: ...
    def get_subsystem(self, inputs_hash: str) -> SubsystemSummary: ...

    def has_class(self, inputs_hash: str) -> bool: ...
    def has_package(self, inputs_hash: str) -> bool: ...
    def has_subsystem(self, inputs_hash: str) -> bool: ...
```

**Layout.** `output/summaries/{class,package,subsystem}/<full-hash>.json`

`put_*` operations are idempotent: storing the same summary at the same hash twice writes the file once.

---

## 6. Hashing definitions (Hard Gate IV)

Three hash families, with precise definitions per build prompt §5.5–§5.7:

### 6.1 `source_hash` (file-content addressing)

```
source_hash = SHA-256(file_bytes)
```

where `file_bytes` is the full content of a `.java` file. Identical files produce identical hashes; the `SourceStore` deduplicates automatically.

### 6.2 `spec_hash` (method-source addressing)

```
spec_hash = SHA-256(SourceStore.get_method_source(class.source_hash, method.source_start_line, method.source_end_line))
```

Properties A and B from §3.4 / §3.5 follow from this definition.

### 6.3 `inputs_hash` (recursive summary addressing)

For class summaries:

```
inputs_hash(class) = SHA-256(
    sorted(constituent method spec_hashes, key=str)
    || class.fqn
    || class.stereotype
    || sorted(annotation FQNs)
    || class.extends
    || sorted(class.implements)
)
```

For package summaries:

```
inputs_hash(package) = SHA-256(
    sorted(constituent class inputs_hashes)
    || package.fqn
)
```

For subsystem summaries:

```
inputs_hash(subsystem) = SHA-256(
    sorted(module coordinates and their structural fingerprints)
    || subsystem.id
)
```

The recursive definition gives **incremental invalidation up the hierarchy**: a method-source change invalidates that method's `spec_hash`, which invalidates the containing class's `inputs_hash`, which invalidates the containing package's `inputs_hash` (if package level is active), which invalidates the containing subsystem's `inputs_hash` (if subsystem level is active). Levels not affected by the change are reused from `SummaryStore` without LLM calls. This is the mechanism that satisfies FR-012 and FR-020.

The `||` operator denotes byte concatenation with a separator that cannot appear in any operand (e.g., `0x00`).

---

## 7. Confidence rollup — modal-with-low-floor (Constitution Principle III)

The rollup is a pure function `rollup_confidence(inputs: list[FieldConfidence]) -> FieldConfidence`:

1. If the inputs list is empty, raise `ValueError("cannot roll up empty input list")`.
2. Count inputs by confidence: `n_high`, `n_medium`, `n_low`, `n_total`.
3. If `n_low / n_total > 0.20`, return `LOW` (the "low floor" rule).
4. Otherwise, find the mode (most common confidence among the inputs).
5. If a single mode exists, return it.
6. If `HIGH` and `MEDIUM` are tied, return `MEDIUM` (conservative tie-break).
7. (Ties involving `LOW` are not possible because step 3 short-circuits when `LOW > 20%`.)

### Worked examples

| Input distribution | LOW % | Mode | Result | Reason |
|---|---|---|---|---|
| 7 H, 2 M, 1 L (10 total) | 10% | HIGH | HIGH | Mode |
| 5 H, 2 M, 3 L (10 total) | 30% | HIGH | LOW | Low floor short-circuits |
| 3 H, 3 M, 0 L (6 total) | 0% | HIGH/MEDIUM tie | MEDIUM | Conservative tie-break |
| 1 H, 0 M, 0 L (1 total) | 0% | HIGH | HIGH | Single input |
| 4 H, 4 M, 2 L (10 total) | 20% | HIGH/MEDIUM tie | MEDIUM | LOW exactly 20% (not above), tie-break applies |
| 0 H, 5 M, 1 L (6 total) | 17% | MEDIUM | MEDIUM | Mode |
| 0 H, 0 M, 3 L (3 total) | 100% | LOW | LOW | Low floor (also mode) |

The rule is deterministic; tests in `tests/unit/test_confidence_rollup.py` verify all seven examples plus boundary conditions.

The rolled-up confidence flows up the synthesis hierarchy:

- A method spec's `confidence` (a single `FieldConfidence` derived from the rollup of its `GradedField` confidences) → input to class summary's rollup.
- Class summary's `confidence` → input to package summary's rollup (when active).
- Package or class summaries' `confidence` → input to module document.
- Module documents' rolled-up confidence → input to subsystem summary (when active).
- Subsystem or module confidences → input to system overview.

The synthesis prompts at every level (per build prompt §11.1, §11.5) are confidence-aware: HIGH-confidence claims state as fact, MEDIUM hedges ("appears to", "based on the source"), LOW omits or notes the uncertainty ("the source is unclear about ...").

---

## 8. Validation rules

### 8.1 Invariants on `MethodNode`

- `is_generated = True` ⇒ `is_trivial = False` (a generated method is not also trivial; the cascade prefers `generated_by` for traceability).
- `is_generated = True` or `is_trivial = True` ⇒ `spec_hash = None` and `audit_status = None` (these methods are skipped by the enricher; the enricher never sets `spec_hash` on them).
- `audit_status ∈ {None, "passed", "failed"}` (no other values).
- `visibility ∈ {"public", "protected", "private", "package"}`.

### 8.2 Invariants on `ClassNode`

- `is_interface = True` ⇒ `is_abstract = True` and `extends is None`.
- `source_file` always under `src/main/java` (G-1 enforcement).

### 8.3 Invariants on `MethodSpec`

- `confidence` of any `GradedField` ∈ `{HIGH, MEDIUM, LOW}`.
- `spec_hash` is non-empty 64-char hex string.
- `model` matches a known Anthropic model identifier (validation deferred to runtime via the LLMClient's known-models list).
- `audit_status` and `audit_rationale` are coupled: `audit_status = "failed"` ⇒ `audit_rationale is not None` (the auditor records the reason).

### 8.4 Invariants on summary types

- `inputs_hash` is non-empty 64-char hex string.
- `confidence` is the result of `rollup_confidence(...)` over the constituent inputs; the summary stores the result, but the rollup is computed deterministically.

---

## 9. State transitions

The data model has minimal state — most objects are immutable Pydantic models. Two state transitions matter:

### 9.1 `MethodNode.spec_hash` transition

```
None  ──[enricher.enrich(method)]──>  <hash>
```

- Initial state: `spec_hash = None` (immediately after scan).
- Final state: `spec_hash = <hex>` (after enrichment writes the spec to `SpecStore`).
- Transitions: only `enricher.enrich()` sets `spec_hash`; nothing else.
- Method nodes with `is_generated = True` or `is_trivial = True` never transition (skipped).

### 9.2 `MethodNode.audit_status` transition

```
None ──[auditor.audit(spec)]──>  "passed" | "failed"
```

- Initial state: `audit_status = None` (immediately after enrichment).
- Audited specs receive `"passed"` or `"failed"` based on the audit LLM call.
- The standalone `audit --re-audit` command re-runs the auditor on already-audited specs (rewrites `audit_status`).

These two transitions correspond to the `update_node()` method on `GraphStore` Protocol — the only mutation operation on graph nodes after scan completes.

---

## 10. Layered storage, summarized

```
                   ┌──────────────────────────────┐
                   │  Graph (Neo4j or JGF)         │
                   │  Structural nodes + edges     │
                   │  + source_hash references     │
                   │  + spec_hash references       │
                   │  + audit_status values        │
                   └──┬─────────────┬───────────┬──┘
                      │             │           │
              ┌───────▼──┐    ┌─────▼─────┐  ┌──▼─────────────┐
              │ SourceStore│  │ SpecStore │  │ SummaryStore   │
              │ (files)    │  │ (specs)   │  │ (class/pkg/sub)│
              └────────────┘  └───────────┘  └────────────────┘
                      ▲             ▲           ▲
                      └─────────────┴───────────┘
                                    │
                            ┌───────┴────────┐
                            │  Markdown docs │
                            │  (output/docs) │
                            └────────────────┘
```

The graph carries structure plus references. The stores carry content. Markdown is generated output. Each store is content-addressed and supports cheap re-runs. The graph's size is bounded by structural complexity, not by content volume of any kind. **This is Hard Gate I, made concrete.**
