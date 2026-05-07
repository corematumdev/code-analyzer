# Tasks Explained — code-analyzer MVP (Phase 3)

> **Scope**: This file covers **Phase 3 (User Stories, T040 onward)** — the scanner,
> enricher, auditor, synthesizer, CLI commands, and integration tests.
> Phases 1 & 2 (T001–T039) are documented in `TASKS_EXPLAINED_PHASE_1_2.md`.

This document explains **every completed Phase 3 task in plain, easy-to-understand language**.
It is meant to be readable by anyone — you do not need to be a Python expert to follow it.

---

## How to read this document

Each task entry has:
- **What it is** — a one-line plain-English title
- **Why we needed it** — the problem it solved
- **What was built** — what files/code were created
- **Key idea** — the most important concept in the task

---

## Where we are now

```
Phase 3 (User Stories)  ███████░░░░░░░░░░░░░  IN PROGRESS
  Scanner               ████████████████████  COMPLETE
    Cypher queries      ████████████████████  COMPLETE  (T040)
    jQAssistant session ████████████████████  COMPLETE  (T041–T043)
    Maven / compile     ████████████████████  COMPLETE  (T044–T046)
    Translator          ████████████████████  COMPLETE  (T047–T048)
    Source loader       ████████████████████  COMPLETE  (T049–T050)
    Detectors           ████████████████████  COMPLETE  (T051–T054)
    Scanner orchestrator████████████████████  COMPLETE  (T055)
    Scan CLI command    ████████████████████  COMPLETE  (T056–T058)
    Integration tests   ████████████████████  COMPLETE
      test_scan_fixture ████████████████████  COMPLETE  (T059)
      test_parity       ████████████████████  COMPLETE  (T060)
      test_no_content   ████████████████████  COMPLETE  (T061)
      test_round_trip   ████████████████████  COMPLETE  (T062)
      test_no_llm_key   ████████████████████  COMPLETE  (T063)
  Enricher              ░░░░░░░░░░░░░░░░░░░░  PENDING
  Auditor               ░░░░░░░░░░░░░░░░░░░░  PENDING
  Synthesizer           ░░░░░░░░░░░░░░░░░░░░  PENDING
  CLI commands          ░░░░░░░░░░░░░░░░░░░░  PENDING
```

**Test count after T040–T063:** 572 passed, 70 skipped (+ 5 integration tests, auto-skipped without jQAssistant/Maven; T060 additionally requires Neo4j)

---

## T040 — Cypher query constants (`cypher_queries.py`)

**What it is**: `src/code_analyzer/scanner/cypher_queries.py` — a file containing
six database query strings that the tool uses to ask jQAssistant "tell me
everything you know about this Java code".

**Why we needed it**: After jQAssistant scans Java bytecode, all the facts about
classes, methods, annotations, and relationships live inside an embedded Neo4j
database. To extract those facts into our own Python objects, we need to
"ask" the database via Cypher queries (Neo4j's query language, similar to SQL).
Having the six queries as named constants in one place makes them easy to
maintain, version, and test.

**What was built**: Six query constants (plus `ALL_QUERIES` and `QUERY_NAMES`
helper tuples):

| Query | What it asks | Key columns returned |
|---|---|---|
| `QUERY_CLASSES_WITH_ANNOTATIONS` | "What Java types exist and what annotations do they have?" | `fqn`, `name`, `abstract`, `visibility`, `annotations` |
| `QUERY_METHODS_WITH_DETAILS` | "What methods exist, what are their line numbers, and what annotations/parameters do they have?" | `declaring_type_fqn`, `name`, `signature`, `first_line`, `last_line`, `annotations`, `parameters` |
| `QUERY_METHOD_INVOCATIONS` | "Which methods call which other methods?" | `caller_type_fqn`, `caller_name`, `callee_type_fqn`, `callee_name` |
| `QUERY_FIELD_ACCESSES` | "Which methods read or write which fields?" | `method_name`, `field_name`, `access_kind` (READS or WRITES) |
| `QUERY_INHERITANCE_AND_INTERFACES` | "Which classes extend which superclass? Which implement which interface?" | `from_fqn`, `to_fqn`, `kind` (EXTENDS or IMPLEMENTS) |
| `QUERY_ANNOTATION_ATTRIBUTE_VALUES` | "What are the values inside each annotation (e.g. `@RequestMapping(value='/api')`)" | `annotation_type_fqn`, `attribute_name`, `attribute_value` |

**Key idea**: Query 5 (inheritance + interfaces) uses `UNION ALL` to combine two
separate Cypher patterns into a single result set, with a `kind` column
(`'EXTENDS'` or `'IMPLEMENTS'`) to tell them apart. This means the translator
only needs to loop through one result set instead of two.

---

## T041 — `JqassistantSession` — the jQAssistant lifecycle manager

**What it is**: `src/code_analyzer/scanner/jqassistant.py` — a Python class
that acts as a "boss" for the entire jQAssistant scan process: it starts the
embedded database, tells jQAssistant to scan each Java module, and then lets
you run database queries.

**Why we needed it**: jQAssistant is an external Java program. We needed a
controlled way to:
1. Start the embedded Neo4j database that jQAssistant uses
2. Feed it the compiled Java bytecode from each Maven module
3. Ask it questions ("which classes exist?", "which methods call which?")
4. Shut everything down cleanly when done

Without `JqassistantSession`, every other part of the code would need to know
how to manage jQAssistant subprocesses, which would be messy and fragile.

**What was built**:

- `JqassistantSession` — a Python context manager (`with JqassistantSession(...) as s:`)
  that owns the full lifecycle
- `ScanResult` — a small data object returned by each module scan, with
  fields like `succeeded`, `error`, and `duration_ms`
- Three custom exceptions:
  - `JqassistantBinaryNotFoundError` — the `jqassistant.sh` program is not installed
  - `JqassistantServerError` — the embedded database failed to start
  - `JqassistantQueryError` — a database query had bad syntax or failed

**Key idea**: The server is started with `subprocess.Popen` (which lets it
run in the background), and each scan uses `subprocess.run` (which waits for
it to finish). At the end, `process.terminate()` shuts the server down.
The server's Bolt port is dynamically allocated — the code picks a free TCP
port automatically so it never collides with the user's own Neo4j.

**Also added**: `JqassistantConfig` to `config.py` with fields
`binary_name`, `server_start_timeout_seconds`, `scan_timeout_seconds`,
`database`.

---

## T042 — Unit tests for `JqassistantSession`

**What it is**: `tests/unit/test_jqassistant.py` — 27 unit tests that verify
every important behaviour of `JqassistantSession` without running real
jQAssistant.

**Why we needed it**: `JqassistantSession` shells out to `jqassistant.sh`
and talks to a Neo4j database. Without mocking, the tests would require
installing jQAssistant, and they'd be slow and unreliable. Mocking lets us
test all the edge cases (binary not found, server crashes, scan failure,
timeout) cheaply and deterministically.

**What was built**: 27 tests in 8 groups:

| Group | What it checks |
|---|---|
| `TestAllocateFreePort` | The port allocator gives a valid port number |
| `TestLifecycle` | `__enter__` allocates a port and keeps a driver; `__exit__` closes both |
| `TestBinaryNotFound` | Missing binary raises `JqassistantBinaryNotFoundError` with the binary name in the message |
| `TestServerStartFailure` | Server crash or timeout raises `JqassistantServerError` |
| `TestScanModule` | Happy path returns `succeeded=True`; missing directory and subprocess failures return `succeeded=False` |
| `TestQuery` | Returns a list of dicts; `CypherSyntaxError` raises `JqassistantQueryError` |
| `TestResetStore` | The `reset` subprocess is called; failure raises `JqassistantServerError` |
| `TestNotEntered` | All methods raise `RuntimeError` if called without `with` statement |

**Key idea**: A helper function `_patch_lifecycle()` sets up all the mocks in
one place. Individual tests that need different behavior (e.g. a timeout)
override just `subprocess.run` *after* calling `_patch_lifecycle()`.

---

## T043 — Integration test for `JqassistantSession` (spike)

**What it is**: `tests/integration/test_jqassistant_real.py` — 7 tests that
run `JqassistantSession` against a *real* jQAssistant binary and real compiled
Java bytecode, validating the embedded-server-mode decision end-to-end.

**Why we needed it**: The unit tests prove the Python code works. The
integration test (called a "spike" in the build prompt) proves that the
*real* jQAssistant binary responds correctly to the 2.x system-property CLI
flags the code uses. It also confirms the Cypher queries return the expected
Java classes from the fixture project.

**What was built**:

- `tests/integration/__init__.py` — package marker
- `tests/integration/conftest.py` — auto-skip logic: runs
  `jqassistant available-scopes` at collection time. If the binary is absent
  or broken, all 7 tests are skipped with a clear message instead of failing.
- `tests/integration/test_jqassistant_real.py` — 7 tests that:
  1. Verify the session starts and stops cleanly
  2. Scan the multimodule Spring Boot fixture
  3. Assert `GreetingController`, `GreetingService`, `GreetingRepository`,
     and `Greeting` appear in the class query results

The tests also skip automatically if the fixture's compiled classes
(`target/classes`) are missing — so they can be run independently of
`mvn compile`.

**Key idea**: Integration tests are **gated** with
`@pytest.mark.requires_jqassistant`. The conftest runs a smoke-test at
collection time (not at test time), so the skip is immediate and the message
tells you exactly what to fix.

---

---

## T044 — `scanner/maven.py` — Maven reactor discovery

**What it is**: `src/code_analyzer/scanner/maven.py` — the Python module
that reads your project's Maven POM files to discover which Java modules
exist and how they depend on each other.

**Why we needed it**: A multi-module Spring Boot project is made of many
Maven modules (`pom.xml` files). Before the tool can analyze Java code, it
needs to know:
- What modules exist and where they live on disk
- Which module depends on which other module
- What Java version and Spring Boot version each module targets

Without this discovery step, the rest of the pipeline has no map of the project.

**What was built**:

- `discover_reactor(project_path)` — the main function. Reads `pom.xml` files
  recursively (following `<modules>` links), then runs
  `mvn help:effective-pom` per module to resolve property placeholders like
  `${java.version}`. Returns one `ModuleNode` per discovered module.
- `discover_reactor_full(project_path)` — same but also returns the
  module-to-module `DEPENDS_ON` edges (from POM `<dependencies>`).
- `_parse_pom(pom_path)` — pure XML parser (no subprocess). Extracts groupId,
  artifactId, version, child modules, dependencies, Java version, Spring Boot
  version from a POM file. This is the testable core.
- `_walk_reactor(…)` — recursively follows `<modules>` links.
- Three exceptions: `ProjectNotFoundError`, `MavenStructureError`,
  `MavenBinaryNotFoundError`.

**Key idea**: POM files often use `${project.version}` placeholders that
are only resolved when Maven runs. The two-phase design separates:
1. **Raw POM walking** (fast, pure Python/lxml, no Maven needed) for structure
2. **`mvn help:effective-pom`** (one call per leaf module) for resolved values

The raw POM is always readable even without Maven installed; the effective POM
call only fails if `mvn` isn't on PATH.

---

## T045 — `scanner/compile.py` — Maven compile per module

**What it is**: `src/code_analyzer/scanner/compile.py` — the module that
runs `mvn compile` for each Java module in the reactor.

**Why we needed it**: jQAssistant scans **compiled bytecode** (`.class`
files), not Java source. Before jQAssistant can run, each module needs to
have its `target/classes/` directory populated by a `mvn compile` invocation.

**What was built**:

- `CompileResult` — a dataclass holding: `module`, `succeeded` (bool),
  `output` (the Maven build log), `duration_ms`
- `compile_modules(modules, project_path, *, timeout_seconds)` — iterates
  over all non-aggregator modules and runs `mvn compile` for each

**Key idea**: Compile failures do **not** raise exceptions — they return
`CompileResult(succeeded=False)`. This is Constitution Principle X ("surface
failures loudly; do not abort the run"). A single module that fails to compile
doesn't stop the rest of the analysis. The failure gets recorded in the
verification report, and other modules continue normally.

Aggregator modules (`packaging="pom"`) are silently skipped — they have no
source code to compile.

---

## T046 — Unit tests for `scanner/maven.py`

**What it is**: `tests/unit/test_maven.py` — 40 unit tests that verify
POM parsing and version detection without invoking `mvn`.

**Why we needed it**: The POM parsing logic has many edge cases (missing
groupId, version placeholders, different property key names for Java version,
Spring Boot in `<parent>` vs in `<dependencyManagement>`, missing modules,
etc.). Unit tests catch regressions cheaply.

**What was built**: 40 tests in 9 groups:

| Group | What it checks |
|---|---|
| `TestParsePomBasic` | groupId, artifactId, version, packaging, with/without XML namespace |
| `TestParsePomParentInheritance` | groupId/version inheritance from `<parent>`, `${project.version}` resolution |
| `TestParsePomModules` | `<modules>` list extraction |
| `TestJavaVersionDetection` | `java.version`, `maven.compiler.release/source`, `1.8`→`8` normalization, placeholder skipping |
| `TestSpringBootVersionDetection` | SB parent, BOM import, non-SB parent, unresolved placeholder |
| `TestParsePomDependencies` | GA pairs (groupId:artifactId) from `<dependencies>` |
| `TestWalkReactor` | Multi-module discovery, inheritance, relative paths, missing module skip |
| `TestDiscoverReactorFull` | Sibling DEPENDS_ON edges, no self-edges, external deps excluded |
| `TestDiscoverReactorErrors` | All three exception types raised correctly |

**Key idea**: Tests write temporary POM XML files to `tmp_path` using
`_write_pom()` and `_pom_xml()` helpers, then call `_parse_pom()` directly.
No subprocess is ever invoked in T046 tests. For `discover_reactor_full`
tests, `_run_effective_pom` is monkeypatched to return `None`.

---

---

## T047 — `scanner/translator.py` — jQAssistant results → Pydantic graph models

**What it is**: `src/code_analyzer/scanner/translator.py` — the data
transformation layer that converts raw Neo4j/jQAssistant rows into the typed
`ClassNode`, `MethodNode`, `FieldNode`, `PackageNode`, and `Edge` objects that
populate the graph store.

**Why we needed it**: jQAssistant returns raw dictionaries from Cypher queries.
The rest of the tool works exclusively with typed Pydantic models. The
translator is the single bridge between these two worlds — a clear separation
that keeps jQAssistant-specific knowledge out of the graph store and enricher.

**What was built**:

- `Translator(modules, class_to_artifact=None)` — class that holds module
  context for resolving which module owns each class
- `TranslationResult` — dataclass holding all produced nodes and edges
- `Translator.translate(classes_rows, methods_rows, ...)` — main entry
  point accepting 7 query result sets + optional pre-built `DEPENDS_ON` edges
- **Spring stereotype recognition**: 8 annotation FQNs mapped to 6 stereotypes
  (`controller`, `service`, `repository`, `component`, `configuration`, `entity`)
- **RequestMapping parsing**: `@GetMapping`/`@PostMapping`/`@PutMapping`/
  `@DeleteMapping`/`@PatchMapping` → `RequestMapping(method, path)`.
  Path extracted from Q7 (method annotation attributes)
- **All 7 edge kinds**: CONTAINS, DEPENDS_ON, EXTENDS, IMPLEMENTS, INVOKES,
  ACCESSES, INJECTS
- **INJECTS heuristic**: constructors of Spring-managed beans (`@Service` etc.)
  or `@Autowired` constructors → INJECTS edges to parameter types that are
  known classes in the reactor
- Extended `cypher_queries.py` with `QUERY_METHOD_ANNOTATION_ATTRIBUTES` (Q7)
  to allow path extraction from method-level HTTP mapping annotations
- `PLACEHOLDER_HASH = "0" * 64` for `ClassNode.source_hash` (filled in by
  source loader)

**Verification**:
```
ruff check src/code_analyzer/scanner/translator.py  →  All checks passed
pytest tests/unit/test_translator.py               →  44 passed
pytest (full suite)                                →  445 passed, 77 skipped
```

**Files touched**:
- `src/code_analyzer/scanner/translator.py` ← new
- `src/code_analyzer/scanner/cypher_queries.py` ← added Q7

---

## T048 — Unit tests `tests/unit/test_translator.py`

**What it is**: `tests/unit/test_translator.py` — 44 unit tests covering the
translator's complete contract: stereotype recognition, RequestMapping parsing,
and all 7 edge kinds.

**What was built**: Tests in 7 groups:

| Group | What it checks |
|---|---|
| `TestHelpers` | Package extraction, source-file path construction, return-type parsing |
| `TestClassTranslation` | ClassNode/PackageNode production, null annotation filtering, artifact assignment |
| `TestStereotypeRecognition` | All 8 stereotype annotation FQNs → 6 stereotype values, unknown annotation → None |
| `TestRequestMappingParsing` | All 5 HTTP methods; path from Q7 `value`/`path` attr; `@RequestMapping` method attr; missing method attr → None |
| `TestEdgeConstruction` | All 7 edge kinds: CONTAINS (3 variants), DEPENDS_ON pass-through, EXTENDS, IMPLEMENTS, INVOKES, ACCESSES, INJECTS (service constructor + @Autowired constructor + no-managed-class negative + self-injects negative) |
| `TestMethodTranslation` | Line numbers, parameters, visibility fallback, duplicate-row deduplication |
| `TestFieldTranslation` | FieldNode from access rows, duplicate deduplication |

**Verification**:
```
pytest tests/unit/test_translator.py -v  →  44 passed, 0 warnings
pytest (full suite)                      →  445 passed, 77 skipped
```

**Files touched**:
- `tests/unit/test_translator.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T047, T048 marked `[x]`

---

---

## T049 — `scanner/source_loader.py` — Java source file loader

**What it is**: `src/code_analyzer/scanner/source_loader.py` — walks each
Maven module's `src/main/java` directory and stores every `.java` file into
the `SourceStore`, returning a mapping from class FQN to source hash.

**Why we needed it**: The `SourceStore` holds the actual Java source text
(keyed by SHA-256 hash). The scanner needs to populate it so the enricher can
later extract method source bytes and the synthesizer can reference source
files. Each `ClassNode.source_hash` needs to be updated from the translator's
placeholder (`"0" * 64`) to the real hash.

**What was built**:

- `SourceLoadResult` — dataclass with `class_source_hashes: dict[str, str]`
  (FQN → hash) and `encoding_errors: list[tuple[str, str]]` (path, message)
- `load_module_sources(module, project_path, source_store) -> SourceLoadResult`
  — the main function. Walks `{project_path}/{module.relative_path}/src/main/java`
  using `rglob("*.java")`. Returns empty result for aggregator modules.
- `_path_to_fqn(java_file, src_main_java_root) -> str` — derives the class FQN
  from a file path by stripping the root prefix and `.java` extension, joining
  remaining path parts with dots.

**Key design decisions**:

- **G-1 filter is structural**: the walker starts at `src/main/java`. Since
  `src/test/java` is a sibling directory, it is never visited — no filtering
  logic needed. This means test sources cannot accidentally appear.
- **Encoding errors are recorded, not raised**: `EncodingError` from
  `source_store.put_file()` is caught per Constitution Principle X. The bad
  file is excluded from the hash map; processing continues for all other files.
- **Aggregator passthrough**: `packaging="pom"` modules return immediately
  with an empty result — no directory walk, no `put_file` calls.

**Verification**:
```
ruff check src/code_analyzer/scanner/source_loader.py  →  All checks passed
pytest tests/unit/test_source_loader.py -v             →  21 passed
pytest (full suite)                                    →  466 passed, 77 skipped
```

**Files touched**:
- `src/code_analyzer/scanner/source_loader.py` ← new

---

## T050 — Unit tests `tests/unit/test_source_loader.py`

**What it is**: `tests/unit/test_source_loader.py` — 21 unit tests covering
the source loader's complete contract.

**What was built**: Tests in 7 groups:

| Group | What it checks |
|---|---|
| `TestPathToFqn` | Simple class, nested package, top-level class, `Outer$Inner` file |
| `TestLoadModuleSourcesBasic` | Empty dir, missing dir, single file, multiple files, hash correctness |
| `TestG1Filter` | Test sources not loaded, not in encoding errors, only `.java` files |
| `TestEncodingErrorCapture` | Error recorded not raised, path recorded, message recorded, good files still loaded, multiple errors |
| `TestAggregatorModule` | Empty result for `packaging="pom"`, `put_file` never called |
| `TestModuleRelativePath` | Module in subdirectory, sibling modules not loaded |

**Key approach**: Tests write real `.java` files to `tmp_path` and use a mock
`SourceStore` that computes real SHA-256 hashes (or raises `EncodingError` on
designated paths). No production SourceStore code is invoked.

**Verification**:
```
pytest tests/unit/test_source_loader.py -v  →  21 passed, 0 warnings
pytest (full suite)                         →  466 passed, 77 skipped
```

**Files touched**:
- `tests/unit/test_source_loader.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T049, T050 marked `[x]`

---

---

## T051 — `scanner/generated_detector.py` — Four-signal generated-method cascade

**What it is**: `src/code_analyzer/scanner/generated_detector.py` — a single
`classify_method(class_node, method_node, method_annotations)` function that
decides whether a Java method was generated by a tool (Lombok, JPA, etc.) or
is user-written business logic.

**Why we needed it**: Generated methods (Lombok `getters`/`setters`,
`equals`/`hashCode`/`toString`, JPA metamodel stubs) are not interesting to
analyze — the enricher would waste LLM tokens producing specs for trivial
boilerplate. The detector finds and flags them before the enricher stage runs.

**What was built**:

- `classify_method(class_node, method_node, method_annotations) → (bool, str | None)` — returns `(is_generated, generated_by)` applying four signals in priority order:

| Signal | Condition | Returns `generated_by` |
|---|---|---|
| 1. `@Generated` | Method has `javax.annotation.processing.Generated`, `javax.annotation.Generated`, or `jakarta.annotation.Generated` | annotation `value` attribute, or `"annotated_generated"` |
| 2. Lombok | Class has a Lombok annotation AND method matches a known Lombok pattern | `"lombok"` |
| 3. JPA metamodel | Class name ends with `_` AND class has `@StaticMetamodel` | `"jpa_metamodel"` |
| 4. Synthetic | `method_node.is_synthetic = True` | `"unknown_synthetic"` |

- Lombok patterns covered: `get<X>()` getter, `is<X>()` boolean getter,
  `set<X>(param)` setter, `equals`/`hashCode`/`toString`, `<init>` with
  `@NoArgsConstructor`/`@AllArgsConstructor`/`@RequiredArgsConstructor`,
  `builder()`/`build()`/`toBuilder()` builder methods

- Added `is_synthetic: bool = False` to `MethodNode` in `graph/models.py`
  (backward-compatible new field) and updated `translator.py` to populate it
  from Q2's `m.synthetic` column.

**Key design decision** — Bias toward "user-written": every pattern requires
an affirmative positive signal. A getter-shaped method without `@Data` or
`@Getter` → `(False, None)`. `@Value` classes never get setters (immutable).
Ambiguous constructors without specific Lombok constructor annotations are
not auto-classified.

**Verification**:
```
ruff check src/code_analyzer/scanner/generated_detector.py  →  All checks passed
pytest tests/unit/test_generated_detector.py                →  41 passed
pytest (full suite)                                         →  507 passed, 77 skipped
```

**Files touched**:
- `src/code_analyzer/scanner/generated_detector.py` ← new
- `src/code_analyzer/graph/models.py` ← `is_synthetic: bool = False` added to `MethodNode`
- `src/code_analyzer/scanner/translator.py` ← populates `is_synthetic` from Q2

---

## T052 — Unit tests `tests/unit/test_generated_detector.py`

**What it is**: `tests/unit/test_generated_detector.py` — 41 table-driven
unit tests covering all four signals and their negative cases.

**What was built**: Tests in 8 groups:

| Group | What it checks |
|---|---|
| `TestSignal1GeneratedAnnotation` | 3 @Generated FQN variants, `value` attribute, signal-1 beats signal-2, no annotation → False |
| `TestSignal2LombokGetter` | `get<X>()`, `is<X>()`, `@Getter`, `@Value` |
| `TestSignal2LombokSetter` | `set<X>(param)`, `@Setter`, `@Value` no setter |
| `TestSignal2LombokEqualsHashCodeToString` | `equals`, `hashCode`, `toString`, `@Value` |
| `TestSignal2LombokConstructors` | `@AllArgs`, `@NoArgs`, `@RequiredArgs`, `@Data` constructor |
| `TestSignal2LombokBuilder` | `builder()`, `build()`, `toBuilder()`, `@SuperBuilder` |
| `TestSignal3JpaMetamodel` | Trailing `_` + annotation, missing annotation (negative), missing `_` (negative) |
| `TestSignal4Synthetic` | `is_synthetic=True`, `is_synthetic=False`, Lombok wins over synthetic |
| `TestNegativeCases` | Getter/setter/equals without Lombok, getter with params, setter without params, business method on @Data class, lowercase getter, builder without annotation |

**Verification**:
```
pytest tests/unit/test_generated_detector.py -v  →  41 passed, 0 warnings
pytest (full suite)                              →  507 passed, 77 skipped
```

**Files touched**:
- `tests/unit/test_generated_detector.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T051, T052 marked `[x]`

---

---

## T053 — Trivial method detector (`trivial_detector.py`)

**What it is**: `src/code_analyzer/scanner/trivial_detector.py` — a classifier
that reads a method's actual Java source text and decides whether the method is
"so simple it doesn't need an AI-generated spec".

**Why we needed it**: Not every Java method contains interesting business logic.
Getters like `getName()`, setters like `setName(x)`, or constructors that just
store their arguments are not worth the cost of an LLM call. By labelling these
methods as *trivial*, we skip them during enrichment and only send meaningful
methods to the AI.

**What was built**: One public function `classify_method(class_node, method_node, source_store)`
that checks five structural shapes by fetching the raw source text for the method:

| Shape | Name | What it looks like |
|-------|------|--------------------|
| a | Empty body | `public void doNothing() {}` — nothing inside the braces |
| b | Field accessor | `public String getName() { return this.name; }` or `public void setName(String n) { this.name = n; }` |
| c | Delegate | `public int compute(int a, int b) { return helper.compute(a, b); }` — just passes its arguments straight through to another method |
| d | Return constant | `public String getType() { return "GREETING"; }` — always returns the same hard-coded value |
| e | Trivial constructor | `public Foo(String x) { this.x = x; }` — constructor that only stores its arguments as fields |

Returns `(True, "a"/"b"/"c"/"d"/"e")` on a match, or `(False, None)` otherwise.

**Key ideas**

- **"Non-trivial when uncertain"**: if anything goes wrong (source not loaded,
  line numbers unknown, store error, unreadable body), the answer is always
  `(False, None)` — we never guess "trivial" without solid evidence.

- **Field name check for shape b**: for `getName()` the code expects to find
  `return name;` or `return this.name;` in the body (derived from the method
  name). If the getter body returns a *different* identifier (`return label;`),
  it is **not** classified as trivial — it might be computing something.

- **No zero-param delegates (shape c)**: a method with no parameters that calls
  another method (like `return repository.findAll()`) looks structurally similar
  to a delegate, but it's too ambiguous. Such methods are left as non-trivial.

- **Respects generated flag**: if `method_node.is_generated` is already `True`,
  the trivial detector immediately returns `(False, None)` — the generated cascade
  takes priority.

**Files touched**:
- `src/code_analyzer/scanner/trivial_detector.py` ← new

---

## T054 — Unit tests `tests/unit/test_trivial_detector.py`

**What it is**: `tests/unit/test_trivial_detector.py` — 65 table-driven
tests verifying all five shapes, all guard conditions, and the specific edge
cases called out in the task contract.

**What was built**: Tests in 8 groups:

| Group | Cases | What it checks |
|-------|-------|----------------|
| `TestShapeA` | 5 pos + 5 neg | Empty / comment-only bodies; throw, method call, conditional, increment as negatives |
| `TestShapeB` | 5 pos + 5 neg | Getter (bare/`this.`), boolean getter, setter (with/without `this.`); different field name, method-call return, arithmetic as negatives |
| `TestShapeC` | 5 pos + 5 neg | 1-/2-/3-param forwarding, void delegate, dotted chain; zero-param exclusion, reordered/modified/partial args, arithmetic body |
| `TestShapeD` | 5 pos + 5 neg | String / int / boolean / null / negative-numeric; method call, concatenation, field reference, named-constant, ternary as negatives |
| `TestShapeE` | 5 pos + 5 neg | Single/double field assignment, super+field, no-`this.`, prefix; RHS method call, extra call, log call, `new` expression, non-constructor |
| `TestGuards` | 8 | is_generated skip, placeholder hash, start=0, start=-1, end<start, KeyError, ValueError, no-brace source |
| `TestEdgeCases` | 7 | Both tasks.md obligations + multiline cases, shape a > e priority, float and char literals |

**The two obligatory edge cases**:

1. **Getter-shaped without matching field** — `getName()` with body `{ return label; }`:
   derived field is `name`, source says `label` → `(False, None)`. ✓

2. **Single-line return with side effects** — `getItems()` (0 params) with
   `{ return repository.findAll(); }`: shape c excluded (zero params), shape d
   excluded (not a literal) → `(False, None)`. ✓

**Verification**:
```
pytest tests/unit/test_trivial_detector.py -v  →  65 passed, 0 warnings
pytest (full suite)                            →  572 passed, 70 skipped
```

**Files touched**:
- `tests/unit/test_trivial_detector.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T053, T054 marked `[x]`

---

---

## T055 — Scanner orchestrator (`scanner.py`)

**What it is**: `src/code_analyzer/scanner/scanner.py` — the "conductor" that
wires all six scanner sub-modules together into a single, 10-step pipeline.

**Why we needed it**: Each sub-module (Maven, jQAssistant, translator, source
loader, detectors) is a specialist that handles one part of the scan. `scanner.py`
is the glue that calls them in the right order, passes data from one step to the
next, handles per-module failures gracefully, and produces a single, readable
summary (the `VerificationReport`).

**What was built**

Two new things:

1. **`VerificationReport`** — a structured, readable summary of what happened
   during the scan. Think of it as the "health check receipt" at the end of a
   scan. It has five sections:
   - **Summary**: total counts (modules, classes, methods, edges, source files)
   - **Per-module breakdown**: what was found in each module (stereotypes, generated/trivial methods)
   - **Compile failures**: modules that Maven couldn't build
   - **Findings**: edge cases — encoding errors, scan failures, missing line numbers
   - **Version warnings**: modules on unsupported Java (< 17 or > 21) or Spring Boot

2. **`Scanner` class**: one method `scan(project_path, *, reset=False)` that runs the 10 steps and returns the report.

**The 10 steps in plain English**

| Step | What happens |
|------|-------------|
| 1 | Maven discovers all modules by reading the root `pom.xml` |
| 2 | Maven compiles each module; failures are noted but others continue |
| 3 | jQAssistant scans compiled bytecode of each successfully-built module |
| 4 | Seven database queries extract all facts from jQAssistant |
| 5 | The translator converts raw query results into typed Python objects (nodes + edges) |
| 6 | Source files are stored in the `SourceStore` and matched to their class nodes |
| 7 | Generated methods (Lombok, JPA, etc.) are labelled |
| 8 | Trivial methods (getters, setters, empty bodies, etc.) are labelled |
| 9 | Everything is written to the graph store (Neo4j or JGF file) |
| 10 | The verification report is written as a Markdown file to `output/reports/` |

**Key ideas**

- **Frozen Pydantic nodes are updated with `model_copy`**: Because all node types
  are immutable, updating `source_hash` or `is_generated` requires creating a new
  object. This is safe and keeps the data-model invariants intact.

- **Failures don't abort the run**: A module that won't compile, or that
  jQAssistant can't scan, is recorded as a "finding" and skipped. The other modules
  continue as normal (Constitution Principle X).

- **Idempotent graph writes**: If `scan` is called twice without `--reset`, duplicate
  node/edge writes are silently ignored instead of crashing.

- **Hard Gate II compliance**: The scanner imports only from `GraphStore` (the
  Protocol), never directly from `Neo4jGraphStore` or `JsonGraphStore`. The static
  import test (`test_imports.py`) verifies this.

**Verification**:
```
ruff check src/code_analyzer/scanner/scanner.py  →  All checks passed
pytest tests/unit/test_imports.py                →  1 passed (Hard Gate II OK)
pytest (full suite)                              →  572 passed, 70 skipped
```

**Files touched**:
- `src/code_analyzer/scanner/scanner.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T055 marked `[x]`

---

---

## T056 — Scan CLI command (`scan_cmd.py`)

**What it is**: `src/code_analyzer/cli/scan_cmd.py` — the Typer-based
`code-analyzer scan` command that wires a Maven project into the full
scanner pipeline from the command line.

**Why we needed it**: The scanner orchestrator (`scanner.py`) is pure Python
with no user interface. This command provides the actual entry point a
developer runs: `code-analyzer scan /path/to/project`.

**What was built**: A single `scan()` function registered as `app.command("scan")`:

| Flag | Meaning |
|------|---------|
| `PROJECT_PATH` | Maven project root (required positional argument) |
| `--backend neo4j\|jgf` | Which graph store backend to use; recorded to `output/.backend` |
| `--reset` | Clear the graph before scanning |
| `--module SUBSTRING` | Only scan modules whose ID contains this string |
| `--output-dir PATH` | Root for all output (default `./output`) |
| `--config PATH` | TOML config file (default `./config.toml`) |
| `-v` / `-vv` | INFO / DEBUG logging verbosity |

**Exit codes:**
- `0` — scan complete, all modules succeeded
- `1` — hard failure (project not found, Maven/jQA missing, unexpected exception)
- `2` — partial failure (some modules failed; a partial graph was still written)

**Files touched**: `src/code_analyzer/cli/scan_cmd.py` ← new

---

## T057 — Wire scan command into `main.py`

**What it is**: Registers `scan`, `export-graph`, and `import-graph` commands
in `src/code_analyzer/main.py` so they appear when the user runs
`code-analyzer --help`.

**What was built**: Three `app.command(...)` registrations added to `main.py`:
```python
app.command("scan")(scan)
app.command("export-graph")(export_graph)
app.command("import-graph")(import_graph)
```

**Files touched**: `src/code_analyzer/main.py` ← updated

---

## T058 — Export/import graph commands (`export_cmd.py` + `import_cmd.py`)

**What it is**: Two CLI commands for JGF graph round-trip:
- `code-analyzer export-graph <output-file>` — dump the active backend to a JGF file
- `code-analyzer import-graph <input-file>` — load a JGF file into the active backend

**Why we needed them**: A developer may want to switch backends mid-project
(e.g., from Neo4j to JGF for offline sharing), archive a scan result, or
restore a previously exported graph.

**Key design decisions**

- **Hard Gate II compliance**: Neither command imports `JsonGraphStore` or
  `Neo4jGraphStore` directly. Two new factory helpers in `graph/factory.py`
  (`build_jgf_graph_store` / `load_jgf_graph_store`) keep backend instantiation
  inside `graph/`. The static import test (`test_imports.py`) continues to pass.

- **Idempotent import**: Duplicate node/edge writes are silently absorbed
  (`NodeAlreadyExistsError` / `EdgeAlreadyExistsError` swallowed). Re-importing
  the same file doesn't crash or duplicate data.

- **`--reset` on import**: Optionally clears the target backend before writing,
  giving the user a clean slate.

**Files touched**:
- `src/code_analyzer/cli/export_cmd.py` ← new
- `src/code_analyzer/cli/import_cmd.py` ← new
- `src/code_analyzer/graph/factory.py` ← two new factory helpers added
- `src/code_analyzer/scanner/scanner.py` ← `module_filter` param added + import name fix
- `src/code_analyzer/main.py` ← commands registered (T057)
- `specs/001-mvp-pipeline/tasks.md` ← T056, T057, T058 marked `[x]`

**Verification**:
```
code-analyzer --help              →  scan, export-graph, import-graph listed
code-analyzer scan --help         →  all flags shown with correct defaults
pytest (full suite)               →  572 passed, 70 skipped
pytest tests/unit/test_imports.py →  1 passed (Hard Gate II OK)
```

---

## T059 — Integration test: does the real scan produce the right graph?

**What it is**: `tests/integration/test_multimodule_fixture.py::test_scan_multimodule_fixture` —
the first end-to-end integration test. It runs the entire scanner pipeline against the
real `multimodule-fixture/` Spring Boot project and checks that the graph contains exactly what
we expect.

**Why we needed it**: Every component before this task was tested in isolation with fakes and mocks.
The integration test is the first time all the pieces run together against a real Maven project, real
bytecode, and a real jQAssistant process. It can catch bugs that unit tests cannot — for example,
a Lombok pattern that only fails on actual compiled classes, or a cross-module edge that the translator
builds correctly but the graph store writes to the wrong source/target.

**What was built**: One test function with eight distinct checks:

1. **Three modules exist** — the parent POM, `domain`, and `web` are all written to the graph.
2. **Correct packaging** — the parent is marked `pom`, the child modules are `jar`.
3. **Web depends on domain** — there is a `DEPENDS_ON` graph edge from the web module to the domain module.
4. **Spring stereotypes** — `GreetingController` is labelled `controller`, `GreetingService` is `service`, `GreetingRepository` is `repository`.
5. **Lombok-generated methods** — `Greeting`'s `toString`, `hashCode`, and `equals` are all flagged as generated by Lombok.
6. **Cross-module calls** — at least one `INVOKES` edge runs from a method in `com.example.web` to a method in `com.example.domain` (i.e., `GreetingService` calling `GreetingRepository`).
7. **Source files stored** — the `ClassNode` for each class in the domain and web modules has a real SHA-256 hash, and that file is retrievable from the `SourceStore`.
8. **No test-source nodes** — no class's `source_file` path starts with `src/test/java` (the G-1 guard that prevents test classes from polluting the graph).

**Key idea**: The test uses two custom markers — `@pytest.mark.requires_jqassistant` and
`@pytest.mark.requires_maven`. If either binary is missing from PATH, pytest automatically skips the
test with a clear diagnostic message instead of failing. This means the test never turns red in a
CI environment that doesn't have the external tools installed — it simply doesn't run.

**Other changes made alongside the test**:
- `conftest.py` was updated to also check for Maven (`shutil.which("mvn")`) and skip
  `requires_maven` tests when Maven is absent.
- `pyproject.toml` was updated to register the new `requires_maven` marker so pytest
  doesn't produce an "unknown mark" warning.

**Files touched**:
- `tests/integration/test_multimodule_fixture.py` ← new
- `tests/integration/conftest.py` ← Maven check + `requires_maven` skip logic added
- `pyproject.toml` ← `requires_maven` marker registered
- `specs/001-mvp-pipeline/tasks.md` ← T059 marked `[x]`

---

## T060–T063 — Integration tests: parity, content guard, round-trip, no-LLM-key

These four tests were added together to complete the Phase 3 / User Story 1 integration test suite. They all live in `tests/integration/test_multimodule_fixture.py`.

---

### T060 — Do both database backends give the same result?

**What it is**: `test_backend_parity` — runs the scan twice (once with the JGF file backend, once with the Neo4j database backend) and checks that both produce an identical graph.

**Why we needed it**: The analyzer can store its graph in two different ways — a JSON file (JGF) or a Neo4j database. If these two backends ever behave differently, a developer who switches backends would get different analysis results. This test is the automated guard against that happening.

**What it checks**:
- The number of modules, classes, methods, and fields is the same in both backends
- The number of each type of relationship (CONTAINS, INVOKES, DEPENDS_ON, etc.) is the same
- The stereotypes assigned to key classes (controller / service / repository) are the same
- Structural fields on five key classes are identical between backends

**When it runs**: Only when `NEO4J_PASSWORD` is set and a Neo4j database is running. Without those, the test skips automatically.

---

### T061 — Is raw source code accidentally stored in the graph?

**What it is**: `test_graph_no_content_embedded` — scans the fixture and reads the raw JGF graph file, looking for strings that would only appear if Java source code had been accidentally copied into the graph.

**Why we needed it**: One of the core architectural rules (Hard Gate I) says that source code text must NEVER live inside the graph — it belongs in the separate SourceStore. If this rule is accidentally broken (for example, someone adds a "source_text" field to a node), analysis costs would explode because the LLM would receive giant source blobs instead of short method names.

**What it checks**: Scans the raw JSON text of the graph file for 10 "forbidden snippets" — things like Javadoc comment sentences (`"Lombok annotations on this class are the primary test fixture"`), Java import lines (`"import lombok.Data"`), and Java statement fragments (`"return greetingRepository.findAll();"`) that can only come from source code.

**When it runs**: Any time Maven and jQAssistant are available.

---

### T062 — Does export → import preserve everything?

**What it is**: `test_export_import_round_trip` — scans the fixture into Graph A, exports all its nodes and edges to a JGF file, loads that file into Graph B, and checks that A and B contain exactly the same data.

**Why we needed it**: The `export-graph` and `import-graph` CLI commands (T057, T058) are used to move graphs between environments (e.g., from a CI server to a developer's laptop). This test guarantees that the round-trip doesn't silently lose nodes, drop edges, or change stereotypes.

**What it checks**:
- Node count per type is the same before and after the round-trip
- Edge count per relationship type is the same
- The set of class FQNs is identical
- The stereotypes on `GreetingController`, `GreetingService`, and `GreetingRepository` are preserved

**When it runs**: Any time Maven and jQAssistant are available.

---

### T063 — Does the scan work when the LLM API key is missing?

**What it is**: `test_scan_no_llm_key` — removes `ANTHROPIC_API_KEY` from the environment, runs a full scan, and checks that it succeeds with no LLM-related log events.

**Why we needed it**: The scan stage (Phase 3) is purely structural — it analyzes bytecode, builds a graph, detects generated/trivial methods. It should have zero dependency on the LLM (that's Phase 4, the enricher). This test is the automated proof of that independence. If someone accidentally adds an LLM call to the scanner, this test will catch it.

**What it checks**:
1. The scan completes successfully (no exception, `total_modules > 0`) — even without the API key
2. The JSONL log file produced by the run contains no events matching `"llm_call"`, `"error.llm"`, or `"cost.budget"` — proving no LLM calls were attempted

**When it runs**: Any time Maven and jQAssistant are available.

---

**Files touched**:
- `tests/integration/test_multimodule_fixture.py` ← T060, T061, T062, T063 added
- `tests/integration/conftest.py` ← Neo4j check + `requires_neo4j` skip logic added
- `specs/001-mvp-pipeline/tasks.md` ← T060–T063 marked `[x]`

---

*This document is updated after every completed task.*
*Last updated: T063 complete. Phase 3 / US1 integration tests complete.*
