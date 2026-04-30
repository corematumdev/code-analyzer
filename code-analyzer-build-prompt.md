# code-analyzer build prompt — production-quality MVP

> Paste this into Claude Code as the build document. Or use it as the implementation reference for Spec Kit's `/plan` and `/tasks` after running `/speckit.constitution` and `/speckit.specify`.

---

## 1. Mission

Build a Python CLI tool called **`code-analyzer`** that processes Java Spring Boot Maven repositories — single-module or multi-module, ranging from small projects to production codebases with tens of thousands of methods — through three stages and produces structured Markdown documentation organized hierarchically by Maven module, package, class, and method.

**The dual-consumer purpose.** The output of this tool serves two consumer types simultaneously, and design decisions throughout the pipeline reflect serving both. Human engineers use the Markdown to understand unfamiliar brownfield code, plan refactors, and onboard onto large enterprise codebases. AI systems (coding agents, code generation pipelines) consume the same Markdown as context for generating code that fits the existing codebase's structure and conventions. Both consumers depend on the same property — every claim in the output must trace to actual source evidence — and both are degraded by the same failure mode of plausible-but-wrong specifications. The fidelity bar is set by the harder of the two cases: AI consumers don't have the professional judgment that lets humans catch errors, so output that's "good enough for a developer" may still be insufficient. Plan for AI consumption from the start; humans benefit from the same rigor.

**Production quality, not proof-of-concept.** This MVP is built to be deployed against real enterprise codebases. The architecture, operational properties, cost characteristics, and output quality all need to support production use. We are not building a toy that gets thrown away; we are building the foundation that future iterations extend.

The three pipeline stages, in execution order:

1. **Scan** — invoke jQAssistant against the repository, extract a graph of modules, packages, classes, methods, fields, annotations, and Spring Boot wiring. For multi-module projects, discover the reactor, scan each module, and capture cross-module dependencies and call edges. Detect generated methods (Lombok, MapStruct, JPA metamodel, generic @Generated) and mark them so enrichment can skip them. Persist the graph to either Neo4j (recommended for production-scale codebases) or JGF (JSON Graph Format file, for development and portability). Source code lives in a separate content-addressed SourceStore, never embedded in graph nodes. Emit a verification report.

2. **Enrich** — walk the persisted graph method by method. For each non-trivial, non-generated method, fetch its source from the SourceStore, assemble a context window from class membership, annotations, and graph-based caller and callee relationships, and call the configured LLM (Anthropic by default) to produce a structured `MethodSpec` with graded confidence scores per field. Store the spec in the content-addressed SpecStore and update the method node's spec_hash reference. After bulk enrichment, run an audit phase that samples specs and verifies them against their source via a second LLM call. Generate a cost report.

3. **Synthesize** — produce hierarchical Markdown documentation. For each class with non-trivial methods, generate a per-class summary from its method specs. For modules above the configurable class-count threshold (default 30), cluster classes by package and generate per-package summaries. For each Maven module, generate a per-module document. For repositories above the configurable module-count threshold (default 10), cluster modules into subsystems via deterministic naming-prefix clustering and generate per-subsystem summaries. Finally, generate a system overview. The hierarchy adapts to project size — small projects collapse levels, large projects use the full cascade. All intermediate summaries are stored in a content-addressed SummaryStore so re-running synthesis after small changes regenerates only the affected summaries. Documents include Mermaid diagrams where they aid understanding.

**That is the entire scope of the MVP.** Resist any temptation to expand. Capability synthesis, MyBatis XML support, review workflow (beyond the audit phase), brownfield flagging, vector embedding-based retrieval, and cross-artifact federation are explicitly out of scope. They come in later iterations. If you find yourself adding any of those, stop.

---

## 2. Build philosophy

**Two passes, both producing real working pipelines.** Pass 1 ships a complete, real, working pipeline against real LLM and real codebases. There are no placeholder specs in pass 1, no mocked synthesis, no deferred features that pass 2 will replace. Pass 1 is the MVP at production-quality scope; pass 2 is hardening for harder edge cases and operational robustness.

**Real LLM from step 5 onward.** The first four steps establish scaffolding and infrastructure (project setup, jQAssistant integration spike, data model and stores, scanner). From step 5 onward, every enrichment and synthesis run uses real LLM calls. There is no "fake spec" mode used during development that we plan to replace.

**Architectural disciplines hold from day one.** Layered storage with referential graph (Constitution Principle I), backend abstraction via Protocol (Principle II), grounded specifications with confidence (Principle III), content addressing (Principle IV) — these are not features added at the end. They are the structure within which everything else is built. The first time a graph node is constructed, it complies with the layered storage principle; the first time a store is accessed, it goes through the Protocol.

**Both backends from step 3.** JsonGraphStore and Neo4jGraphStore are implemented in parallel during step 3 of pass 1. Both are first-class. Both pass all integration tests. Neo4j is the default for the CLI; JGF is documented as the alternative for development and portability.

**Granular work units, not multi-day chunks.** The build proceeds in 30-90 minute sub-tasks (see Working Agreement, section 14). The agent decomposes each step in section 12 into sub-tasks before writing code, demonstrates each sub-task with a verification, and waits for approval before proceeding. This pacing is what lets AI-assisted development remain reliable as the codebase grows.

---

## 3. Technology stack (these are decisions, not options)

**Language and runtime.** Python 3.11+. Use modern Python — type hints throughout, `pydantic` v2 for models, `pathlib` for paths, `dataclasses` only where Pydantic isn't the right fit.

**Package management.** `uv` for fast, deterministic dependency management. Single `pyproject.toml`.

**CLI.** `typer` for the command-line interface. `rich` for console rendering (progress bars, tables, formatted output).

**Logging.** `structlog` for structured logging. JSON output to file, Rich rendering to console (see section 6.6).

**LLM client.** The `anthropic` Python SDK for Anthropic API access, used only inside `llm/client.py`. Tool-use mechanism for structured output (see section 9).

**Graph backends.** `neo4j` Python driver for Neo4j (default). `networkx` for in-memory graph manipulation, plus custom JGF serialization for the JSON backend (alternative).

**Static analysis.** jQAssistant invoked as an external subprocess (no Python wrapping library; use Cypher queries against jQAssistant's internal Neo4j or its export format).

**Testing.** `pytest` for tests, `respx` for mocking the Anthropic SDK's HTTP layer.

**Configuration.** TOML config file (`config.toml`) with environment variable overrides. Pydantic `BaseSettings` to parse and validate.

**Project layout.** Standard `src/`-layout Python package.

---

## 4. Project structure

```
code-analyzer/
├── pyproject.toml
├── README.md
├── config.toml.example
├── multimodule-fixture/         # synthetic Spring Boot project, committed
│   ├── pom.xml                   # parent POM
│   ├── domain/
│   │   ├── pom.xml
│   │   └── src/main/java/...     # entities, repositories
│   └── web/
│       ├── pom.xml
│       └── src/main/java/...     # controllers, services
├── src/
│   └── code_analyzer/
│       ├── __init__.py
│       ├── main.py               # CLI entry, command dispatch
│       ├── logging_config.py     # structlog setup
│       ├── config.py             # TOML config + env overrides
│       │
│       ├── cli/                  # one file per CLI command
│       │   ├── __init__.py
│       │   ├── scan_cmd.py
│       │   ├── enrich_cmd.py
│       │   ├── synthesize_cmd.py
│       │   ├── audit_cmd.py
│       │   ├── run_all_cmd.py
│       │   ├── export_cmd.py     # graph export between backends
│       │   ├── import_cmd.py     # graph import between backends
│       │   ├── cost_cmd.py       # cost reporting and projection
│       │   └── common.py         # shared CLI utilities
│       │
│       ├── graph/                # graph and content stores
│       │   ├── __init__.py
│       │   ├── models.py         # Pydantic node and edge models
│       │   ├── store.py          # GraphStore Protocol
│       │   ├── json_store.py     # JsonGraphStore (JGF backend)
│       │   ├── neo4j_store.py    # Neo4jGraphStore (Neo4j backend)
│       │   ├── source_store.py   # SourceStore (content-addressed source)
│       │   ├── spec_store.py     # SpecStore (content-addressed specs)
│       │   └── summary_store.py  # SummaryStore (content-addressed summaries)
│       │
│       ├── scanner/              # scan stage
│       │   ├── __init__.py
│       │   ├── maven.py          # Maven reactor discovery
│       │   ├── compile.py        # mvn compile orchestration
│       │   ├── jqassistant.py    # jQAssistant invocation and result reading
│       │   ├── cypher_queries.py # Cypher queries against jQA's store
│       │   ├── translator.py     # jQA results → Pydantic nodes/edges
│       │   ├── source_loader.py  # write source files to SourceStore
│       │   └── generated_detector.py  # Lombok/MapStruct/JPA detection
│       │
│       ├── enrichment/           # enrichment stage
│       │   ├── __init__.py
│       │   ├── walker.py         # traversal order
│       │   ├── prompt_builder.py # build enrichment prompts
│       │   ├── enricher.py       # main enrichment loop
│       │   └── auditor.py        # post-enrichment audit phase
│       │
│       ├── synthesis/            # synthesis stage
│       │   ├── __init__.py
│       │   ├── class_summary.py  # per-class summary
│       │   ├── package_summary.py # per-package summary (large modules)
│       │   ├── module_doc.py     # per-module document
│       │   ├── subsystem_summary.py # per-subsystem (large repos)
│       │   ├── system_overview.py # top-level overview
│       │   ├── synthesizer.py    # orchestration of cascading levels
│       │   ├── prompt_builder.py # synthesis prompts (one per level)
│       │   ├── mermaid.py        # Mermaid diagram generation helpers
│       │   └── writer.py         # Markdown filesystem output
│       │
│       ├── llm/                  # LLM client
│       │   ├── __init__.py
│       │   └── client.py         # LLMClient class, Anthropic SDK
│       │
│       └── reporting/            # cost and audit reports
│           ├── __init__.py
│           ├── cost_tracker.py
│           └── reports.py
│
├── tests/
│   ├── __init__.py
│   ├── unit/
│   │   ├── test_graph_models.py
│   │   ├── test_source_store.py
│   │   ├── test_spec_store.py
│   │   ├── test_summary_store.py
│   │   ├── test_json_store.py
│   │   ├── test_neo4j_store.py
│   │   ├── test_generated_detector.py
│   │   ├── test_translator.py
│   │   ├── test_prompt_builder.py
│   │   ├── test_cost_tracker.py
│   │   └── test_mermaid.py
│   └── integration/
│       ├── test_multimodule_fixture.py
│       └── test_user_project.py
│
└── output/                        # all runtime output (gitignored)
    ├── graph.jgf.json             # JGF backend output (when chosen)
    ├── source/                    # SourceStore content
    ├── specs/                     # SpecStore content
    ├── summaries/                 # SummaryStore content
    ├── docs/                      # Markdown synthesis output
    ├── reports/                   # cost reports, audit reports
    └── logs/                      # structured run logs
```

---

## 5. Data model

### 5.1 Graph nodes

All Pydantic models, with `Config.frozen = True` to enforce immutability.

```python
class ModuleNode:
    id: str                        # Maven coordinate "groupId:artifactId:version"
    group_id: str
    artifact_id: str
    version: str
    packaging: str                 # "jar", "pom", "war"
    relative_path: str             # path from project root
    artifact: str                  # same as id, denormalized for queries

class PackageNode:
    id: str                        # FQN
    fqn: str
    artifact: str                  # owning module's coordinate

class ClassNode:
    id: str                        # FQN
    fqn: str
    simple_name: str
    package: str                   # FQN of containing package
    artifact: str                  # owning module's coordinate
    stereotype: str | None         # "controller", "service", "repository",
                                    # "component", "configuration",
                                    # "entity", "value_object", or None
    annotations: list[Annotation]
    is_abstract: bool
    is_interface: bool
    extends: str | None            # FQN of superclass
    implements: list[str]          # FQNs of interfaces
    source_file: str               # module-relative path to .java file
    source_hash: str               # SHA-256 of file content (key into SourceStore)

class MethodNode:
    id: str                        # FQN with signature
    fqn: str
    simple_name: str
    class_fqn: str                 # owning class
    artifact: str                  # owning module's coordinate
    visibility: str                # "public", "protected", "private", "package"
    is_static: bool
    is_abstract: bool
    parameters: list[Parameter]    # name, type
    return_type: str
    annotations: list[Annotation]
    request_mapping: RequestMapping | None  # for REST endpoints
    source_start_line: int         # in the containing file
    source_end_line: int
    is_generated: bool             # set by generated_detector
    generated_by: str | None       # "lombok", "mapstruct", "jpa_metamodel",
                                    # "annotated_generated", "unknown_synthetic"
    is_trivial: bool               # set by trivial detector (pass 2 step 10);
                                    # always False during pass 1 — no methods
                                    # are detected as trivial until pass 2 ships
                                    # the detector. The field exists from
                                    # day one so the schema is stable; the
                                    # enricher's "skip is_trivial methods" logic
                                    # works correctly but never fires in pass 1.
    spec_hash: str | None          # reference into SpecStore (None until enriched)
    audit_status: str | None       # "passed", "failed", None (not audited)

class FieldNode:
    id: str
    fqn: str
    simple_name: str
    class_fqn: str
    artifact: str
    type: str
    annotations: list[Annotation]
    visibility: str
    is_static: bool
    is_final: bool

class Annotation:
    fqn: str                       # e.g., "org.springframework.web.bind.annotation.GetMapping"
    attributes: dict[str, str]     # attribute name → string-encoded value

class Parameter:
    name: str
    type: str
    annotations: list[Annotation]

class RequestMapping:
    method: str                    # "GET", "POST", "PUT", "DELETE", "PATCH"
    path: str                      # path pattern
```

### 5.2 Graph edges

Edges are simple typed records:

```python
class Edge:
    source: str                    # source node id
    target: str                    # target node id
    kind: str                      # see edge kinds below
    attributes: dict[str, str]     # optional metadata

# Edge kinds:
# CONTAINS:    Module→Package, Package→Class, Class→Method, Class→Field
# DEPENDS_ON:  Module→Module (Maven dependency)
# EXTENDS:     Class→Class
# IMPLEMENTS:  Class→Class (interface)
# INVOKES:     Method→Method
# ACCESSES:    Method→Field
# INJECTS:     Field→Class (DI; field has @Autowired or constructor injection target)
```

### 5.3 MethodSpec (the enrichment output)

```python
class FieldConfidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

class GradedField(Generic[T]):
    value: T
    confidence: FieldConfidence
    rationale: str | None          # one-sentence justification, optional

class MethodSpec:
    method_fqn: str
    purpose: GradedField[str]      # one or two sentences
    inputs: list[GradedField[InputDescription]]
    outputs: GradedField[OutputDescription]
    side_effects: list[GradedField[str]]
    exceptions: list[GradedField[ExceptionDescription]]
    business_logic_summary: GradedField[str]    # one paragraph
    flags: list[str]               # "cross-module", "trivial", "generated", etc.

    # Metadata
    spec_hash: str                 # SHA-256 of method source bytes
    model: str                     # e.g., "claude-sonnet-4-5"
    prompt_version: str            # versioned prompt template id
    generated_at: datetime
    audit_status: str | None       # "passed", "failed", None
    audit_rationale: str | None    # if audit failed, why
```

### 5.4 GraphStore Protocol

```python
class GraphStore(Protocol):
    def write_node(self, node: BaseNode) -> None: ...
    def write_edge(self, edge: Edge) -> None: ...
    def update_node(self, node: BaseNode) -> None:
        """Update an existing node in place. Used to set spec_hash and
        audit_status after enrichment."""

    def get_node(self, node_id: str) -> BaseNode: ...
    def get_nodes_by_kind(self, kind: str) -> Iterator[BaseNode]: ...
    def get_edges(self, source: str | None, target: str | None,
                   kind: str | None) -> Iterator[Edge]: ...

    def get_methods_in_class(self, class_fqn: str) -> Iterator[MethodNode]: ...
    def get_classes_in_package(self, package_fqn: str) -> Iterator[ClassNode]: ...
    def get_classes_in_module(self, module_id: str) -> Iterator[ClassNode]: ...
    def get_packages_in_module(self, module_id: str) -> Iterator[PackageNode]: ...
    def get_modules(self) -> Iterator[ModuleNode]: ...

    def get_callers(self, method_fqn: str) -> Iterator[MethodNode]: ...
    def get_callees(self, method_fqn: str) -> Iterator[MethodNode]: ...

    def reset(self) -> None:
        """Clear all data. Used for fresh scans."""

    def commit(self) -> None:
        """Persist any buffered writes."""
```

**MethodSpec storage is NOT part of the GraphStore.** Specs live in a separate SpecStore (section 5.7). The graph carries only `spec_hash` references on method nodes. The enricher writes specs to the SpecStore directly and updates the method node's `spec_hash` field via `update_node`.

**Summary storage is NOT part of the GraphStore.** Class summaries, package summaries, and subsystem summaries live in the SummaryStore (section 5.8). The graph carries only references to these summaries (when applicable).

### 5.5 SourceStore (content-addressed source storage)

```python
class SourceStore(Protocol):
    def put_file(self, path: Path) -> str:
        """Read the file, compute SHA-256 of its content, write to storage
        keyed by the hash. Idempotent — same content writes once. Returns
        the hash."""

    def get_file(self, source_hash: str) -> str:
        """Return the full content of the file at this hash. Raises
        KeyError if absent."""

    def get_method_source(
        self, source_hash: str, start_line: int, end_line: int
    ) -> str:
        """Return the slice of the file at this hash, between start_line
        and end_line inclusive (1-indexed)."""

    def has(self, source_hash: str) -> bool: ...
```

For the MVP, ship a filesystem-backed implementation in `graph/source_store.py`. Storage layout: `output/source/<first-2-hash-chars>/<full-hash>.java`.

**Why content-addressed.** Multiple ClassNodes can reference the same source file (e.g., a file containing multiple classes — though Java conventionally uses one class per file). Content addressing means the file is stored once regardless of how many classes reference it. More importantly, content addressing means re-scans of unchanged files don't write anything new; the hash matches the existing entry and `put_file` is a no-op.

### 5.6 SpecStore (content-addressed spec storage)

```python
class SpecStore(Protocol):
    def put(self, spec_hash: str, spec: MethodSpec) -> str:
        """Store a MethodSpec keyed by the spec_hash. The spec_hash is the
        SHA-256 of the method's source text (see definition below). Idempotent —
        storing the same spec at the same hash twice writes once. Returns the
        spec_hash for convenience."""

    def get(self, spec_hash: str) -> MethodSpec:
        """Retrieve a MethodSpec by spec_hash. Raises KeyError if absent."""

    def has(self, spec_hash: str) -> bool: ...
    def all_hashes(self) -> Iterator[str]: ...
```

**Definition of `spec_hash`.** The spec_hash is the SHA-256 of the method's source text — specifically, the bytes of the method body as extracted from the .java source file by `source_store.get_method_source(class.source_hash, method.source_start_line, method.source_end_line)`. It is NOT the file's source_hash; the file hash is too coarse (every method in a file would share it). It is NOT a derived combination like `(file_hash, line_range)`; that's brittle when line ranges shift due to edits elsewhere in the file. The hash is computed directly over the method's source text bytes.

This definition has two important properties:

1. **Two methods with byte-identical source produce the same spec_hash and share storage.** This is rare but possible — boilerplate getters that escape the trivial detector, identical CRUD methods across modules. Sharing is correct because the specs would be identical anyway.

2. **A method whose containing file gets edited above it (causing its line range to shift but its content to stay identical) produces the same spec_hash on re-scan.** The scanner re-extracts line ranges from the current file, but the source text fed to the hash function is unchanged, so the hash is unchanged, so the SpecStore lookup still hits and no new LLM call is made. This is critical for incremental processing — without it, every edit anywhere in a file would invalidate every method's spec in that file.

For the MVP, ship a filesystem-backed implementation in `graph/spec_store.py` that mirrors the SourceStore's structure: `output/specs/<first-2-hash-chars>/<full-hash>.json`.

**Important: line ranges are not cached across scans.** The scanner re-extracts each method's line range from the current source file every time `scan` runs. Method line numbers shift naturally when content is added or removed elsewhere in the file; the scanner reflects the current state.

### 5.7 SummaryStore (content-addressed intermediate summary storage)

```python
class ClassSummary:
    class_fqn: str
    summary_text: str              # narrative summary of the class
    public_methods: list[str]      # FQNs of public methods
    dependencies: list[str]        # FQNs of classes this class depends on
    confidence: FieldConfidence    # rolled-up confidence of constituent specs
    inputs_hash: str               # hash of inputs that produced this summary
    model: str
    prompt_version: str
    generated_at: datetime

class PackageSummary:
    package_fqn: str
    summary_text: str
    classes: list[str]             # FQNs of classes in this package
    confidence: FieldConfidence
    inputs_hash: str
    model: str
    prompt_version: str
    generated_at: datetime

class SubsystemSummary:
    subsystem_id: str              # synthesized identifier
    summary_text: str
    modules: list[str]             # module coordinates in this subsystem
    confidence: FieldConfidence
    inputs_hash: str
    model: str
    prompt_version: str
    generated_at: datetime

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

**Definition of inputs_hash for each level.**

For class summaries: SHA-256 of the concatenated, sorted spec_hashes of the class's methods, plus the class's own structural fingerprint (FQN, stereotype, annotations, extends, implements). If any method's spec changes or the class's structure changes, the hash changes and the summary is regenerated.

For package summaries: SHA-256 of the concatenated, sorted inputs_hashes of the constituent class summaries, plus the package FQN. If any class summary changes, the package summary regenerates.

For subsystem summaries: SHA-256 of the concatenated, sorted module coordinates and their inputs_hashes (the module's structural fingerprint), plus the subsystem identifier. If any module changes, the subsystem summary regenerates.

This is content addressing applied recursively up the hierarchy. Each level naturally invalidates its level-and-above when its inputs change, but levels not affected by a change are reused from the SummaryStore without LLM calls.

For the MVP, ship a filesystem-backed implementation in `graph/summary_store.py`. Storage layout: `output/summaries/class/<hash>.json`, `output/summaries/package/<hash>.json`, `output/summaries/subsystem/<hash>.json`.

**Confidence rollup at each level.** A summary's confidence is computed deterministically from its inputs' confidences using a "modal-with-low-floor" rule:

1. If more than 20% of the inputs have LOW confidence, the summary is LOW.
2. Otherwise, the summary's confidence equals the mode (most common confidence) across the inputs.
3. Ties between MEDIUM and HIGH break in favor of MEDIUM (conservative).

Example for a class with 10 methods: 7 HIGH, 2 MEDIUM, 1 LOW. The LOW count is 10% (not above 20%), so the rule falls through to the mode, which is HIGH (7 of 10). Class summary is HIGH.

Another example: 5 HIGH, 2 MEDIUM, 3 LOW. The LOW count is 30% (above 20%), so the class summary is LOW regardless of the mode.

The rollup is implemented in `graph/summary_store.py` as a utility function. It is computed when the summary is generated, stored on the summary, and used by higher-level synthesis prompts (which are told the confidence and instructed to caveat low-confidence claims, see section 11).

### 5.8 Markdown output is on disk, not in the graph

Markdown documents (per-module documents and the system overview) are the synthesizer's final output. They are written to `output/docs/` as files. They are **not** stored in the graph and **not** stored in the SummaryStore. They are regenerated on each synthesize run from the cached intermediate summaries.

**Output directory layout.**

```
output/docs/
├── system-overview.md                       # top-level overview
├── modules/
│   ├── com.example_domain_1.0/              # safe-encoded coordinate
│   │   └── architecture.md                  # per-module document
│   ├── com.example_web_1.0/
│   │   └── architecture.md
│   └── ...
└── subsystems/                              # only present if subsystem level activated
    ├── billing.md
    ├── payment.md
    └── ...
```

The "safe-encoded coordinate" replaces colons and slashes in Maven coordinates with underscores so the directory name is filesystem-safe. The encoding is deterministic and reversible (`com.example:domain:1.0` ↔ `com.example_domain_1.0`).

**Why not cache Markdown.** The intermediate summaries (class, package, subsystem) are content-addressed and reused. The final Markdown is cheap to regenerate from those — one LLM call per module document, one for the system overview. Caching it adds complexity without proportionate savings, and re-running on changes correctly produces fresh output reflecting any new summaries.

### 5.9 The full layered storage design

```
                   ┌─────────────────────────────┐
                   │  Graph (Neo4j or JGF)        │
                   │  Structural nodes + edges    │
                   │  + spec_hash references      │
                   └──┬─────────────┬───────────┬─┘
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

The graph carries structure plus references. The stores carry content. Markdown is generated output. Each store is content-addressed and supports cheap re-runs. The graph's size is bounded by structural complexity, not by content volume of any kind.

---

## 6. CLI surface

**Backend consistency across stages.** The backend chosen at scan time must be the same backend used by enrichment and synthesis on the same data. The graph lives in exactly one backend per run; switching backends mid-pipeline would mean the enricher reads a different graph than the scanner wrote.

The CLI handles this via a "current backend" marker. After a successful `scan`, the analyzer writes `output/.backend` containing the backend identifier (`neo4j` or `json`) plus the relevant connection metadata (Neo4j URI for the Neo4j case, JGF file path for the JSON case). Subsequent `enrich`, `synthesize`, `audit`, and `run-all` commands read this marker to determine which backend to use, unless the user explicitly overrides via `--backend`.

If the user passes `--backend` on a stage other than `scan` and the backend differs from the marker, the command fails with a clear error explaining the inconsistency and pointing the user to either re-scan with the new backend or use `export-graph`/`import-graph` to migrate the graph between backends.

If the marker is missing (i.e., no scan has been run, or `output/` was deleted), `enrich`, `synthesize`, and `audit` fail with a clear error directing the user to run `scan` first.

### 6.1 `scan`

```
code-analyzer scan <project_path>
  [--backend neo4j|json]               # default: neo4j
  [--neo4j-uri <bolt-uri>]              # default: from config
  [--neo4j-user <user>]                 # default: from config
  [--neo4j-password <password>]         # default: from env
  [--reset]                             # clear backend before scanning
  [--config <path>]                     # default: ./config.toml
  [--verbose | -v]
  [--debug | -vv]
```

Discovers Maven reactor, compiles project, scans each module via jQAssistant, runs generated-method detection, writes structural graph + source files to stores. Produces a verification report at the end summarizing modules scanned, classes/methods discovered, and generated methods detected.

### 6.2 `enrich`

```
code-analyzer enrich
  [--backend neo4j|json]                # default: read from output/.backend marker
  [--module <coordinate>]               # restrict to a single module
  [--audit-ratio <0.0-1.0>]             # default: 0.10 (10% sampling)
  [--no-audit]                           # skip audit phase
  [--audit-warn-threshold <0.0-1.0>]    # default: 0.90 — warn below this pass rate
  [--audit-fail-threshold <0.0-1.0>]    # default: 0.80 — block synthesis below this
  [--max-cost <dollars>]                # abort if estimated cost exceeds
  [--dry-run]                            # report cost projection, don't run
  [--live-llm]                           # use real LLM (off implies tests/mocks)
  [--config <path>]
  [--verbose | -v]
  [--debug | -vv]
```

Walks methods in the graph, enriches non-trivial non-generated methods, runs audit phase, produces cost report. `--dry-run` shows projected token cost based on method count and average prompt size; `--max-cost` aborts at threshold. The audit phase samples newly-generated specs (not already-cached ones); for re-auditing existing specs, use the standalone `audit` command. If audit pass rate falls below `--audit-fail-threshold`, the run is marked failed and synthesis will refuse to proceed without `--force`.

### 6.3 `synthesize`

```
code-analyzer synthesize
  [--backend neo4j|json]                # default: read from output/.backend marker
  [--module <coordinate>]               # restrict to a single module
  [--max-cost <dollars>]
  [--dry-run]
  [--live-llm]
  [--force]                              # proceed even if last enrichment audit failed
  [--config <path>]
  [--verbose | -v]
  [--debug | -vv]
```

Runs cascading synthesis: per-class summaries, per-package summaries (where modules warrant it), per-module documents, per-subsystem summaries (where repos warrant it), system overview. Reuses cached intermediate summaries from SummaryStore. Produces Markdown to `output/docs/`. Includes Mermaid diagrams. If the most recent enrichment's audit pass rate fell below the fail threshold, synthesize refuses to run without `--force` (because synthesizing from low-quality specs propagates the quality issues).

### 6.4 `audit`

```
code-analyzer audit
  [--backend neo4j|json]                # default: read from output/.backend marker
  [--ratio <0.0-1.0>]                   # default: 1.0 (audit all specs)
  [--module <coordinate>]               # restrict to a single module
  [--re-audit]                          # also re-audit specs that already have audit_status set
  [--config <path>]
```

Standalone audit of existing specs (without re-enriching). Useful for re-auditing after prompt changes or for full-coverage audit when the default 10% sampling during enrichment isn't enough. By default, audits only specs whose `audit_status` is None; `--re-audit` audits all specs in scope regardless of prior audit state.

### 6.5 `run-all`

```
code-analyzer run-all <project_path>
  [all flags from above]
```

Convenience: runs scan, enrich, synthesize in sequence with sensible defaults.

### 6.6 `export-graph` and `import-graph`

```
code-analyzer export-graph
  --format jgf
  --output <path>
  [--from-backend neo4j|json]            # default: neo4j

code-analyzer import-graph
  --format jgf
  --input <path>
  [--to-backend neo4j|json]              # default: neo4j
  [--reset]
```

Move graph data between backends. The export command produces a JGF file from a Neo4j-stored graph (or a JGF file from a different JGF location, which is just a copy). The import command loads a JGF file into Neo4j (or into a JSON store at a different location).

### 6.7 `cost`

```
code-analyzer cost
  [--from-log <log-path>]               # parse a single log file for cost data
  [--all-runs]                           # aggregate across all logs in output/logs/
  [--breakdown stage|module|day]         # grouping for the cost report
```

Cost reporting utility. Parses structured log files to produce token consumption and dollar cost reports. Useful for understanding cumulative cost across runs.

**Log fields parsed.** The cost command reads JSONL log files emitted by the structured logging system. Every LLM call event has these fields available for cost reporting: `event` (string, e.g., `"enrichment.method.completed"` or `"audit.method.completed"` or `"synthesis.class.completed"`), `model` (string), `tokens_prompt` (int), `tokens_response` (int), `latency_ms` (int), `cost_usd` (float, computed at logging time from the model's pricing), `stage` (string: scan/enrich/audit/synthesize), `module` (string, where applicable), `cache_hit` (bool — true means no LLM call was made, the artifact came from a content-addressed store). The cost command sums `cost_usd` across events, grouped by the requested breakdown.

**Cost projection methodology (`--dry-run`).** When the user runs `enrich --dry-run` or `synthesize --dry-run`, the analyzer projects estimated cost without making any LLM calls. The projection works as follows.

For enrichment projection:
- Count methods that would need fresh enrichment (non-trivial, non-generated, and either with `spec_hash = None` or with a stale spec_hash whose source has changed).
- Estimate average tokens per enrichment call: 2,500 input tokens (method source + class context + caller/callee summaries) and 800 output tokens (structured spec). These estimates are configurable in the TOML config under `cost.estimates`; they default to values calibrated for typical Spring Boot methods.
- Multiply by the configured model's pricing (input rate × input tokens + output rate × output tokens, per million tokens). Anthropic's pricing for Sonnet 4.5 as of this prompt: $3 per million input tokens, $15 per million output tokens — but the analyzer reads these from a `cost.pricing` config section so they can be updated when prices change.
- Report total estimated cost, plus a breakdown of fresh-enrichment count vs. cached count.

For audit projection:
- The audit phase samples `audit_ratio` × method-count specs.
- Each audit call has estimated tokens 1,500 input (method source + spec) and 200 output (pass/fail + rationale). Configurable.
- Multiply by model pricing.

For synthesis projection:
- Count class summaries needed (one per class with non-trivial methods, minus those already in SummaryStore at the right hash).
- Count package summaries needed (one per package above class threshold, minus cached).
- Count module documents needed (one per non-aggregator module, minus cached).
- Count subsystem summaries needed (one per subsystem above module threshold, minus cached).
- Plus one system overview.
- Estimate average tokens per level (configurable; defaults provided).
- Multiply by model pricing and sum.

The projection can be wrong if methods are larger or smaller than typical. The user should treat it as an order-of-magnitude estimate, not a precise prediction. The actual cost report at the end of a real run is precise (it sums actual tokens consumed).

### 6.8 LLM client configuration

```toml
[llm]
provider = "anthropic"
model = "claude-sonnet-4-5"
temperature = 0.0
max_tokens = 4096

[llm.anthropic]
# api key from ANTHROPIC_API_KEY env var
```

**On model identifier choice.** Claude Sonnet 4.5 (`claude-sonnet-4-5`) is the recommended starting point as of the time of this prompt. Anthropic deprecates older models on a rolling schedule; Sonnet 4.5 will be deprecated in late 2026. Newer models become available periodically. The agent should not change the configured model without the user's explicit decision — model differences materially affect spec quality and cost. If the configured model returns a deprecation error or stops working, surface the error clearly rather than silently switching.

The `LLMClient` class has methods:

```python
def complete_with_tool(
    self,
    system: str,
    user: str,
    tool_name: str,
    tool_input_schema: dict,
    response_model: type[T],
) -> tuple[T, LLMCallMetadata]:
    """Force the model to call the named tool. Parse the tool input as
    response_model. Return (parsed_response, call_metadata) where metadata
    includes prompt tokens, response tokens, latency, estimated cost."""

def complete_text(
    self,
    system: str,
    user: str,
) -> tuple[str, LLMCallMetadata]:
    """Free-form text completion. Used for synthesis (where Markdown output
    isn't a structured object). Returns (text, metadata)."""
```

The class accepts `httpx_client: httpx.Client | None = None` so tests can inject a `respx`-mocked client.

### 6.9 Logging and console output

The pipeline produces two distinct outputs: a Rich-formatted console display for the developer running the tool, and a structured JSON log file for diagnostic and historical reference. Both are driven from the same logging calls in the code; configuration determines what shows where.

**Console output (Rich-based).** Optimized for "I'm sitting at the terminal watching this run." Compact, scan-able, informative.

For each pipeline stage:

- **scan**: brief status per Maven module ("Scanning module 1/3 (domain)... 2 classes, 4 methods, 0 generated"), plus a final summary table showing total modules, classes, methods (with breakdown by stereotype), generated methods detected (with breakdown by generator), edges, source files written.
- **enrich**: Rich progress bar with method count and ETA. Below it, running counters: "LLM calls: 42 | Cached: 158 | Trivial skipped: 12 | Generated skipped: 47 | Errors: 0". Current method's FQN above the bar. After the main loop, an audit phase shows its own progress bar. Final summary: total methods, real LLM calls, cached lookups, skipped, audit pass rate, total tokens, estimated dollar cost, total time.
- **synthesize**: a hierarchical progress display showing each level (class summaries, package summaries when applicable, module docs, subsystem summaries when applicable, system overview). Per-level counters showing LLM calls vs cached. Final summary: per-module output files with line counts, total cost.

**Verbosity flags:**
- Default: progress bars, summaries, errors. No noise.
- `--verbose` / `-v`: each significant operation.
- `--debug` / `-vv`: all structured log events on console.

**Structured log file (JSON).** `output/logs/run-<ISO-timestamp>.log.jsonl`. One JSON object per line. The log file always captures everything regardless of console verbosity.

**Events that must be logged.**

- Pipeline lifecycle: run started/finished with config snapshot, stage started/finished with duration.
- Scan: reactor discovery, per-module compile and jQAssistant scan, generated detection results, translator output counts, source loading.
- Enrichment: walker started, per-method spec lookup (cached/rebound/fresh), LLM call started/finished/retried with tokens, latency, estimated cost, audit phase progress, per-method audit result.
- Synthesis: per-class summary lookup (cached/fresh), per-package summary, per-module synthesis, per-subsystem, system overview, Mermaid generation.
- Cost telemetry: every LLM call's estimated cost, cumulative cost, projection check against `--max-cost`.
- Errors: every caught exception with context, retry attempts, recovery events.

**Implementation pattern.** `logging_config.py` configures `structlog` with two output processors: one writes JSON to the log file, one renders Rich-formatted output to stdout/stderr. Logger calls use dotted-namespace keys: `logger.info("enrichment.method.completed", method_fqn=..., tokens_prompt=..., latency_ms=..., cost_usd=...)`.

Cost is tracked in a centralized `cost_tracker` module that subscribes to LLM call events and maintains running totals available for projection checks.

### 6.10 Reports produced by each stage

Each pipeline stage produces a structured Markdown report at the end of its run. Reports are written to `output/reports/` with names that include the stage and the run timestamp. They serve both as user-facing summaries and as records for later review.

**Verification report (scan stage).** Written to `output/reports/scan-<timestamp>.md`. Contains: total modules discovered with their coordinates and packaging types, per-module class and method counts (broken down by stereotype), generated-method counts (broken down by detector — Lombok, MapStruct, JPA metamodel, annotated, synthetic), modules that failed to compile and why, edges captured (counts by kind), source files written to SourceStore. The report has a "Findings" section listing any conditions that produced incomplete data (methods with missing line ranges, malformed Cypher results, etc.).

**Cost report (enrich and synthesize stages).** Written to `output/reports/cost-<stage>-<timestamp>.md`. Contains: total LLM calls made, total cached lookups (broken down by store), total tokens consumed (input vs. output), total estimated dollar cost, per-module breakdown, cache hit rate, projected cost for next run on unchanged input.

**Audit report (audit phase, both within enrich and standalone audit).** Written to `output/reports/audit-<timestamp>.md`. Contains: total specs audited, pass count, fail count, pass rate, breakdown of failure reasons (categorized from the audit's per-spec rationale), specific specs that failed with their FQNs, audit threshold checks (was warn threshold crossed? was fail threshold crossed?). If the fail threshold was crossed, the report's first line states this prominently so it's visible at a glance.

**Synthesis report (synthesize stage).** Written to `output/reports/synthesis-<timestamp>.md`. Contains: per-level summary counts (class summaries generated vs. cached, package summaries, module documents, subsystem summaries, system overview), Mermaid diagram outcomes (succeeded, retried-and-succeeded, retried-and-failed-and-omitted), output files produced with their sizes.

**Run-all report.** When `run-all` is used, a top-level report combines the above into `output/reports/run-all-<timestamp>.md` with sections for each stage.

All reports are Markdown so they can be read by humans and parsed by AI tools. They are part of the analyzer's output, not just internal logging.

---

## 7. Test fixtures

The build uses two fixtures because they exercise different concerns. Both must pass for the MVP to be considered complete.

### 7.1 Synthetic multi-module fixture (committed in the repo)

**Goal:** exercise multi-module scanning, cross-module references, Spring stereotypes, Lombok handling, and synthesis cascading at a tiny scale.

**Layout:**
```
multimodule-fixture/
├── pom.xml                       # parent: groupId="com.example", packaging="pom"
├── domain/
│   ├── pom.xml                   # artifactId="domain"
│   └── src/main/java/com/example/domain/
│       ├── Greeting.java         # @Entity with Lombok @Data
│       └── GreetingRepository.java   # interface extending CrudRepository
└── web/
    ├── pom.xml                   # artifactId="web", depends on "domain"
    └── src/main/java/com/example/web/
        ├── GreetingController.java   # @RestController with @GetMapping
        ├── GreetingService.java      # @Service
        └── HelloController.java      # @RestController, simple endpoint
```

The Greeting class uses Lombok's `@Data` annotation, so it has auto-generated getters, setters, equals, hashCode, toString. The fixture exercises generated-method detection by including these.

GreetingService is `@Service`-annotated and `@Autowired`s the GreetingRepository. GreetingController `@Autowired`s the GreetingService. This wires up a typical Spring chain: controller → service → repository.

HelloController is a separate controller in the web module, providing a second class to test per-package or per-module aggregation.

The web module has a Maven dependency on the domain module (sibling dependency in the multi-module reactor). This produces a cross-module DEPENDS_ON edge. Methods in web that call methods in domain produce cross-module INVOKES edges.

**`mvn compile` must succeed** at the fixture root before scan can be tested.

### 7.2 User's external project (referenced by env var)

**Goal:** exercise the analyzer against a real Spring Boot codebase with real complexity (Lombok, MapStruct, JPA, dozens of classes, real business logic).

The integration test reads `CODE_ANALYZER_TEST_PROJECT` (an absolute path on the developer's laptop) and runs the full pipeline against it. Because the project's content isn't fully known to the test, the test makes property-based assertions: at least one CONTROLLER stereotype, at least one SERVICE, at least one REPOSITORY, generated methods correctly identified, specs have confidence scores populated, audit phase runs and produces a report, cost report is generated. The test cleanly skips when `CODE_ANALYZER_TEST_PROJECT` is unset.

### 7.3 Integration tests

```python
# tests/integration/test_multimodule_fixture.py
def test_scan_multimodule_fixture():
    # scan the fixture
    # assert: 3 ModuleNodes (parent pom, domain, web)
    # assert: parent has packaging "pom"; domain and web are "jar"
    # assert: web → domain DEPENDS_ON edge exists
    # assert: GreetingController has stereotype "controller"
    # assert: GreetingService has stereotype "service"
    # assert: GreetingRepository has stereotype "repository"
    # assert: Greeting's @Data-generated methods are marked is_generated=True with generated_by="lombok"
    # assert: cross-module INVOKES edges exist (web.GreetingController → web.GreetingService → domain.GreetingRepository)
    # assert: source files written to SourceStore, hashes recorded on ClassNodes

def test_enrich_multimodule_fixture(mocked_llm):
    # enrich the fixture (mocked LLM returning valid MethodSpec JSON)
    # assert: every non-generated, non-trivial method has spec_hash set
    # assert: every spec in SpecStore retrievable via spec_hash
    # assert: Lombok-generated methods are NOT in SpecStore
    # assert: confidence scores populated on every spec
    # assert: audit phase ran, audit_status set on sampled methods
    # assert: cost report generated with correct totals

def test_synthesize_multimodule_fixture(mocked_llm):
    # synthesize after enrichment
    # assert: 2 module documents (domain, web), no document for parent (pom packaging)
    # assert: class summaries for GreetingController, GreetingService, GreetingRepository, etc.
    # assert: NO package summaries (modules are too small to trigger package-level)
    # assert: NO subsystem summaries (repo too small to trigger subsystem-level)
    # assert: system-overview.md exists and references both modules
    # assert: every FQN referenced in any document exists in the graph
    # assert: Mermaid diagrams (where present) parse as valid Mermaid syntax

def test_graph_no_content_embedded():
    # for the JGF backend after a full scan-enrich-synthesize:
    # assert: graph file does not contain distinctive method-body text from any source file
    # assert: graph file does not contain distinctive spec text from any spec
    # assert: graph file does not contain distinctive summary text or Markdown headings

def test_idempotent_rerun(mocked_llm):
    # run scan-enrich-synthesize once
    # capture LLM call count
    # run scan-enrich-synthesize again (same source, no changes)
    # assert: enrich made zero new LLM calls (all cached)
    # assert: synthesize made zero new LLM calls (all summaries cached)
    # assert: output Markdown files are byte-identical (reproducibility)

def test_backend_parity():
    # run scan against the fixture with --backend json
    # run scan against the fixture with --backend neo4j
    # assert: node counts match
    # assert: edge counts match by kind
    # assert: stereotype distributions match
    # for a sample of nodes, assert structural fields are equivalent
```

```python
# tests/integration/test_user_project.py
@pytest.fixture
def user_project_path():
    path = os.environ.get("CODE_ANALYZER_TEST_PROJECT")
    if not path:
        pytest.skip("CODE_ANALYZER_TEST_PROJECT not set")
    return Path(path)

def test_scan_user_project(user_project_path):
    # scan
    # assert: at least one ModuleNode
    # assert: at least one CONTROLLER stereotype
    # assert: at least one SERVICE stereotype
    # assert: at least one REPOSITORY stereotype
    # assert: at least one method marked is_generated=True (since Lombok is used)
    # assert: SourceStore populated, hashes recorded

def test_enrich_user_project(user_project_path, mocked_llm):
    # enrich (mocked LLM)
    # assert: all non-generated, non-trivial methods have spec_hash
    # assert: confidence scores populated
    # assert: audit ran on sampled methods
    # assert: cost report sums correctly

def test_user_project_full_pipeline_live_llm(user_project_path):
    # only runs when ANTHROPIC_API_KEY is set and --live-llm flag passed
    # full scan-enrich-synthesize against user's project
    # assert: pipeline completes without crashing
    # assert: at least one module document produced
    # assert: system-overview.md produced
    # assert: cost report generated
    # this test is the developer's manual quality check for output sensibility
```

### 7.4 LLM mocking in tests

Use `respx` to mock the Anthropic SDK's HTTP layer. Three fixtures are needed; place them in `tests/conftest.py` so they're shared across the test suite.

**`mocked_llm_enrichment` fixture.** Intercepts requests to `https://api.anthropic.com/v1/messages` and returns a tool-use response invoking `submit_method_spec` with a syntactically valid `MethodSpec` JSON body. The fixture should generate the spec dynamically from the request (so the returned `method_fqn` matches what was requested) and populate confidence scores deterministically (default: all HIGH unless the request includes a flag indicating otherwise). The fixture also generates plausible `inputs`, `outputs`, `purpose`, and `business_logic_summary` strings derived from the requested method's FQN.

**`mocked_llm_audit` fixture.** Returns a tool-use response invoking `submit_audit_result` with `accurate: true` by default. A parameter on the fixture allows tests to inject failure rates: `mocked_llm_audit(failure_rate=0.2)` returns 20% audit failures randomly. Tests that exercise the audit threshold logic use this to simulate quality issues.

**`mocked_llm_synthesis` fixture.** Returns a text completion response containing valid Markdown for the requested synthesis level. Like the enrichment fixture, the response is generated dynamically from the request to ensure FQN references in the output match the input's classes/methods. The fixture generates valid Mermaid blocks where the prompt requests them.

All three fixtures use `respx.mock(base_url="https://api.anthropic.com")` and pass-through any unmocked URLs. They are activated per-test by including the fixture name in the test signature. The fixtures track the count of requests they handle so tests can assert "exactly N LLM calls were made" — this is what enables the cache-hit assertions in re-run tests.

For tests that need the real Anthropic API (only `test_user_project_full_pipeline_live_llm`), no mock fixture is used; the test is gated on `ANTHROPIC_API_KEY` being set and a `--live-llm` pytest CLI flag.

---

## 8. jQAssistant integration

### 8.1 What jQAssistant gives you

jQAssistant scans compiled `.class` files and produces a Neo4j-shaped graph (in jQAssistant's own embedded Neo4j or via report plugins). Nodes include `:Type` (classes/interfaces), `:Method`, `:Field`, `:Annotation`, `:Value`, `:Parameter`, plus relationship types like `DECLARES`, `INVOKES`, `READS`, `WRITES`, `EXTENDS`, `IMPLEMENTS`, `OF_TYPE`.

### 8.2 What jQAssistant does NOT give you

- Maven module structure (jQAssistant scans bytecode, not POMs). You parse POMs separately to discover modules and dependencies.
- Spring stereotypes as first-class facts. You compute stereotypes from annotation FQNs after extraction.
- REST request mappings as parsed values. You parse `@GetMapping`, `@PostMapping`, etc. attributes from annotation values.
- Source line ranges directly. jQAssistant produces line numbers for methods; you use these to extract source text from the SourceStore.

### 8.3 Multi-module orchestration

For multi-module projects, scan each compiled module's `target/classes` directory in turn. Use a shared jQAssistant store across all modules' scans (so cross-module references resolve naturally in the graph). Use `--reset` only on the first scan; subsequent scans accumulate.

After all modules are scanned, run Cypher queries against the accumulated store to extract:
- All `:Type` nodes with their annotations
- All `:Method` nodes with their annotations and line ranges
- All `:Field` nodes with their annotations
- All `INVOKES` relationships
- All `EXTENDS` and `IMPLEMENTS` relationships
- All annotation values (for parsing `@GetMapping(path="...")` etc.)

Translate these to our Pydantic models. Attribute every node to its owning Maven module by matching the class's package or compiled location to the module's relative path.

### 8.4 Cypher queries for extraction

Specific queries to run (each is run once after all modules are scanned):

```cypher
-- Classes with stereotype-relevant annotations
MATCH (t:Type)
OPTIONAL MATCH (t)-[:ANNOTATED_BY]->(a:Annotation)
RETURN t, collect(a) as annotations

-- Methods with line ranges and annotations
MATCH (m:Method)<-[:DECLARES]-(t:Type)
OPTIONAL MATCH (m)-[:ANNOTATED_BY]->(a:Annotation)
OPTIONAL MATCH (m)-[:HAS_PARAMETER]->(p:Parameter)
RETURN m, t, collect(a) as annotations, collect(p) as parameters

-- Method invocations
MATCH (caller:Method)-[i:INVOKES]->(callee:Method)
RETURN caller, callee

-- Field accesses
MATCH (m:Method)-[r:READS|WRITES]->(f:Field)
RETURN m, f, type(r) as access_type

-- Inheritance and interfaces
MATCH (sub:Type)-[:EXTENDS]->(super:Type) RETURN sub, super
MATCH (impl:Type)-[:IMPLEMENTS]->(intf:Type) RETURN impl, intf

-- Annotation attribute values
MATCH (a:Annotation)-[:HAS_VALUE]->(v:Value)
RETURN a, v
```

### 8.5 Maven POM parsing for module structure

Parse POMs separately using Python's XML libraries (or `lxml`). For each POM:
- Read `<groupId>`, `<artifactId>`, `<version>`, `<packaging>`.
- Read `<modules>` to discover child modules (recursively).
- Read `<dependencies>` and identify sibling dependencies (those whose groupId matches the parent's groupId).

Run `mvn help:effective-pom` per module if property substitution is needed (typically yes, because real projects use `${project.version}` and similar).

### 8.6 Error handling

If `mvn compile` fails for a submodule, log the failure clearly, skip that module's scan (continue with others), and include the failure in the verification report. Do not silently proceed as if the module succeeded.

If `jqassistant.sh` is not on PATH, fail the scan immediately with a clear error message including a link to jQAssistant installation docs.

If a Cypher query returns malformed data (e.g., a method with no line range), log a warning with full context, skip that method, and include it in the verification report. Do not silently produce broken graph data.

---

## 9. The enrichment prompt

Start with this template and iterate against your fixtures:

```
SYSTEM:
You are analyzing a single Java method to produce a structured specification
with graded confidence scores. You will produce your output by calling the
submit_method_spec tool with arguments matching the MethodSpec schema. You
must ground every claim in the provided source code. Do not invent
preconditions, behaviors, or contracts that are not visible in the code.

For each field in the spec, assign a confidence score:
- HIGH: the source directly and unambiguously supports the claim.
- MEDIUM: the source supports the claim but requires interpretation, or the
  claim is consistent with the source but not fully determined by it.
- LOW: the claim is your best interpretation but the source is ambiguous,
  incomplete, or relies on context not provided.

When information is not determinable from the source, set the field's
value to a brief 'unclear' marker and confidence to LOW. Do not produce
plausible-but-unsupported claims at MEDIUM or HIGH confidence.

USER:
## Method to analyze

Class: {class_fqn}
Class stereotype: {spring_stereotype}
Class doc comment: {class_javadoc or "none"}
Containing module: {module_coordinate}

Source:
```java
{method_source}
```

## Annotations on this method
{method_annotations}

## Callers (one hop)
{caller_summaries}

## Callees (one hop, with their already-enriched specs where available)
{callee_summaries}

## Cross-module context
{cross_module_note}     # populated when this method is called from or calls
                        # methods in a different Maven module

## Output guidance
Call the submit_method_spec tool with arguments matching the MethodSpec
schema, including confidence scores per field. Keep the value of `purpose`
to one or two sentences. Keep `business_logic_summary` to one paragraph.
The `inputs` and `outputs` fields must reference parameter and return types
from the actual signature shown in the source. If this method participates
in cross-module behavior, add 'cross-module' to the flags array.
```

**Source assembly.** The prompt builder fetches `{method_source}` via `source_store.get_method_source(class_node.source_hash, method.source_start_line, method.source_end_line)`. Class Javadoc is extracted from `source_store.get_file(class_node.source_hash)` by reading the comment block immediately before the class declaration line.

**Anthropic SDK usage.** Use `client.messages.create(...)` with `system` as a top-level parameter and a single `user` message. Define a tool named `submit_method_spec` whose `input_schema` is `MethodSpec.model_json_schema()`. Pass `tools=[submit_method_spec_tool]` and `tool_choice={"type": "tool", "name": "submit_method_spec"}` to force tool invocation. Parse the tool input as `MethodSpec.model_validate(tool_use_block.input)`. On Pydantic validation failure, retry once with the validation error in a follow-up user turn; if it fails again, raise.

**Mock responses.** Tests use `respx` to mock the Anthropic SDK's HTTP layer. Mocks return responses with `tool_use` content blocks whose `input` is valid `MethodSpec` JSON with confidence scores populated.

---

## 10. The audit prompt

After bulk enrichment, the auditor samples specs and verifies them. One audit call per sampled spec:

```
SYSTEM:
You are auditing a method specification for accuracy. You will be given:
1. The Java source code of a method.
2. A previously-generated specification of that method.

Your task is to determine whether the specification accurately describes
the source. A spec is "accurate" if every claim in it is supported by the
source code, with appropriate confidence calibration. A spec is
"inaccurate" if it contains claims contradicted by the source, claims
that the source doesn't support at the stated confidence level, or
omissions of obvious behavior.

Call the submit_audit_result tool with:
- accurate: true | false
- rationale: one or two sentences explaining your judgment
- specific_issues: list of specific claims in the spec that are problematic
  (empty if accurate)

USER:
## Method source
```java
{method_source}
```

## Spec to audit
{spec_json}

## Audit
Call submit_audit_result with your judgment.
```

The auditor processes specs in random sampled order. For each, it makes the audit LLM call, records the result on the method node (via `update_node`), and contributes to the audit report.

---

## 11. The synthesis prompts (cascading)

The synthesis stage uses different prompts at different levels of the hierarchy. Each level synthesizes from the level below it.

### 11.1 Per-class summary prompt

```
SYSTEM:
You are producing a summary of a Java class for both human engineers and
AI systems. The summary will be used as input to higher-level (per-module,
per-package, per-system) synthesis.

For human consumers: write clear narrative prose describing what this class
does, its role in the architecture, and how its methods work together.

For AI consumers: include explicit structural elements:
- The class's FQN as the heading.
- Spring stereotype (controller, service, repository, etc.) explicitly named.
- A list of public methods with FQNs and one-line purposes (drawn from method specs).
- A list of dependencies (other classes this class uses or extends).

Reference only methods, classes, and modules present in the input. Never
invent components.

**Confidence handling.** Each method spec you receive carries graded
confidence per field (HIGH, MEDIUM, LOW). When summarizing the class:
- For HIGH-confidence claims, state them as fact.
- For MEDIUM-confidence claims, state them but with hedging language
  ("appears to", "based on the source").
- For LOW-confidence claims, omit them or note the uncertainty
  ("the source is unclear about ...").

USER:
## Class
FQN: {class_fqn}
Stereotype: {stereotype}
Annotations: {annotations}
Extends: {extends_fqn}
Implements: {implements_fqns}

## Methods (with their enriched specs and confidence scores)
{method_specs}    # array of MethodSpec JSON, including confidence per field

## Output
Produce a Markdown summary of the class in the format:

### {class_fqn}

**Stereotype:** {stereotype}

(one or two paragraphs of narrative description, with appropriate hedging
on lower-confidence claims)

**Public methods:**
- `{methodFqn1}` — {one-line purpose}
- `{methodFqn2}` — {one-line purpose}

**Dependencies:** {list of FQNs of other classes this depends on}

(If applicable: a brief note on cross-module relationships)
```

### 11.2 Per-package summary prompt (for modules with many classes)

**When package-level summaries kick in.** The package level activates when a module has more classes than the configured threshold (default: 30 classes; configurable via `synthesis.package_threshold` in the TOML config). Below this threshold, the per-module document is generated directly from class summaries and the package level is skipped entirely. The 30-class threshold is calibrated for what fits coherently in a single LLM context for module-level synthesis; smaller modules don't benefit from the additional level. Modules above the threshold get an intermediate per-package level so the per-module synthesis prompt receives ~5-10 package summaries instead of >30 class summaries.

The check is per-module: in a multi-module project, some modules may use the package level while others skip it. The synthesizer logs the decision per module so the user can see which path each module takes.

```
SYSTEM:
You are summarizing a Java package within a Maven module. You will receive
summaries of all classes in this package. Produce a package-level summary
that describes what this package's collective purpose is, what its key
classes are, and how they relate.

Reference only classes present in the input. Never invent classes.

USER:
## Package
FQN: {package_fqn}
Containing module: {module_coordinate}

## Classes in this package (with their summaries)
{class_summaries}

## Output
Produce a Markdown summary in the format:

### Package: {package_fqn}

(one or two paragraphs describing the package's purpose)

**Key classes:**
- `{class_fqn1}` — {brief role description}
- `{class_fqn2}` — {brief role description}

**Relationships within this package:**
(brief description of how the classes work together)
```

### 11.3 Per-module document prompt

**Prompt-builder data assembly.** The synthesis prompt builder for module documents queries the graph for the data needed by the prompt:

- `class_summaries` (or `package_summaries` if module is above the threshold): retrieved from `SummaryStore.get_class(...)` or `SummaryStore.get_package(...)` for each class/package in the module.
- `depends_on_list`: from `graph.get_edges(source=module.id, kind="DEPENDS_ON")`. The reason for each dependency is derived from the most prominent class-level usage observed (e.g., "imports types from this module's domain package").
- `cross_module_calls`: from `graph.get_edges(kind="INVOKES")` filtered to edges where the source method's owning module is this module and the target method's owning module is different. For each such edge, query the source method's spec (purpose field) for the one-line purpose.
- `rest_endpoints`: from method nodes in this module that have non-null `request_mapping`, joined with their handler class.

The prompt-builder is implemented in `synthesis/prompt_builder.py`. Each level of the cascade has its own builder function; they share helpers for querying common patterns.

```
SYSTEM:
You are producing structured Markdown documentation for a Java Spring Boot
Maven module. The document serves two consumers: human engineers and AI
systems. Your output must serve both.

For human consumers: write clear narrative prose that builds a mental model
of what the module does and how its parts fit together.

For AI consumers: include explicit structural elements:
- Reference every class and method by its fully-qualified name on first
  mention.
- Enumerate public API surfaces explicitly: list every REST endpoint with
  its HTTP method, path, and handler method FQN; list every public service
  method with its FQN and one-line purpose.
- List inter-module relationships explicitly with module coordinates.
- Include Mermaid diagrams where they aid understanding (class relationships,
  request flows, dependency graphs).

Reference only classes, methods, and modules present in the provided
context. Do not invent components. Hallucinated references are the failure
mode that degrades both consumers.

USER:
## Module
Coordinate: {module_coordinate}
Packaging: {packaging}
Relative path: {relative_path}

## Class summaries (or package summaries, for large modules)
{summaries}    # array of class summaries OR package summaries

## Inter-module dependencies
{depends_on_list}    # other module coordinates this depends on, with reasons

## Cross-module method calls
{cross_module_calls}    # caller FQN → callee FQN with one-line purpose

## REST endpoints (extracted from controllers in this module)
{rest_endpoints}    # method, path, handler FQN

## Output
Produce a Markdown document with these sections:

# Module: {module_coordinate}

## Purpose
(One or two paragraphs of narrative prose)

## Components

### Controllers
(For each, with FQN heading, purpose, and handler list. Omit section if no controllers.)

### Services
(For each, with FQN, purpose, public methods. Omit if none.)

### Repositories
(For each, with FQN, purpose, persisted entities. Omit if none.)

### Other components
(Configurations, utility classes. Omit if none.)

## Architecture diagram

```mermaid
{generate a class-relationship diagram showing how the components in this
module connect, using actual FQNs}
```

## Dependencies on other modules
(List with explicit module coordinates and one-sentence reasons.)

## Cross-module interactions
(List of caller FQN → callee FQN with one-line purposes. Omit if none.)

## Public API
(For each REST endpoint: method, path, handler FQN, request/response shape.
For each significant public service method: FQN, purpose. Or "no public API"
if applicable.)
```

### 11.4 Per-subsystem summary prompt (for repos with many modules)

**When subsystem-level summaries kick in.** The subsystem level activates when the repository has more modules than the configured threshold (default: 10 modules; configurable via `synthesis.subsystem_threshold` in the TOML config). Below this threshold, the system overview is generated directly from module documents and the subsystem level is skipped entirely. The 10-module threshold is calibrated for what fits coherently in a single LLM context for system-overview generation; smaller repos don't benefit from the additional level.

**Subsystem clustering algorithm.** The MVP uses a deterministic naming-prefix heuristic to cluster modules into subsystems. The algorithm is:

1. Extract the artifactId of each module (e.g., `billing-tax`, `billing-invoice`, `payment-gateway`).
2. Split each artifactId by hyphen and take the first segment as the candidate subsystem prefix (`billing`, `billing`, `payment`).
3. Group modules sharing the same prefix into a subsystem; the subsystem's identifier is the prefix.
4. Modules whose prefix is shared by only one module are placed in a special "miscellaneous" subsystem (or, if there are several such isolated modules, in their own single-module subsystems).
5. The clustering result is logged so the user can see which modules clustered into which subsystems.

This algorithm is simple, deterministic, and matches typical Spring Boot Maven conventions (where related modules share an artifactId prefix). It does not require graph-theoretic analysis or LLM judgment. If the user's project doesn't follow this convention (e.g., all modules have unique unrelated names), the heuristic produces single-module "subsystems" that effectively collapse the level — which is acceptable because system overview synthesis from module documents directly is the same operation.

**Configuration.** The TOML config supports overriding the clustering algorithm with an explicit module-to-subsystem mapping (`synthesis.subsystem_overrides`) for projects where the naming heuristic doesn't fit. This is an opt-in feature; the default is the prefix heuristic.

```
SYSTEM:
You are summarizing a subsystem within a larger Spring Boot codebase. A
subsystem is a cluster of related Maven modules. You will receive
summaries (or full documents) of the modules in this subsystem.

Reference only modules and components present in the input.

USER:
## Subsystem
Identifier: {subsystem_id}
Modules in this subsystem: {module_coordinates}

## Module documents (or summaries)
{module_docs}

## Inter-subsystem dependencies
(other subsystems this one depends on, with reasons)

## Output
Produce a Markdown summary describing what this subsystem does, what its
key modules are, and how they collaborate. Include a Mermaid dependency
diagram showing the modules within this subsystem.
```

### 11.5 System overview prompt

```
SYSTEM:
You are producing a top-level overview of an entire Spring Boot codebase.
You will receive either module documents (for small repos) or subsystem
summaries (for larger repos). Produce an executive-level overview that a
new engineer or AI agent could read to understand the codebase's overall
shape.

**Confidence handling at the system level.** Each input you receive
(module document or subsystem summary) carries a rolled-up confidence.
For modules or subsystems whose documentation is largely LOW-confidence,
treat them more cautiously — describe their structural role
(stereotype, dependencies) but caveat any business-logic claims. Modules
or subsystems with HIGH-confidence documentation can be described more
authoritatively. Do not omit low-confidence modules from the overview;
the user needs to know they exist. Do summarize them with the appropriate
hedging.

USER:
## Repository
{repository_metadata}

## {Module documents | Subsystem summaries}
{inputs}     # each input includes its rolled-up confidence

## All inter-module dependencies (full graph)
{full_dependency_graph}

## Output
Produce a Markdown system overview with:

# System Overview: {repo_name}

## Purpose
(What this codebase does, in business terms. Where the inputs include
mostly HIGH-confidence content, state confidently. Where MEDIUM or LOW,
hedge appropriately.)

## Major subsystems / modules
(Brief description of each, with link to its document. Note confidence
where it materially affects how readers should treat the description.)

## Architecture diagram

```mermaid
{a top-level dependency diagram showing all modules or subsystems and their
relationships}
```

## Key patterns and conventions
(Architectural patterns observed across the codebase: layering, DI patterns,
data flow patterns. Grounded in what's actually visible in the modules.
Limit this section to patterns observable in HIGH and MEDIUM confidence
inputs; don't generalize from LOW-confidence material.)

## Central modules
(Modules with the highest in-degree or out-degree, with brief explanation
of why they matter.)
```

### 11.6 Mermaid generation discipline

Mermaid syntax must be valid (parseable by a Mermaid renderer). The synthesis prompts instruct the LLM to produce Mermaid blocks fenced with ` ```mermaid ` and ` ``` `. The synthesizer extracts each Mermaid block, validates it, and either includes it in the document if valid or excludes it with an explanatory note if invalid.

**Validation strategy.** For the MVP, use a simple structural validator implemented in `synthesis/mermaid.py` that checks: (a) the diagram opens with a valid diagram-type declaration (`graph`, `flowchart`, `classDiagram`, `sequenceDiagram`, etc.); (b) braces, parentheses, and square brackets are balanced; (c) arrow syntax is well-formed (`-->`, `--`, `-.->`, etc., not malformed); (d) node identifiers don't contain illegal characters. This is not a full Mermaid parser but catches the most common LLM mistakes. Full parsing via Node.js subprocess is out of scope for the MVP — the structural validator is sufficient given how often validation is needed.

**Retry-and-fallback flow.** If a Mermaid block fails validation: log the failure with full context (prompt version, generated content, validator error), retry the synthesis call once with a follow-up message including the validator error, and check again. If the retry also fails, write the document without that specific Mermaid block, replacing it with a Markdown note: "*A diagram was attempted here but generated invalid Mermaid syntax; see logs for details.*" The document continues without the diagram. This is preferable to producing a Markdown file that won't render in any viewer because of one bad diagram.

**Document structure for separability.** The synthesis prompt should produce the textual document and the diagram blocks separately enough that an invalid diagram can be removed without breaking the document. In practice this means the prompt asks the LLM for the text first, then a separate "now produce a Mermaid diagram showing X" block. The synthesizer assembles them and validates the diagram block in isolation.

---

## 11.7 What you will NOT build

The MVP scope is fixed. The following are explicitly out of scope. If you find yourself adding any of these, stop and tell me before continuing.

**Out-of-scope features (deferred to Phase 2 or later):**

- **Capability identification.** Tracing from REST entry points through all participating methods to identify business capabilities like "Process Customer Refund." The MVP describes structure and per-method behavior; it does not synthesize end-to-end capability flows.
- **Cross-artifact federation.** Scanning multiple repositories and resolving cross-repo references in a unified graph. The MVP processes one repository per run.
- **MyBatis XML scanning.** Parsing `<select>`, `<insert>`, `<update>`, `<delete>` from mapper XML files. The MVP processes Java source only.
- **Stored procedure analysis.** Database-side logic is invisible to the analyzer.
- **JSP, Thymeleaf, or any view-template analysis.** This is a backend-focused tool.
- **Property file or YAML configuration analysis.** `application.properties` and `application.yml` are not parsed even though they affect runtime wiring.
- **Brownfield governance.** Flagging code as buggy, workaround, unintended, or low-quality. The MVP describes what code does, not opinions about whether that's correct.
- **Review workflow.** No human review status on specs (beyond the audit phase's automated pass/fail), no CLI commands for reviewing or approving specs, no gating of synthesis based on review state.
- **Vector embedding-based retrieval (classic GraphRAG).** The MVP uses hierarchical structural traversal for synthesis, not learned similarity. No embedding model, no vector store, no similarity search.
- **Real-time IDE integration.** Offline batch only.
- **Web UI.** CLI only; output is Markdown files for human and AI consumption.
- **Plugin architecture.** The MVP is a focused monolith. Plugin extensibility is speculative until concrete Phase 2 features demand it.
- **Custom user-provided prompt templates.** The default prompts are the product. User-customizable prompts is a Phase 2 conversation.
- **Parallel/concurrent enrichment.** The enricher processes methods sequentially. Parallelism is a focused optimization for later if throughput becomes a bottleneck; doing it correctly requires rate-limit handling, ordering guarantees, and observability that the MVP doesn't need yet.

**Out-of-scope architectural choices:**

- **No alternative static analyzers.** jQAssistant is the only structural scanner. Don't add Spoon, JavaParser, or anything else as a fallback.
- **No alternative LLM providers in the MVP.** The Anthropic API is the only provider. The `LLMClient` is designed to support pluggable providers in the future, but only the Anthropic implementation is built.
- **No third graph backend.** Neo4j and JGF are the only backends. Don't add SQLite, in-memory only, or anything else.
- **No additional storage layers.** SourceStore, SpecStore, SummaryStore, plus Markdown on disk. Don't add a "results store" or "report cache" or similar — the existing layers cover what's needed.

**Things you might be tempted to add but shouldn't:**

- A "smart mode" that uses a cheaper model for trivial methods and an expensive model for complex ones. This is an optimization without proven need; the trivial-method detector handles the obvious case (skip them entirely).
- A web dashboard for viewing results. The output is Markdown; a viewer is a Markdown viewer.
- Speculative caching beyond the content-addressed stores. The stores are the cache.
- Configuration profiles ("dev", "ci", "production"). The TOML config plus environment variables is sufficient.
- Self-modifying prompts that "learn" from prior runs. The prompts are versioned and stable.

If a capability seems valuable but isn't on the in-scope list, surface the question explicitly rather than adding it. We'll either decide it's worth expanding scope (rare) or defer it to Phase 2 (likely).

---

## 12. Build order

Two passes. After each step, all integration tests run; do not proceed if they fail. Pass 1 ends with a real, working production-quality pipeline. Pass 2 hardens it for harder edge cases.

### Pass 1: minimal real pipeline at production-quality scope

**Step 1: Project scaffolding, logging, synthetic fixture**
- Create `pyproject.toml` with the dependencies from section 3.
- Create the directory structure from section 4 with empty `__init__.py` files.
- Implement `logging_config.py`: `structlog` with two output processors (JSON to file, Rich to console). `--verbose`/`-v` and `--debug`/`-vv` flags as global Typer options.
- The CLI's `main.py` initializes logging, creates `output/logs/`, opens a new `run-<ISO-timestamp>.log.jsonl`, registers stdout console rendering. First log entry is "run.started" with config snapshot.
- Implement `reporting/cost_tracker.py`: subscribes to LLM call events, maintains running totals (tokens, estimated cost), provides projection check methods.
- Create `multimodule-fixture/` per section 7.1. Verify `mvn compile` succeeds.
- Create both integration test files as skeletons.
- Verify `uv sync`, `pytest`, `code-analyzer --help` all work. Confirm log file appears in `output/logs/`.

**Step 2: jQAssistant integration spike**
- Document jQAssistant installation in README. Verify `jqassistant.sh --version`.
- Manually run jQAssistant against fixture's compiled classes. Verify Neo4j store contains nodes for both modules.
- Connect to jQAssistant's Neo4j from Python; run a Cypher query returning artifacts.
- Decide: embedded server mode vs report-plugin output. Document the decision.
- This is a spike — no production code yet.

**Step 3: Graph data model, both backends, content stores**
- Implement Pydantic models in `graph/models.py` per section 5. Method nodes have no source_text, no embedded MethodSpec; they have source_start_line, source_end_line, spec_hash (None initially), and audit_status.
- Implement `GraphStore` Protocol in `graph/store.py` per section 5.4.
- Implement `JsonGraphStore` in `graph/json_store.py` using NetworkX in-memory + JGF serialization.
- Implement `Neo4jGraphStore` in `graph/neo4j_store.py` using the neo4j Python driver. Both backends pass the same Protocol-conformance unit tests.
- Implement `SourceStore` in `graph/source_store.py` per section 5.5.
- Implement `SpecStore` in `graph/spec_store.py` per section 5.6 with the spec_hash definition.
- Implement `SummaryStore` in `graph/summary_store.py` per section 5.7 with three sub-namespaces (class, package, subsystem).
- Unit tests for each store. Backend parity test: same data written to both, retrieved equivalently.
- Document Neo4j Desktop setup in README. The setup section must cover: (1) downloading and installing Neo4j Desktop from neo4j.com/download (link to current download page); (2) creating a new Project in Neo4j Desktop; (3) creating a new local DBMS within the project, choosing Neo4j version 5.x (latest stable), setting the password, and starting it; (4) noting the bolt URL (typically `bolt://localhost:7687`) and the credentials; (5) configuring `code-analyzer` via `config.toml` and `NEO4J_PASSWORD` environment variable; (6) verifying connectivity with `code-analyzer scan ./multimodule-fixture --backend neo4j` and inspecting via Neo4j Browser; (7) troubleshooting common issues (Neo4j won't start, port conflict, authentication errors).

**Step 4: Multi-module Maven scanner with generated-method detection**
- Implement `scanner/maven.py`: parse POMs, discover reactor, run `mvn help:effective-pom`, extract sibling dependencies.
- Implement `scanner/compile.py`: invoke `mvn compile`, parse output for compile success/failure per module.
- Implement `scanner/jqassistant.py`: invoke jQAssistant per module, accumulate in shared store.
- Implement `scanner/cypher_queries.py` with section 8.4 queries.
- Implement `scanner/translator.py`: jQA results → Pydantic models, with stereotype recognition, request mapping parsing, dependency edge construction.
- Implement `scanner/source_loader.py`: write source files to SourceStore, record hashes on ClassNodes.
- Implement `scanner/generated_detector.py` per the appendix: handle Lombok class-level annotations, JPA metamodel, generic @Generated, synthetic-flag fallback. Set is_generated and generated_by on method nodes.
- Wire into `cli/scan_cmd.py`. Add scan-stage logging and the verification report.
- Implement `cli/export_cmd.py` and `cli/import_cmd.py` for moving graphs between backends.
- Run `code-analyzer scan ./multimodule-fixture --backend neo4j` and `--backend json`. Inspect outputs. Verify both produce equivalent data.
- Update `test_multimodule_fixture.py` to assert all structural claims plus generated-method detection.
- Run `code-analyzer scan $CODE_ANALYZER_TEST_PROJECT --backend neo4j`. Update `test_user_project.py` for property-based assertions.

**Step 5: Real LLM enrichment with confidence scoring**
- Implement `llm/client.py` with `LLMClient` per section 6.8: `complete_with_tool` and `complete_text`. Both return (response, metadata).
- Implement `enrichment/walker.py`: graph traversal in caller-depth order.
- Implement `enrichment/prompt_builder.py` per section 9: build enrichment prompts with class context, callers, callees, cross-module annotation. Fetch source via SourceStore.
- Implement `enrichment/enricher.py`: per-method workflow per section 5.6 enrichment workflow, including the cached/rebound/fresh logic. Skip is_generated and is_trivial methods.
- Wire into `cli/enrich_cmd.py`. Add enrichment-stage logging with cost tracking.
- Implement cost tracking integration: every LLM call updates cost_tracker. `--max-cost` aborts cleanly. `--dry-run` projects cost without LLM calls per section 6.7.
- Set up `respx` mocks returning valid MethodSpec JSON with confidence scores.
- Run `code-analyzer enrich --backend json` against fixture (mocked). Verify spec_hash set, specs in SpecStore, confidence scores populated.
- Run `--live-llm` against fixture. Inspect specs. Iterate prompt for grounding quality.
- Run `--live-llm` against user's project. Iterate prompt.
- **Note on completeness.** Step 5 produces enriched specs but does not yet satisfy Constitution Principle III (grounded specifications with audit-based verification). The audit phase comes in step 6. Don't declare Principle III satisfied until step 6 lands. Don't ship pass 1 with step 5 alone.

**Step 6: Audit phase**
- Implement `enrichment/auditor.py` per section 10: sample newly-generated specs (specs whose `audit_status` is None), audit each via second LLM call, record audit_status on method nodes.
- Implement audit threshold logic: compute pass rate at end of audit, compare against `--audit-warn-threshold` and `--audit-fail-threshold`, emit appropriate warnings or mark the run as audit-failed.
- Wire into enricher (runs after main loop, default 10% sampling per `--audit-ratio`) and into standalone `cli/audit_cmd.py` (default 100% sampling, with `--re-audit` flag for already-audited specs).
- Add audit-stage logging and the audit report per section 6.10.
- Synthesizer reads the audit-failed marker; refuses to run without `--force` if the most recent enrichment failed audit.
- Tests: mocked auditor returning pass/fail with configurable failure rate. Verify sampling, audit_status updates, threshold logic at warn and fail boundaries, audit report generation, synthesizer's refusal behavior.
- Run `--live-llm` audit against fixture. Inspect failed audits if any. Iterate audit prompt.

**Step 7: Class summaries and module synthesis**
- Implement `synthesis/class_summary.py` per section 11.1: build prompt, call LLM, parse, store in SummaryStore.
- Implement `synthesis/module_doc.py` per section 11.3: build prompt with class summaries, generate per-module Markdown including Mermaid.
- Implement `synthesis/mermaid.py`: helpers for generating Mermaid syntax strings, plus a Mermaid syntax validator.
- Implement `synthesis/synthesizer.py`: orchestrate class → module synthesis. Skip aggregator modules — defined precisely as modules whose `packaging` field equals `"pom"`. These exist to aggregate child modules in the Maven reactor and contain no compilable code; synthesizing a document for them would produce empty content.
- Implement `synthesis/writer.py`: filesystem output to `output/docs/modules/<safe-coord>/architecture.md`.
- Wire into `cli/synthesize_cmd.py`. Add synthesis logging.
- Tests: verify per-module documents produced, Mermaid valid, FQN references all resolve to real graph nodes.
- Run live against fixture. Iterate prompts.

**Step 8: Cascading levels — package, subsystem, system overview**
- Implement `synthesis/package_summary.py` per section 11.2: triggered when a module has more classes than `synthesis.package_threshold` (default 30). Reads class summaries from the SummaryStore, produces package summaries, stores them.
- Implement `synthesis/subsystem_summary.py` per section 11.4: deterministic naming-prefix clustering of modules into subsystems. Triggered when the repo has more modules than `synthesis.subsystem_threshold` (default 10). Optional `synthesis.subsystem_overrides` config for explicit module-to-subsystem mapping.
- Implement `synthesis/system_overview.py` per section 11.5: top-level overview from module docs (when subsystem level is skipped) or subsystem summaries (when it activates).
- Update `synthesizer.py` to orchestrate the full cascade. Decision logic is per-module for package level, repo-wide for subsystem level. Log the decisions.
- Update synthesis logging to show hierarchical progress, including which modules use the package level and how modules cluster into subsystems.
- Tests: synthesis adapts to project size correctly (synthetic fixture skips both package and subsystem levels; verify); content addressing works at every level (re-running with no changes makes zero LLM calls); the fixture's small size means class summaries flow directly into module documents and module documents into the system overview.
- Run live against fixture (collapsed hierarchy). Run live against user's project (full hierarchy if large enough — the production library should trigger both package and subsystem levels). Iterate prompts at every level.

**Step 9: End-to-end integration**
- Implement `cli/run_all_cmd.py`: scan + enrich + synthesize with sensible defaults.
- Implement `cli/cost_cmd.py`: cost reporting from log files.
- Add a final verification report covering the full pipeline.
- Run end-to-end against fixture, both backends, mocked LLM.
- Run end-to-end against fixture with `--live-llm`. Inspect output quality.
- Run end-to-end against user's project with `--live-llm`. Inspect output quality. This is the user's manual go/no-go for shipping pass 1.

### Pass 2: production hardening

**Step 10: Generated-method detection hardening + trivial detection**
- Refine `generated_detector.py` for harder cases discovered during pass 1: MapStruct (`@Generated` on the impl class), JPA metamodel (class names ending in `_`), more Lombok variants. The basic Lombok cases already work from pass 1; this step is for the long tail.
- Implement trivial-method detection: getters and setters that survived generated detection (e.g., manually-written trivial accessors). Mark as is_trivial=True; enricher skips them.
- Tests: classify methods on user's project; user reviews misclassifications; iterate heuristics.

**Step 11: Checkpointing and explicit resume**
- Implement explicit checkpoint files for enrichment and synthesis. Beyond the implicit recovery via content-addressed stores, write progress checkpoints so the user can see "this run was at module X, method Y" if it crashes.
- Add `--resume` flag for explicit resume from checkpoint (orthogonal to the automatic content-addressed recovery).
- Tests: simulated mid-run crash, verify resume.

**Step 12: Backend parity verification report**
- Run the full pipeline against both backends. Produce a parity verification report comparing graph structure, spec coverage, summary coverage, and output equivalence.
- Both backends already work from step 3; this step formalizes the parity verification as a documented, reproducible check.

---

## 13. Success criteria for the MVP

The MVP is complete when all of these hold:

**Architectural correctness:**
- The graph (in either backend) contains no source code text, no MethodSpec content, no summary text, no Markdown content. Verifiable by inspection.
- Both `JsonGraphStore` and `Neo4jGraphStore` pass all integration tests.
- Caller code accesses the graph only through the GraphStore Protocol. No isinstance checks, no backend-specific attribute access outside the implementations.
- The four content stores (SourceStore, SpecStore, SummaryStore, plus Markdown on disk) maintain their layered separation.

**Functional correctness:**
- Scan produces correct structural graphs for both fixtures, with Lombok-generated methods marked.
- Enrichment produces graded confidence scores on every spec.
- Audit phase runs and produces a quality report.
- Synthesis cascade produces appropriate output for project size.
- Mermaid diagrams in output documents use valid syntax.
- Every FQN, class name, method name, and module coordinate referenced in any synthesized document resolves to a real entity in the graph.

**Operational correctness:**
- Re-running the full pipeline on unchanged source produces zero new LLM calls.
- Modifying one method causes only that method's spec to regenerate, plus its class summary and the chain of higher-level summaries that depend on it.
- Mid-run interruption recovers correctly via content-addressed lookup.
- Cost reports accurately reflect token consumption and estimated dollar cost.
- `--max-cost` aborts cleanly when exceeded.
- `--dry-run` produces accurate cost projections.

**Output quality:**
- The Markdown documentation, manually reviewed for both fixtures, is accurate, readable, and serves both human and AI consumers.
- The audit pass rate on the synthetic fixture is ≥95% (the fixture is small enough that the audit covers it well). The audit pass rate on the user's project is at minimum above the warn threshold (90%); ideally ≥95% but this depends on prompt quality and the project's complexity.
- Both human review (read the output and judge it) and structural verification (every FQN in synthesized documents resolves to a real graph node) pass for both fixtures.
- Mermaid diagrams in the output documents pass the structural validator. Where the LLM produced invalid Mermaid that couldn't be fixed by retry, the document contains the explanatory note rather than broken syntax.

**Documentation:**
- README documents jQAssistant installation, Neo4j Desktop setup, environment variables, configuration, and basic usage.
- Console output during runs is informative without being overwhelming.
- Structured log files capture all pipeline events.
- The `--verbose` and `--debug` flags work consistently.

---

## 14. Working agreement with me, the user

### Granularity and pacing

The steps in section 12 are coarse-grained — each step is a multi-day chunk of work spanning many distinct logical units. They are organizational rather than executable. Do not attempt to complete an entire step in one work session.

For each step in section 12, before writing code:

1. Decompose the step into sub-tasks. Each sub-task should be a logical, demonstrable unit of work that takes roughly 30-90 minutes. A good sub-task delivers something concrete: a passing unit test, a working CLI command, a file successfully produced. A bad sub-task is "implement the SourceStore" (too big — multiple capabilities) or "add a docstring" (too small — no observable value).

2. Show me the sub-task list. State what each sub-task delivers and how it will be verified.

3. Wait for my approval of the sub-task breakdown before starting any of them.

For each sub-task, while working:

1. Write the code for that sub-task only. Do not bundle in changes that belong to a future sub-task, even if they seem related.

2. Run the verification.

3. Show me what changed: the diff, the test output, any concrete artifact produced.

4. Wait for my approval before starting the next sub-task.

This pacing is deliberate. I want to follow what the AI is doing closely enough to catch issues early, but not so closely that the conversation becomes ceremonial. 30-90 minute sub-tasks with explicit checkpoints is the rhythm that keeps me engaged.

If a sub-task turns out to be larger than expected mid-implementation, stop and tell me. We'll either accept the larger scope explicitly or split it.

### General disciplines

- Use TDD where it makes sense (data models, hashing, store implementations, generated detector, cost tracker). Use exploratory coding where it makes more sense (prompt iteration, jQAssistant Cypher queries).
- When you hit a question that section 1 through 13 doesn't answer, ask. Don't guess.
- When you hit a problem with jQAssistant, the LLM API, or Neo4j, surface it immediately. Don't paper over it.
- Never silently swallow errors. Every `try/except` either re-raises, logs the error with full context and proceeds with the failure flagged in output, or has an explicit comment justifying why silent recovery is correct in this specific case. `except: pass` is forbidden. `except Exception: pass` is forbidden. Silent fallback values that disguise failures are forbidden. This implements Constitution Principle X.
- When the generated-method detector misclassifies a method on my project, tell me which method and which classification. We'll adjust the heuristics together. Do not silently expand the heuristics.
- Never embed source code text, MethodSpec content, summary content, or Markdown in graph nodes. Source lives in SourceStore, specs in SpecStore, summaries in SummaryStore, Markdown on disk. If you find yourself wanting to put any of these on a node, stop and tell me. This implements Constitution Principle I.
- Never bypass the GraphStore Protocol. Caller code accesses graph data only through Protocol methods. No `isinstance(store, JsonGraphStore)` checks. No reaching into backend-specific attributes. If a Protocol method feels limiting, add a method to the Protocol that both backends can implement. This implements Constitution Principle II.
- Pass 1 produces real LLM-generated specs from step 5 onward. There are no "placeholder specs" we plan to replace later. If you find yourself wanting to write a placeholder, you're doing pass 1 wrong.
- Cost telemetry is not optional. Every LLM call goes through the cost tracker. Every run produces a cost report. The `--max-cost` and `--dry-run` flags must work for every command that makes LLM calls.
- Confidence scoring is not optional. Every spec has graded confidence per field. Synthesis prompts use confidence to decide what to caveat or omit.
- Mermaid output must be validated. If the LLM produces invalid Mermaid, retry once with the parser error; if still invalid, omit the diagram with an explicit note rather than producing broken Markdown.
- Commit at the end of each sub-task with a clear message. Commit at the end of each step in section 12 with a higher-level summary message. Both granularities of commits are useful.
- Run tests before declaring any step complete. The standard is: all tests for components built or modified in this step must pass; previously-passing tests must continue to pass. During early steps, tests for not-yet-built components are obviously skipped or absent — that's expected. Once a component exists and has tests, regressions in those tests block the step from being declared complete. The integration tests are the final gate before declaring all of pass 1 complete.

Begin with step 1. Confirm you've read this document. For step 1, propose a sub-task decomposition (not actual code) and wait for my approval before writing any code.

---

## Appendix: Generated-method detection heuristics

`scanner/generated_detector.py` implements `classify_method(class_node, method_node, annotations) -> tuple[bool, str | None]` returning `(is_generated, generated_by)`. Signals in priority order:

**Strongest — `@Generated` annotation.** If the class or method carries `javax.annotation.processing.Generated`, `javax.annotation.Generated`, or `jakarta.annotation.Generated`, classify as generated. Use the annotation's `value` attribute as `generated_by`; otherwise use `"annotated_generated"`. MapStruct-generated impl classes, JPA metamodel processors, and many Spring annotation processors emit this.

**Lombok signal (handled in pass 1).** If the containing class has `lombok.Data`, `lombok.Value`, `lombok.Getter`, `lombok.Setter`, `lombok.AllArgsConstructor`, `lombok.NoArgsConstructor`, `lombok.RequiredArgsConstructor`, `lombok.Builder`, or `lombok.experimental.SuperBuilder`, AND the method matches a Lombok pattern (getter `get<Field>` or `is<Field>`, setter `set<Field>`, constructor matching field arity, builder method, equals/hashCode/toString), classify as `(True, "lombok")`. Lombok does not emit `@Generated`, so this heuristic is necessary.

**JPA metamodel signal.** If the class name ends in `_` and the class has `@javax.persistence.metamodel.StaticMetamodel` or `@jakarta.persistence.metamodel.StaticMetamodel`, classify the class and all its methods as `(True, "jpa_metamodel")`.

**Synthetic-flag fallback.** If jQAssistant reports `synthetic=true` and none of the above fired, classify as `(True, "unknown_synthetic")`. Catches compiler-generated bridges and lambdas.

**No match.** Classify as `(False, None)`. Treat as user-written.

When uncertain, classify as `unknown_synthetic` rather than misclassifying user code as generated. Misclassifying generated as user-written is a small annoyance (LLM produces a useless spec for a getter); misclassifying user-written as generated is a real bug (real business logic is silently skipped). Bias toward the first failure.
