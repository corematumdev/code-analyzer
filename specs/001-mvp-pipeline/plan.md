# Implementation Plan: code-analyzer MVP — Scan, Enrich, Synthesize

**Branch**: `001-mvp-pipeline` | **Date**: 2026-04-30 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `/specs/001-mvp-pipeline/spec.md`
**Constitution**: [`.specify/memory/constitution.md`](../../.specify/memory/constitution.md) (v1.0.0, ratified 2026-04-30)
**Implementation reference**: [`code-analyzer-build-prompt.md`](../../code-analyzer-build-prompt.md) — authoritative for tech stack (§3), project structure (§4), data model (§5), CLI surface (§6), test fixtures (§7), jQAssistant integration (§8), prompts (§9–§11), and build order (§12), except where it conflicts with `spec.md` or `constitution.md` (recorded in Complexity Tracking).

## Summary

Build the `code-analyzer` MVP — a Python 3.11+ CLI that processes Java Spring Boot Maven repositories (Java 17/21 LTS + Spring Boot 2.7+/3.x) through a three-stage pipeline (`scan` → `enrich` → `synthesize`) and emits hierarchical Markdown documentation organized by Maven module, designed for both human and AI consumers.

**Technical approach.** A single Python package (`src/code_analyzer/`) with a Typer CLI exposing eight commands, structured logging via `structlog` (JSON file + Rich console), and a layered storage architecture: a thin structural graph (Neo4j default, JGF alternative) carrying only references, plus three filesystem-backed content-addressed stores (`SourceStore` keyed by file-content SHA-256, `SpecStore` keyed by method-source-bytes SHA-256, `SummaryStore` keyed recursively). jQAssistant runs as a subprocess and is the only structural source of truth. The Anthropic SDK (`claude-sonnet-4-5`, `temperature=0`) is the only LLM, accessed exclusively through `llm/client.py` using tool-use for structured output. Enrichment produces graded-confidence `MethodSpec`s; an audit phase samples and verifies them with graduated thresholds (warn 90%, fail 80%). Synthesis cascades class → optional package → module → optional subsystem → system overview, adapting to project size. Re-runs on unchanged source make zero LLM calls; granular re-enrichment regenerates only the dependency chain affected by a change.

The MVP is the build prompt's Pass 1 (steps 1–9 of §12) **with trivial-method detection moved into Pass 1 step 4** (per Complexity Tracking entry C-1). Pass 2 (steps 10–12) is deferred to a future iteration and is out of MVP scope.

## Technical Context

**Language/Version**: Python 3.11+ with full type hints; `pydantic` v2 for models, `pathlib` for paths, `dataclasses` only where Pydantic isn't the right fit.

**Primary Dependencies**: `typer` + `rich` (CLI), `structlog` (structured logging), `pydantic` v2 + `pydantic-settings` (models, TOML config), `anthropic` SDK (LLM, tool-use), `neo4j` Python driver (Neo4j backend), `networkx` (in-memory graph + JGF backend), `lxml` or `xml.etree` (POM parsing), `pytest` + `respx` (testing + Anthropic HTTP mocking).

**External Tools (subprocess)**: jQAssistant 2.9.1 (already installed at `~/tools/jqassistant`), Maven (`mvn`), Git, Neo4j 5.x server (Neo4j Desktop for development, optional `testcontainers-python` for CI).

**Package Manager**: `uv` (single `pyproject.toml`).

**Storage**:
- **Graph backends:** Neo4j 5.x via `neo4j` driver (default per FR-004); JGF (JSON Graph Format) via `networkx` + custom serializer (opt-in via `--backend jgf`). Both first-class implementations of `GraphStore` Protocol from build prompt §12 step 3.
- **Content stores (filesystem-backed under `output/`):** `SourceStore` keyed by SHA-256 of file content (`output/source/<2-char-prefix>/<full-hash>.java`); `SpecStore` keyed by SHA-256 of method-source-text bytes — *not* file hash, *not* file-hash + line-range derivation (`output/specs/<prefix>/<hash>.json`); `SummaryStore` with three sub-namespaces (class/package/subsystem) keyed recursively (`output/summaries/{class,package,subsystem}/<hash>.json`).
- **Markdown output:** `output/docs/system-overview.md`, `output/docs/modules/<safe-encoded-coordinate>/architecture.md`, `output/docs/subsystems/<id>.md` (when subsystem level activates). Not stored in graph or summary store; regenerated each synthesize run from cached intermediate summaries.
- **Backend marker:** `output/.backend` records the backend chosen at scan time so subsequent stages stay consistent.

**Testing**: `pytest` for unit and integration; `respx` mocks the Anthropic SDK's HTTP layer. Two integration suites: synthetic multi-module fixture committed at `multimodule-fixture/` (precise structural assertions, build prompt §7.1) and the developer's external project gated by `CODE_ANALYZER_TEST_PROJECT` env var (property-based assertions, build prompt §7.2). Live-LLM tests gated additionally by `ANTHROPIC_API_KEY` and a pytest `--live-llm` CLI flag.

**Target Platform**: macOS arm64 / Linux x86_64 developer laptop or CI runner; offline batch only (no daemon, no IDE plugin, no web UI per FR-034).

**Project Type**: Single Python CLI project, `src/`-layout. Not multi-tier; not web/mobile.

**Performance Goals**: Scan ≤30 min on hundred-MB-class structural graphs (FR-026, SC-001); enrichment ≥1,000 methods/hour subject to API rate limits (FR-028, SC-002); synthesis ≤30 min on production-scale codebases (FR-027, SC-003); graph queryable on a developer laptop at any project size when Neo4j is the backend (FR-029).

**Constraints**: Sequential enrichment (no concurrency in MVP per build prompt §11.7); single repository per run (FR-035); only `src/main/java` is scanned (test code excluded per spec clarification 2026-04-30); JGF backend degrades above ~10MB and is documented as such; no execution of target code (Constitution Principle VII); jQAssistant is the only structural scanner (Constitution Principle VII / build prompt §11.7); Anthropic is the only LLM provider in MVP (build prompt §11.7); Java 17/21 LTS + Spring Boot 2.7+/3.x supported, Java 8/11 and Spring Boot 1.x out of MVP scope (FR-001).

**Scale/Scope**: Production codebases with tens of thousands of methods; hundred-MB-class structural graphs; multi-module reactors with up to ~50 modules; per-method LLM specs with graded confidence; ~10% audit sampling default; ≤2,500/800 enrichment input/output tokens, 1,500/200 audit, per-level synthesis estimates per build prompt §6.7.

**Determinism / Reproducibility**: LLM `temperature = 0` (Constitution Principle V); every persisted spec and summary records `model`, `prompt_version`, `generated_at`; structured log captures every LLM call's full parameter set. Re-runs on unchanged source produce byte-identical Markdown via content-addressed cache (the constitution acknowledges that `temperature=0` is necessary but not sufficient for byte-identical LLM outputs; reproducibility is a property of caching, with the audit phase catching material LLM variation).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design — see "Constitution Check (post-design)" section.*

The constitution defines four Hard Gates (I–IV) and six Strong Principles (V–X). The plan demonstrates conformance to all of them.

### Hard Gate I — Layered Storage with Referential Graph

**Status: PASS.**

**Conformance.** Graph node Pydantic models in `src/code_analyzer/graph/models.py` carry only structural fields and reference hashes — never source text, never `MethodSpec` content, never summary text, never Markdown. Source files live in `SourceStore`; `MethodSpec`s in `SpecStore`; class / package / subsystem summaries in `SummaryStore`; Markdown documents in `output/docs/`. The graph carries `source_hash` references on `ClassNode`s and `spec_hash` references on `MethodNode`s; summaries carry `inputs_hash` references. See `data-model.md` for the full layered design.

**Verification artifact.** Integration test `tests/integration/test_multimodule_fixture.py::test_graph_no_content_embedded` inspects the JGF backend output and asserts that no distinctive method-body text, spec text, summary text, or Markdown headings appear in the graph file. The Neo4j-backend equivalent runs Cypher queries asserting no node property contains content fragments. See `contracts/graph-store.md` for the test-obligation specification.

### Hard Gate II — Backend Abstraction Discipline

**Status: PASS.**

**Conformance.** All graph access goes through the `GraphStore` Protocol defined in `src/code_analyzer/graph/store.py`. Both `JsonGraphStore` (NetworkX + JGF) and `Neo4jGraphStore` (neo4j driver) implement the Protocol from build prompt §12 step 3 of Pass 1; both are first-class. Pipeline code (scanner, enricher, synthesizer, CLI) imports only from `graph.store`, never from `graph.json_store` or `graph.neo4j_store` directly. No `isinstance(store, ...)` checks anywhere outside `src/code_analyzer/graph/`.

**Verification artifact.** Integration test `tests/integration/test_multimodule_fixture.py::test_backend_parity` runs the full pipeline against both backends on the multi-module fixture and asserts node counts, edge counts by kind, stereotype distributions, and per-node structural-field equivalence. A static check (grep gate in `tests/unit/test_imports.py`) asserts no `isinstance(.*GraphStore)` outside `src/code_analyzer/graph/`. See `contracts/graph-store.md`.

### Hard Gate III — Grounded Specifications with Confidence

**Status: PASS.**

**Conformance.** The enrichment system prompt (`enrichment/prompt_builder.py` per build prompt §9) instructs the LLM to ground every claim in source evidence and to mark insufficient-evidence claims as low-confidence rather than fabricating content. `MethodSpec` (build prompt §5.3) carries `GradedField[T]` (HIGH / MEDIUM / LOW) for every content field. After bulk enrichment, `enrichment/auditor.py` (build prompt §10) samples newly-generated specs at the configurable `--audit-ratio` (default 0.10 per FR-009) and verifies each via a second LLM call (`submit_audit_result` tool). Audit pass-rate is checked against `--audit-warn-threshold` (default 0.90) and `--audit-fail-threshold` (default 0.80) per FR-010; below the fail threshold the run is marked audit-failed and `synthesize` refuses to run without `--force`.

The constitution's distinction between **per-element audit failures** (Principle X, lines 393–394: "do not abort the run — they are recorded on the method node") and **aggregate audit failures** (Principle X, lines 394–399: "are surfaced loudly: the run is marked audit-failed... downstream synthesis refuses to proceed without explicit `--force`") is reflected in the design: `audit_status = "failed"` is set on the method node for per-element failures and contributes to the pass-rate calculation; aggregate failure (pass-rate below `--audit-fail-threshold`) gates synthesis.

**Verification artifact.** Integration test `tests/integration/test_multimodule_fixture.py::test_enrich_multimodule_fixture` asserts confidence scores populated on every spec and `audit_status` set on sampled methods. Parameterized tests over `mocked_llm_audit(failure_rate=...)` exercise the warn / fail threshold logic at boundary values. See `contracts/auditor.md`.

### Hard Gate IV — Content Addressing for Cost Recovery

**Status: PASS.**

**Conformance.** `SpecStore` keyed by `spec_hash` = SHA-256 of method source-text bytes (build prompt §5.6) — not file hash, not file-hash + line-range derivation. `SummaryStore` applies recursive hashing: class summaries by hash of constituent spec hashes plus class fingerprint; package summaries by hash of constituent class summaries plus package FQN; subsystem summaries by hash of constituent module fingerprints plus subsystem id. `SourceStore` keyed by file-content SHA-256.

Two non-obvious properties of `spec_hash` (build prompt §5.6) the design depends on:
- **Method line ranges are not cached across scans.** The scanner re-extracts each method's `source_start_line` and `source_end_line` from the current source file on every `scan` run, so a file edited above an unchanged method shifts the method's line range but not its source bytes — the `spec_hash` is unchanged and the `SpecStore` lookup hits.
- **Two methods with byte-identical source share a single `MethodSpec`.** Rare but real (boilerplate that escapes the trivial detector, identical CRUD methods across modules); the shared spec's `method_fqn` records one of the methods, and consumers recover the actual FQN from the graph node.

Re-runs on unchanged source make zero LLM calls (SC-004, FR-011, FR-019). Modifying one method invalidates only that method's spec, its class summary, and the chain of higher-level summaries that depend on it (FR-012, FR-020).

**Verification artifact.** Integration test `tests/integration/test_multimodule_fixture.py::test_idempotent_rerun` runs the pipeline twice on the fixture and asserts the second run made zero LLM calls and produced byte-identical Markdown (this test doubles as the Strong Principle V reproducibility test). A targeted test `test_incremental_rerun` mutates one method's source and asserts only the dependency chain regenerates. See `contracts/content-stores.md`.

### Strong Principle V — Reproducibility

**Status: PASS.**

**Conformance.** LLM temperature fixed at `0` in `llm/client.py`. Every persisted `MethodSpec`, `ClassSummary`, `PackageSummary`, and `SubsystemSummary` records `model`, `prompt_version`, and `generated_at`. The structured log file captures every LLM call's full parameters (model, prompt + response token counts, latency, status, estimated cost, request id). The constitution acknowledges `temperature=0` is necessary but not sufficient for byte-identical LLM output; reproducibility is achieved through the content-addressed cache (an enrichment run on unchanged source returns cached specs without making LLM calls), and material LLM variation is caught by the audit phase.

**Verification artifact.** `test_idempotent_rerun` doubles as the reproducibility test per the constitution's wording (Principle V verification: "asserts the resulting MethodSpecs are byte-identical (modulo metadata fields like `generated_at`)").

### Strong Principle VI — Observability of Expensive Operations and Cost

**Status: PASS.**

**Conformance.** `reporting/cost_tracker.py` subscribes to LLM call events via `structlog` and maintains running totals (tokens, estimated dollar cost, per-stage breakdown). Every command that makes LLM calls supports `--dry-run` (cost projection without API calls per FR-024 / SC-012) and `--max-cost <dollars>` (clean abort at threshold, partial work preserved per FR-025 / SC-011). The structured log file captures every LLM call (`enrichment.method.completed`, `audit.method.completed`, `synthesis.class.completed`, etc.) and every cache hit (`spec_store.cache_hit`, `summary_store.cache_hit`) per build prompt §6.9. The standalone `cost` CLI command parses log files to produce token-cost reports across runs (`--from-log`, `--all-runs`, `--breakdown`).

Per-stage cost reports are written to `output/reports/cost-<stage>-<timestamp>.md` per build prompt §6.10. Console output during long operations uses Rich progress bars with running counters distinguishing LLM calls from cached lookups per FR-021.

### Strong Principle VII — Static Analysis Boundary

**Status: PASS.**

**Conformance.** The analyzer never executes target-project code, never runs target tests, never captures runtime traces. jQAssistant operates on compiled `.class` bytecode and Maven metadata. Where dynamic behavior cannot be resolved by static analysis (reflection, dynamic class loading, runtime configuration via `application.yml`/`application.properties`), the analyzer surfaces the limitation rather than papering over it (FR-031, FR-033). MyBatis XML, JSP/Thymeleaf, properties, stored procedures, and any other dynamic-context analysis are explicitly out of scope per build prompt §11.7 and spec "Out of Scope (MVP)".

### Strong Principle VIII — Single Integration Points

**Status: PASS.**

**Conformance.** External integrations live in exactly one module each:

- **jQAssistant** — `src/code_analyzer/scanner/jqassistant.py` (subprocess invocation + Cypher queries from build prompt §8.4). No other module imports the jQAssistant CLI directly.
- **Maven (`mvn`)** — `src/code_analyzer/scanner/maven.py` (reactor discovery, `mvn help:effective-pom`) and `src/code_analyzer/scanner/compile.py` (`mvn compile`). No other module shells out to `mvn`.
- **Anthropic LLM** — `src/code_analyzer/llm/client.py` (`LLMClient` class). Only this module imports the `anthropic` SDK.
- **Neo4j** — `src/code_analyzer/graph/neo4j_store.py` (`Neo4jGraphStore`). Only this module imports the `neo4j` driver.

Pipeline code reaches these integrations only through their public APIs.

### Strong Principle IX — Incremental Verifiable Progress

**Status: PASS (operational obligation).**

**Conformance.** The plan adopts the build prompt §12 nine-step Pass 1 build order. Downstream `/speckit.tasks` MUST decompose each step into 30–90-minute sub-tasks, each with explicit verification (passing test, working command, concrete artifact). The user reviews each step's sub-task decomposition before code is written for that step. Commits happen at sub-task granularity (per build prompt §14) and at step granularity. Real LLM is used from step 5 onward — there are no placeholder specs in Pass 1.

This obligation is recorded for `/speckit.tasks` to enforce; the plan itself cannot verify task granularity since tasks aren't generated yet.

### Strong Principle X — Error Transparency

**Status: PASS.**

**Conformance.** Every `try/except` either re-raises, logs with full context and proceeds with the failure flagged in the run output, or carries an explicit comment justifying silent recovery. `bare except: pass` and `except Exception: pass` are forbidden — enforced by a `ruff` rule and a code-review checklist item. Verification reports list every condition the scanner encountered that produced incomplete data (FR-033). Failed audits flag the method node and surface in the audit report (FR-009, FR-010, Principle X). Aggregate audit failure marks the run audit-failed and gates synthesis (FR-010). Missing dependencies (jQAssistant not on PATH, Anthropic API key absent when running enrich) produce clear actionable errors per FR-031. Edge cases (a method with missing line range, a Cypher query returning malformed data) are logged with full context, skipped, and included in the verification report.

## Project Structure

### Documentation (this feature)

```
specs/001-mvp-pipeline/
├── spec.md                       # already complete (722 lines, 37 FRs, 16 SCs, 5 clarifications)
├── plan.md                       # this file
├── research.md                   # Phase 0 — 12 items resolved as Decision/Rationale/Alternatives
├── data-model.md                 # Phase 1 — graph nodes/edges, MethodSpec, content-store data shapes, hashing
├── contracts/                    # Phase 1 — 10 contract documents
│   ├── graph-store.md
│   ├── content-stores.md
│   ├── llm-client.md
│   ├── scanner.md
│   ├── enricher.md
│   ├── auditor.md
│   ├── synthesizer.md
│   ├── mermaid-validator.md
│   ├── cli-commands.md
│   └── jqassistant.md
├── quickstart.md                 # Phase 1 — operational developer guide
├── checklists/
│   └── requirements.md           # already complete
└── tasks.md                      # produced later by /speckit.tasks
```

### Source Code (repository root)

Adopted from build prompt §4 verbatim.

```
code-analyzer/
├── pyproject.toml                # uv-managed, single source of dependencies
├── README.md                     # already exists; will be updated during build
├── config.toml.example           # default configuration with comments
├── multimodule-fixture/          # synthetic Spring Boot fixture, committed
│   ├── pom.xml                   # parent POM, packaging=pom
│   ├── domain/
│   │   ├── pom.xml
│   │   └── src/main/java/com/example/domain/    # Greeting (with @Data), GreetingRepository
│   └── web/
│       ├── pom.xml
│       └── src/main/java/com/example/web/       # GreetingController, GreetingService, HelloController
├── src/
│   └── code_analyzer/
│       ├── __init__.py
│       ├── main.py               # Typer entry, command dispatch
│       ├── logging_config.py     # structlog dual-output (JSON file + Rich console)
│       ├── config.py             # pydantic-settings TOML + env-var overrides
│       │
│       ├── cli/                  # one module per CLI command
│       │   ├── __init__.py
│       │   ├── scan_cmd.py
│       │   ├── enrich_cmd.py
│       │   ├── synthesize_cmd.py
│       │   ├── audit_cmd.py
│       │   ├── run_all_cmd.py
│       │   ├── export_cmd.py
│       │   ├── import_cmd.py
│       │   ├── cost_cmd.py
│       │   └── common.py         # shared CLI utilities, --backend marker logic
│       │
│       ├── graph/                # graph + content stores
│       │   ├── __init__.py
│       │   ├── models.py         # Pydantic node + edge models, frozen=True
│       │   ├── store.py          # GraphStore Protocol
│       │   ├── json_store.py     # JsonGraphStore (NetworkX + JGF)
│       │   ├── neo4j_store.py    # Neo4jGraphStore (neo4j driver)
│       │   ├── source_store.py   # SourceStore (content-addressed source files)
│       │   ├── spec_store.py     # SpecStore (content-addressed MethodSpecs)
│       │   └── summary_store.py  # SummaryStore (content-addressed summaries)
│       │
│       ├── scanner/              # scan stage
│       │   ├── __init__.py
│       │   ├── maven.py          # POM parsing, reactor discovery, effective-pom
│       │   ├── compile.py        # mvn compile orchestration
│       │   ├── jqassistant.py    # jQAssistant subprocess invocation
│       │   ├── cypher_queries.py # Cypher queries from build prompt §8.4
│       │   ├── translator.py     # jQA results → Pydantic models
│       │   ├── source_loader.py  # write source files to SourceStore (src/main/java only)
│       │   ├── generated_detector.py  # Lombok / JPA / MapStruct / @Generated cascade
│       │   └── trivial_detector.py    # FR-036 trivial-method classification
│       │
│       ├── enrichment/           # enrichment stage
│       │   ├── __init__.py
│       │   ├── walker.py         # graph traversal (caller-depth order)
│       │   ├── prompt_builder.py # build enrichment prompts per build prompt §9
│       │   ├── enricher.py       # main enrichment loop with cached/rebound/fresh logic
│       │   └── auditor.py        # post-enrichment audit phase per build prompt §10
│       │
│       ├── synthesis/            # synthesis stage
│       │   ├── __init__.py
│       │   ├── class_summary.py
│       │   ├── package_summary.py
│       │   ├── module_doc.py
│       │   ├── subsystem_summary.py
│       │   ├── system_overview.py
│       │   ├── synthesizer.py    # cascade orchestration
│       │   ├── prompt_builder.py # synthesis prompts per build prompt §11.1–§11.5
│       │   ├── mermaid.py        # generation helpers + structural validator
│       │   └── writer.py         # filesystem output to output/docs/
│       │
│       ├── llm/                  # LLM adapter
│       │   ├── __init__.py
│       │   └── client.py         # LLMClient (Anthropic, tool-use, retry logic)
│       │
│       └── reporting/            # cost tracker + report writers
│           ├── __init__.py
│           ├── cost_tracker.py
│           └── reports.py
│
├── tests/
│   ├── __init__.py
│   ├── conftest.py               # respx fixtures (mocked_llm_enrichment, _audit, _synthesis)
│   ├── unit/
│   │   ├── test_graph_models.py
│   │   ├── test_source_store.py
│   │   ├── test_spec_store.py
│   │   ├── test_summary_store.py
│   │   ├── test_json_store.py
│   │   ├── test_neo4j_store.py   # gated on local Neo4j or testcontainers
│   │   ├── test_generated_detector.py
│   │   ├── test_trivial_detector.py
│   │   ├── test_translator.py
│   │   ├── test_prompt_builder.py
│   │   ├── test_cost_tracker.py
│   │   ├── test_mermaid.py
│   │   ├── test_confidence_rollup.py
│   │   ├── test_imports.py       # static check: no isinstance(GraphStore) outside graph/
│   │   └── test_logging_config.py
│   └── integration/
│       ├── test_multimodule_fixture.py
│       └── test_user_project.py  # gated on CODE_ANALYZER_TEST_PROJECT
│
└── output/                       # runtime output (gitignored)
    ├── .backend                   # backend marker (created by scan)
    ├── graph.jgf.json             # JGF backend output (when chosen)
    ├── source/                    # SourceStore content
    ├── specs/                     # SpecStore content
    ├── summaries/                 # SummaryStore content (class/package/subsystem)
    ├── docs/                      # Markdown synthesis output
    ├── reports/                   # cost reports, audit reports, verification reports
    └── logs/                      # structured run logs (run-<ISO>.log.jsonl)
```

**Structure Decision**: Single project (Option 1 in the plan template). The MVP is a CLI tool with no frontend / backend split, no mobile component, and a tightly-cohesive set of modules under `src/code_analyzer/`. The directory layout above reflects build prompt §4 verbatim, with two additions: `scanner/trivial_detector.py` (added to satisfy FR-036 in MVP — see Complexity Tracking C-1) and `tests/unit/test_imports.py` + `tests/unit/test_confidence_rollup.py` (verification artifacts for Hard Gate II and the modal-with-low-floor confidence rollup).

## Complexity Tracking

The reconciliation pass surfaced one conflict between `spec.md` and `code-analyzer-build-prompt.md` and three silent gaps (build-prompt-silent points where the spec is explicit). All are recorded below; none require constitution amendment.

### C-1 (Conflict): FR-036 trivial-method classification — MVP requirement vs Pass 2 deferral

| Field | Detail |
|---|---|
| Source A | `spec.md` FR-036 + 2026-04-30 clarification: trivial-method classification (5 structural shapes) is a `MUST` in MVP; trivial methods stay in graph but are excluded from enrichment / audit. |
| Source B | `code-analyzer-build-prompt.md` §5.1 (lines 232–239) and §12 step 10 (Pass 2): `is_trivial` "always False during pass 1 — no methods are detected as trivial until pass 2 ships the detector." |
| Resolution | **Spec wins.** The plan moves trivial-method detection into Pass 1 step 4 alongside generated-method detection (`scanner/trivial_detector.py`). Pass 2 step 10 in the build prompt is reduced to detector hardening for edge cases discovered during Pass 1 operation. |
| Why needed | FR-036 is an MVP requirement and a cost-saving capability — without trivial detection, the enrichment LLM is called on simple getters/setters, wasting budget and producing low-value specs. Deferring it to Pass 2 would mean MVP runs that exceed cost projections. |
| Simpler alternative rejected because | Detecting trivial methods at runtime in the enricher (rather than during scan) was considered. Rejected because: (a) the trivial-status field belongs on `MethodNode` for query-ability and audit reporting, (b) the detector logic is small (~150 LOC) and ships cleanly in step 4, (c) building it in Pass 2 means re-touching the scanner, the graph schema, and integration tests — more disruptive than getting it right the first time. |
| Follow-up | The build prompt needs an editorial update to move trivial detection from §12 step 10 to §12 step 4 and update §5.1's `is_trivial` comment. This is a documentation-only follow-up, not blocking. |

### G-1 (Gap): FR-002 — `src/main/java` only, `src/test/java` excluded

| Field | Detail |
|---|---|
| Spec position | FR-002 + 2026-04-30 clarification: "Test code under `src/test/java` is excluded from scan, enrichment, and synthesis in the MVP." |
| Build-prompt position | §7.1 fixture only contains `src/main/java`; §8 jQAssistant integration doesn't specify a source-root filter. Silent. |
| Resolution | Plan's `scanner.md` contract explicitly specifies that `scanner/source_loader.py` restricts itself to `src/main/java` source roots and that any `src/test/java` directories encountered are skipped silently (not flagged as edge cases requiring report inclusion). The Maven reactor discovery in `scanner/maven.py` honors the same restriction when locating sources. |
| Why needed | Without an explicit filter, the scanner would pick up test code on real projects, producing test-class graph nodes that pollute synthesis output. |

### G-2 (Gap): FR-001 — Java 17/21 LTS + Spring Boot 2.7+/3.x supported

| Field | Detail |
|---|---|
| Spec position | FR-001 + 2026-04-30 clarification: "Supported target-project versions in the MVP are Java 17 and 21 (LTS) with Spring Boot 2.7+ and 3.x. Java 8/11 and Spring Boot 1.x are out of MVP scope." |
| Build-prompt position | §1, §3 silent on target-project Java/Spring Boot versions (only the analyzer's own Python 3.11+ is pinned). |
| Resolution | Plan's `scanner.md` contract specifies that `scanner/maven.py` reads target-project Java version and Spring Boot version from POMs. Versions outside the supported range produce a clear actionable warning at scan start (not a hard error per FR-001's "MAY be rejected ... or processed on a best-effort basis"). The `quickstart.md` and `README.md` document the supported version matrix. |
| Why needed | Without explicit version detection, a developer running scan against a Java 8 / Spring Boot 1.x project gets cryptic Cypher / annotation-parsing errors. The version warning surfaces the limitation early. |

### G-3 (Gap): FR-026 / FR-027 / FR-028 — performance budgets

| Field | Detail |
|---|---|
| Spec position | FR-026 (scan ≤30 min), FR-027 (synthesis ≤30 min), FR-028 (enrichment ≥1,000 methods/hour). Mirrored in SC-001, SC-002, SC-003. |
| Build-prompt position | §1 mentions hundred-MB graphs but doesn't quantify time budgets; §13 success criteria don't pin numerical thresholds. |
| Resolution | Plan adds an integration test `tests/integration/test_user_project.py::test_performance_budgets` (gated on `CODE_ANALYZER_TEST_PROJECT` and `--live-llm`) that records wall-clock time for scan / enrich / synthesize and asserts against the FR-026/27/28 thresholds. The cost report (`output/reports/cost-*.md`) includes wall-clock time per stage so manual inspection can confirm the budgets without running the test. |
| Why needed | Without an automated check, performance regressions creep in silently. The user's project is the realistic load (the synthetic fixture is too small to exercise the budgets meaningfully). |

### Coverage matrix

After Phase 1 design, every FR (FR-001 through FR-036, including FR-034a — 37 total) and every SC (SC-001 through SC-016 — 16 total) maps to at least one plan / research / contract / quickstart artifact. The full mapping:

#### Functional requirements

| FR | Subject | Addressed by |
|---|---|---|
| FR-001 | Java/Spring Boot scope (17/21 LTS, 2.7+/3.x) | `plan.md` G-2; `contracts/scanner.md` (G-2 enforcement, version warning) |
| FR-002 | Structural graph from `src/main/java` only | `plan.md` G-1; `contracts/scanner.md` (`source_loader.py`, G-1 enforcement) |
| FR-003 | Generated-method detection cascade | `contracts/scanner.md` (generated-method detection cascade) |
| FR-004 | Backend choice with Neo4j default | `contracts/graph-store.md`; `plan.md` Technical Context |
| FR-005 | Backend export / import | `contracts/cli-commands.md` (`export-graph`, `import-graph`) |
| FR-006 | Scan independence (no LLM key) | `contracts/scanner.md` "LLM independence" |
| FR-007 | MethodSpec with confidence per field | `data-model.md` §3 (`GradedField[T]`) |
| FR-008 | Grounding in source evidence | `contracts/enricher.md` prompt-builder description |
| FR-009 | Audit phase with 10% default sampling | `contracts/auditor.md` (sampling) |
| FR-010 | Audit thresholds 90/80 | `contracts/auditor.md` (threshold logic) |
| FR-011 | Resume safety — zero LLM on unchanged | `contracts/content-stores.md` (`test_idempotent_rerun`) |
| FR-012 | Granular re-enrichment | `contracts/content-stores.md` (`test_incremental_rerun`); `contracts/enricher.md` (cached/rebound/fresh) |
| FR-013 | Hierarchical synthesis | `contracts/synthesizer.md` (cascade) |
| FR-014 | Adaptive hierarchy | `contracts/synthesizer.md` (collapse-threshold logic); `research.md` §12 |
| FR-015 | Mermaid diagrams (validation + retry) | `contracts/mermaid-validator.md` |
| FR-016 | No hallucinated FQN references | `contracts/synthesizer.md` (reference grounding + lint) |
| FR-017 | Dual-consumer formatting | `contracts/synthesizer.md` (dual-consumer formatting) |
| FR-018 | Aggregator passthrough (`packaging=pom`) | `contracts/scanner.md` aggregator handling; `contracts/synthesizer.md` adaptive |
| FR-019 | Synthesis idempotence | `contracts/synthesizer.md` (`test_synthesize_idempotent`) |
| FR-020 | Synthesis incrementality | `contracts/synthesizer.md` (`test_synthesize_incremental`) |
| FR-021 | Progress feedback (Rich progress bars) | `contracts/enricher.md` Progress feedback section; `contracts/cli-commands.md` `-v`/`-vv` |
| FR-022 | Structured logging via `structlog` | `research.md` §11 (logging event-key namespace); `plan.md` Technical Context |
| FR-023 | Cost report (`cost` command) | `contracts/cli-commands.md` `cost` command |
| FR-024 | Cost projection via `--dry-run` | `research.md` §9 (cost projection methodology); `contracts/enricher.md`, `contracts/synthesizer.md`, `contracts/auditor.md` (dry-run support) |
| FR-025 | Cost guardrail via `--max-cost` | `contracts/enricher.md` cost-guardrail section; mirrored in `contracts/synthesizer.md`, `contracts/auditor.md`, `contracts/cli-commands.md` |
| FR-026 | Performance: scan ≤30 min | `plan.md` G-3; `quickstart.md`; `contracts/scanner.md` integration tests |
| FR-027 | Performance: synthesis ≤30 min | `plan.md` G-3; `contracts/synthesizer.md` Performance |
| FR-028 | Performance: enrichment ≥1000 methods/hour | `plan.md` G-3; `contracts/enricher.md` (sequential-with-Anthropic-rate-limit) |
| FR-029 | Graph queryable on dev laptop | `plan.md` Technical Context (Neo4j default); `contracts/graph-store.md` |
| FR-030 | TOML configuration + env-var overrides | `contracts/cli-commands.md` Configuration; `plan.md` Technical Context |
| FR-031 | Error transparency | `contracts/scanner.md` error contract; every contract carries an error table; Constitution Check below |
| FR-032 | Run status disambiguation | `contracts/cli-commands.md` exit codes |
| FR-033 | Edge-case visibility (verification report) | `contracts/scanner.md` Verification report; `contracts/jqassistant.md` |
| FR-034 | CLI-only (no GUI / web / IDE) | `contracts/cli-commands.md` |
| FR-034a | Stage independence + `run-all` | `contracts/cli-commands.md` (`run-all` + per-command independence) |
| FR-035 | Single-repository scope | `plan.md` Technical Context Constraints |
| FR-036 | Trivial-method classification (MVP) | `plan.md` Complexity Tracking C-1; `data-model.md` §1.4 + §8.1; `contracts/scanner.md` trivial-method detection; `research.md` §6 |

#### Success criteria

| SC | Subject | Addressed by |
|---|---|---|
| SC-001 | Scan ≤30 min | `plan.md` G-3 (mirrors FR-026) |
| SC-002 | Enrichment ≥1000 methods/hour | `plan.md` G-3 (mirrors FR-028) |
| SC-003 | Synthesis ≤30 min | `plan.md` G-3 (mirrors FR-027) |
| SC-004 | Re-run on unchanged source: zero LLM calls | `contracts/content-stores.md` `test_idempotent_rerun`; `contracts/enricher.md` cached/rebound/fresh |
| SC-005 | Audit completes ≤30s per 100 specs | `contracts/auditor.md` (sequential audit; estimate consistent with Anthropic latency in `contracts/llm-client.md`) |
| SC-006 | Cost report computed in ≤5s | `contracts/cli-commands.md` `cost` command (pure log parsing) |
| SC-007 | Spec confidence per field | `data-model.md` §3 (`GradedField[T]` mandatory) |
| SC-008 | Mermaid valid in ≥95% of diagrams | `contracts/mermaid-validator.md` (validator + retry + fallback) |
| SC-009 | Generated docs reference only valid FQNs | `contracts/synthesizer.md` reference grounding + best-effort lint |
| SC-010 | Stages independent | `contracts/cli-commands.md` (each command independent of others) |
| SC-011 | `--max-cost` clean abort | `contracts/enricher.md` cost guardrail; mirrored elsewhere |
| SC-012 | `--dry-run` produces projection | `research.md` §9; `contracts/enricher.md`, `contracts/synthesizer.md`, `contracts/auditor.md` |
| SC-013 | Audit-failed blocks synthesis | `contracts/auditor.md` aggregate-failure semantics; `contracts/synthesizer.md` audit-failure gate |
| SC-014 | `run-all` end-to-end success | `contracts/cli-commands.md` `run-all`; `tests/integration/test_run_all.py` |
| SC-015 | Output directory self-contained | `quickstart.md` "What success looks like"; `data-model.md` §10 layered storage diagram |
| SC-016 | Backend swap parity | `contracts/graph-store.md` `test_backend_parity` |

**Coverage gaps**: **none.** Every FR and SC is covered.

**Complexity Tracking entries**: 4 (C-1 conflict, G-1 / G-2 / G-3 silent gaps). All recorded above.

## Constitution Check (post-design)

Re-checked after Phase 1 artifacts (`research.md`, `data-model.md`, all 10 `contracts/*.md`, `quickstart.md`) were drafted. The check below references **artifacts by name**, not just principle numbers, so a downstream auditor can verify each claim.

### Hard Gates

- **Hard Gate I — Layered Storage with Referential Graph.** **PASS.**
  Demonstrated by: `data-model.md` §1 (graph nodes carry only structural fields + reference hashes); `data-model.md` §10 (layered-storage diagram); `contracts/content-stores.md` (three content-addressed stores); `contracts/graph-store.md` `test_graph_no_content_embedded` (verification artifact).

- **Hard Gate II — Backend Abstraction Discipline.** **PASS.**
  Demonstrated by: `contracts/graph-store.md` Protocol definition + both-implementation requirement; `contracts/graph-store.md` `test_backend_parity` and `tests/unit/test_imports.py` static-check obligation; `plan.md` Project Structure (`graph/store.py` + `json_store.py` + `neo4j_store.py`).

- **Hard Gate III — Grounded Specifications with Confidence.** **PASS.**
  Demonstrated by: `data-model.md` §3 (`MethodSpec` + `GradedField[T]` mandatory wrapping); `contracts/enricher.md` prompt-builder description (system-prompt grounding discipline); `contracts/auditor.md` sampling + threshold logic + per-element-vs-aggregate distinction (with constitution line citations).

- **Hard Gate IV — Content Addressing for Cost Recovery.** **PASS.**
  Demonstrated by: `data-model.md` §6 (three hash families with precise definitions); `data-model.md` §3.4 (two non-obvious `spec_hash` properties); `contracts/content-stores.md` (`put_*` idempotency + `test_idempotent_rerun` + `test_incremental_rerun`); `contracts/enricher.md` cached/rebound/fresh decision; `research.md` §9 (cost projection consistent with cache-first).

### Strong Principles

- **V — Reproducibility.** **PASS.**
  Demonstrated by: `contracts/llm-client.md` (`temperature=0.0` always); `data-model.md` §3.3 (per-spec `model`, `prompt_version`, `generated_at`); `contracts/content-stores.md` `test_idempotent_rerun` (byte-identical Markdown across re-runs).

- **VI — Observability of Expensive Operations and Cost.** **PASS.**
  Demonstrated by: `contracts/cli-commands.md` `cost` command + `--dry-run` + `--max-cost` flags; `contracts/llm-client.md` `LLMCallMetadata` shape; `research.md` §11 (closed logging-event namespace); `contracts/enricher.md`, `contracts/synthesizer.md`, `contracts/auditor.md` (per-stage cost reports written to `output/reports/`).

- **VII — Static Analysis Boundary.** **PASS.**
  Demonstrated by: `contracts/scanner.md` (no execution of target code; jQAssistant on bytecode only); `contracts/jqassistant.md` (single integration point; bytecode + Maven metadata only); `plan.md` Constitution Check VII enumeration (no MyBatis XML, no JSP/Thymeleaf, no runtime profiling).

- **VIII — Single Integration Points.** **PASS.**
  Demonstrated by: `contracts/jqassistant.md` (`scanner/jqassistant.py` is the only jQAssistant integration); `contracts/llm-client.md` (`llm/client.py` is the only Anthropic SDK importer); `contracts/scanner.md` (`scanner/maven.py` and `scanner/compile.py` are the only `mvn` integrations); `plan.md` Project Structure (`graph/neo4j_store.py` is the only neo4j-driver importer).

- **IX — Incremental Verifiable Progress.** **PASS (operational obligation).**
  Demonstrated by: `plan.md` Constitution Check IX (operational obligation passed to `/speckit.tasks`); `contracts/scanner.md` / `enricher.md` / `synthesizer.md` build-prompt step references (Pass 1 nine-step build order with `is_trivial` moved into step 4 per Complexity Tracking C-1). Verifiable progress per task is the responsibility of `/speckit.tasks`; this plan establishes the obligation.

- **X — Error Transparency.** **PASS.**
  Demonstrated by: every contract has an explicit "Error contract" section with a table of conditions and behaviors; `contracts/scanner.md` `error.scan.cypher_query` handling (verification report inclusion); `contracts/auditor.md` per-element-vs-aggregate distinction quoting the constitution; `contracts/cli-commands.md` exit codes (FR-032 disambiguation); ruff-rule + code-review-checklist obligation in `plan.md` Constitution Check X.

### Verdict

No new Hard-Gate violations introduced by Phase 1. No additional Complexity Tracking entries beyond C-1, G-1, G-2, G-3. The plan is ready for `/speckit.tasks`.
