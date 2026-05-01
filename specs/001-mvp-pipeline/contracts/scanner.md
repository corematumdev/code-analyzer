# Contract: Scanner stage

**Module**: `src/code_analyzer/scanner/` | **Plan**: [../plan.md](../plan.md)
**FRs**: FR-001 (Java/Spring Boot scope), FR-002 (Structural graph), FR-003 (Generated detection), FR-006 (Scan independence), FR-018 (Aggregator passthrough), FR-033 (Edge-case visibility), FR-036 (Trivial classification)

## Purpose

The scanner stage produces a structural graph from a Java Spring Boot Maven repository: discovers the Maven reactor, compiles each module (or skips with reporting), invokes jQAssistant against each compiled module, runs Cypher queries against the accumulated jQAssistant store, translates the results into Pydantic graph nodes and edges via `scanner/translator.py`, runs generated-method detection and trivial-method detection, populates the `SourceStore` with `src/main/java` files, and writes the resulting graph to the configured `GraphStore` backend.

## Interface

```python
class Scanner:
    def __init__(
        self,
        graph_store: GraphStore,
        source_store: SourceStore,
        config: ScanConfig,
    ) -> None: ...

    def scan(self, project_path: Path, reset: bool = False) -> VerificationReport:
        """Run the full scan stage. Returns the verification report."""
```

## Sub-modules

| Module | Responsibility |
|---|---|
| `scanner/maven.py` | Reactor discovery, POM parsing, `mvn help:effective-pom` per module, sibling-dependency resolution. Single integration point for `mvn`. |
| `scanner/compile.py` | Invokes `mvn compile` per module. Records compile failures for the verification report. |
| `scanner/jqassistant.py` | Single integration point for jQAssistant (see `contracts/jqassistant.md`). |
| `scanner/cypher_queries.py` | Constants for the five Cypher queries from build prompt §8.4. |
| `scanner/translator.py` | jQAssistant query results → Pydantic `ModuleNode`, `PackageNode`, `ClassNode`, `MethodNode`, `FieldNode` and `Edge` instances. Recognizes Spring stereotypes from annotations. |
| `scanner/source_loader.py` | Walks `src/main/java` per module, calls `source_store.put_file(...)` per file, records `source_hash` on the corresponding `ClassNode`. **Skips `src/test/java` silently per G-1.** |
| `scanner/generated_detector.py` | Per-method classification per the four-signal cascade (see below). |
| `scanner/trivial_detector.py` | Per-method classification per FR-036. Five structural shapes (see research.md §6). |

## Semantics

### Scan workflow (orchestrated by `Scanner.scan`)

1. **Reactor discovery.** `scanner/maven.py` parses the project's parent `pom.xml`. Recursively descends into `<modules>` to discover all child modules. Runs `mvn help:effective-pom -pl <module>` per module to resolve property substitution (research.md §4). Builds the `ModuleNode` graph entries. Detects target Java version and Spring Boot version from POMs; emits warning on unsupported versions per G-2.

2. **Compile.** `scanner/compile.py` invokes `mvn compile` per module. Compile failures are recorded; the failed module is skipped from subsequent steps but other modules continue (Constitution Principle X — surface failure, don't abort run).

3. **jQAssistant scan.** Open a `JqassistantSession` (per `contracts/jqassistant.md`). For each successfully-compiled module, invoke `session.scan_module(module, classes_dir)`. The session's embedded Neo4j accumulates facts across all modules.

4. **Cypher queries.** Once all modules are scanned, run the five Cypher queries from `scanner/cypher_queries.py` against the accumulated session. Pass results to the translator.

5. **Translation.** `scanner/translator.py` produces typed Pydantic instances. Stereotype recognition: a class with `@org.springframework.stereotype.Controller` (or `@RestController`) → `stereotype = "controller"`; `@Service` → `"service"`; `@Repository` → `"repository"`; `@Component` → `"component"`; `@Configuration` → `"configuration"`; `@Entity` → `"entity"`. RequestMapping parsing: extract `@GetMapping`/`@PostMapping`/etc. attributes from annotation values into `MethodNode.request_mapping`.

6. **Source loading.** `scanner/source_loader.py` walks each module's `src/main/java` directory (and **only** `src/main/java` — `src/test/java` is skipped silently per G-1). For each `.java` file, computes `source_hash`, calls `source_store.put_file(path)`, and updates the matching `ClassNode.source_hash`. Files with non-UTF-8 encodings raise an error and are listed in the verification report.

7. **Generated-method detection.** `scanner/generated_detector.py` runs the priority cascade against each method (see below).

8. **Trivial-method detection.** `scanner/trivial_detector.py` runs the five-shape detector against each non-generated method (see research.md §6).

9. **Graph write.** All Pydantic instances are written to the configured `GraphStore` backend via `graph_store.write_node(...)` / `write_edge(...)`. `graph_store.commit()` finalizes.

10. **Verification report.** Written to `output/reports/scan-<ISO>.md` per FR-033 / build prompt §6.10.

### Generated-method detection cascade (per build prompt appendix)

`scanner/generated_detector.py` exposes:

```python
def classify_method(
    class_node: ClassNode,
    method_node: MethodNode,
    method_annotations: list[Annotation],
) -> tuple[bool, str | None]:
    """Returns (is_generated, generated_by). Applies signals in priority order:

    1. @Generated annotation — strongest signal. Annotation FQNs:
       javax.annotation.processing.Generated,
       javax.annotation.Generated,
       jakarta.annotation.Generated.
       Returns (True, annotation.attributes['value'] or 'annotated_generated').

    2. Lombok signal — class has @Data / @Value / @Getter / @Setter /
       @AllArgsConstructor / @NoArgsConstructor / @RequiredArgsConstructor /
       @Builder / @SuperBuilder, AND method matches a Lombok pattern
       (get<Field>, is<Field>, set<Field>, constructor with field-arity match,
       builder method, equals/hashCode/toString).
       Returns (True, 'lombok').

    3. JPA metamodel — class name ends with '_' AND class has
       @StaticMetamodel.
       Returns (True, 'jpa_metamodel') for the class and all methods.

    4. Synthetic flag fallback — jQAssistant reports the method's
       synthetic=true and none of the above signals fired.
       Returns (True, 'unknown_synthetic').

    5. No match — returns (False, None). Treat as user-written.
    """
```

**Bias toward "user-written when uncertain"** (build prompt appendix): misclassifying generated → user is a small annoyance (LLM produces a useless spec for a getter); misclassifying user → generated is a real bug (real business logic silently skipped). The detector errs on the side of `(False, None)` when in doubt — for example, a getter-shaped method on a class without Lombok annotations is left as user-written rather than guessed as generated.

### Trivial-method detection (per FR-036)

`scanner/trivial_detector.py` exposes:

```python
def classify_method(
    class_node: ClassNode,
    method_node: MethodNode,
    source_store: SourceStore,
) -> tuple[bool, str | None]:
    """Returns (is_trivial, trivial_reason). Five structural shapes per FR-036:

    a. empty body
    b. single-statement field accessor (getter or setter)
    c. single-statement delegate (forwards args unchanged)
    d. single-statement return-of-constant
    e. constructor with only field assignments and/or super() call

    Implementation per research.md §6 — source-bytes inspection plus
    regex matching anchored on actual class fields. Bias toward
    'non-trivial when uncertain' (mirrors generated detector's bias).
    """
```

Skipped if `method_node.is_generated` is already True (the cascade prefers `generated_by` for traceability per data-model.md §8.1).

### LLM independence (FR-006)

The scanner makes no LLM calls. It does not import `llm/client.py`. Scanning a project with `ANTHROPIC_API_KEY` unset works without warning.

### `src/main/java` filter (G-1)

`scanner/source_loader.py` and `scanner/maven.py` honor the filter. `src/test/java` directories under any module are skipped silently — not flagged as edge cases. The verification report does NOT mention them (their absence is by design, not by error).

### Aggregator modules (FR-018)

`ModuleNode` instances with `packaging == "pom"` are kept in the graph (so dependencies and inheritance work) but are skipped by the synthesizer. The scanner does NOT compile them with `mvn compile` (Maven aggregators have no source code to compile); jQAssistant is not invoked against them.

## Error contract

| Condition | Behavior |
|---|---|
| Project path doesn't exist | `ProjectNotFoundError` immediately |
| Project's parent POM missing | `MavenStructureError` |
| `mvn` not on PATH | `MavenBinaryNotFoundError` |
| `mvn compile` fails on a module | Logged with full output; module skipped; included in verification report. Other modules continue. |
| jQAssistant binary not on PATH | `JqassistantBinaryNotFoundError` (see `contracts/jqassistant.md`) |
| jQAssistant scan failure on a module | Recorded; module skipped; included in verification report. Other modules continue. |
| Cypher query returns malformed row | Logged with full context as `error.scan.cypher_query`; row skipped; included in verification report Findings section. |
| Source file with non-UTF-8 encoding | Logged; class's `source_hash` left as the file's raw-bytes hash; spec extraction may fail later. Included in verification report. |
| Class FQN in jQAssistant doesn't match a discovered module's package | Logged; class skipped from graph (orphaned); included in verification report. |

No bare `except`. Every caught exception either re-raises (for setup failures), logs and flags (for per-module failures), or is justified by an explicit comment.

## Test obligations

**Unit tests**:
- `tests/unit/test_translator.py` — given fake jQAssistant query results, assert correct Pydantic models produced. Covers stereotype recognition, RequestMapping parsing, edge construction.
- `tests/unit/test_generated_detector.py` — table-driven tests over the four-signal cascade. ~30 examples covering `@Generated` (3 variants), Lombok (8 patterns), JPA metamodel, synthetic, and user-written negatives.
- `tests/unit/test_trivial_detector.py` — table-driven tests over the five shapes. Each shape gets ~5 positive examples and ~5 negative examples (similar-looking non-trivial methods).

**Integration tests**:
- `tests/integration/test_multimodule_fixture.py::test_scan_multimodule_fixture` per build prompt §7.3:
  - 3 ModuleNodes (parent, domain, web).
  - parent has `packaging="pom"`; domain and web are `"jar"`.
  - web → domain `DEPENDS_ON` edge exists.
  - GreetingController has stereotype `"controller"`; GreetingService `"service"`; GreetingRepository `"repository"`.
  - Greeting's @Data-generated methods (getter/setter/equals/hashCode/toString) are marked `is_generated=True, generated_by="lombok"`.
  - Cross-module INVOKES edges: `web.GreetingController → web.GreetingService → domain.GreetingRepository`.
  - Source files written to SourceStore; hashes recorded on ClassNodes.
  - No nodes for files under `src/test/java` (G-1 verification — fixture has none, but the test asserts the absence as defense in depth).

- `tests/integration/test_user_project.py::test_scan_user_project` (gated on `CODE_ANALYZER_TEST_PROJECT`):
  - At least one ModuleNode.
  - At least one CONTROLLER, one SERVICE, one REPOSITORY stereotype.
  - At least one method marked `is_generated=True` (Lombok use is assumed in the fixture project).
  - SourceStore populated.
  - The verification report exists at `output/reports/scan-*.md` and contains the expected sections.

## Verification report (FR-033, build prompt §6.10)

Written to `output/reports/scan-<ISO>.md`. Sections:

1. **Summary.** Total modules discovered, total classes, total methods, total edges by kind, source files written.
2. **Per-module breakdown.** For each module: coordinate, packaging, classes count (with stereotype breakdown), methods count, generated-method count by `generated_by`, trivial-method count by `trivial_reason`.
3. **Compile failures.** Modules that failed `mvn compile`, with the failure reason.
4. **Findings.** Edge cases produced incomplete data: methods with missing line ranges, malformed Cypher results, non-UTF-8 source files, orphaned classes. Each finding lists the affected entity and what was skipped.
5. **Java/Spring Boot version warnings.** Modules whose target Java version is outside 17/21 or Spring Boot version is outside 2.7+/3.x (G-2).

The report is Markdown so it's both human- and AI-readable.
