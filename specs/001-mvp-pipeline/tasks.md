---
description: "Task list for code-analyzer MVP — Scan, Enrich, Synthesize"
---

# Tasks: code-analyzer MVP — Scan, Enrich, Synthesize

**Input**: Design documents from `/specs/001-mvp-pipeline/`
**Prerequisites**: [`plan.md`](./plan.md), [`spec.md`](./spec.md), [`research.md`](./research.md), [`data-model.md`](./data-model.md), [`contracts/`](./contracts/), [`quickstart.md`](./quickstart.md)
**Constitution**: [`../../.specify/memory/constitution.md`](../../.specify/memory/constitution.md) — tasks must observe Hard Gates I–IV and Strong Principles V–X.
**Implementation reference**: [`../../code-analyzer-build-prompt.md`](../../code-analyzer-build-prompt.md) — authoritative for prompts, Cypher queries, and per-stage details.

**Tests are INCLUDED.** The spec calls out testability obligations (FR-031, SC-008, SC-016 etc.) and the constitution Hard Gate verification artifacts. Test tasks are interleaved with implementation tasks below; verifications happen continuously per Strong Principle IX.

**Organization**: Phases 1–2 are shared infrastructure. Phases 3–5 implement User Stories 1–3 from `spec.md` in priority order (P1 → P2 → P3). Phase 6 covers polish, end-to-end integration, and follow-ups.

## Format: `[TaskID] [P?] [Story?] Description`

- `[P]` — task can run in parallel (different files, no dependencies on incomplete tasks)
- `[Story]` — `[US1]`, `[US2]`, `[US3]`; appears only on user-story-phase tasks
- Each task names the exact file(s) it touches.

## Path Conventions

Single project, `src/`-layout per [`plan.md`](./plan.md) Project Structure. Repository root contains:

- `pyproject.toml`, `config.toml.example`, `README.md`, `.gitignore`, `multimodule-fixture/`
- `src/code_analyzer/` — analyzer code
- `tests/unit/` and `tests/integration/`
- `output/` — runtime output (gitignored)

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Project skeleton, tooling, and the synthetic Spring Boot fixture used as the verification harness. Mirrors build prompt §12 step 1 and step 2.

- [x] T001 Create `pyproject.toml` at repo root with `uv`-managed dependencies: `typer[all]`, `rich`, `structlog`, `pydantic>=2`, `pydantic-settings`, `anthropic`, `neo4j`, `networkx`, `lxml`, `pytest`, `respx`, `pytest-cov`, `ruff`, `mypy`. Set Python `>=3.11`. Add `[project.scripts]` entry `code-analyzer = "code_analyzer.main:app"`.
- [x] T002 [P] Create `.gitignore` entries for `output/`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.mypy_cache/`, `*.egg-info/`, `.env`.
- [x] T003 [P] Create `ruff.toml` (or `[tool.ruff]` in `pyproject.toml`) configuring line-length=100, `target-version = "py311"`, enabled rules including `E`, `F`, `I`, `B`, `S`, `BLE` (no bare except — Constitution Principle X enforcement).
- [x] T004 [P] Configure `mypy` strict mode in `pyproject.toml` (`[tool.mypy]` with `strict=true`, `warn_unused_ignores=true`, `python_version="3.11"`).
- [x] T005 [P] Configure `pytest` in `pyproject.toml` (`[tool.pytest.ini_options]`): set `testpaths=["tests"]`, define markers `live_llm` and `requires_neo4j` and `requires_jqassistant`, register `--live-llm` CLI option (will be added in T028).
- [x] T006 Create `src/code_analyzer/__init__.py` and `src/code_analyzer/main.py` (Typer entry stub — will be filled in by per-command tasks). Export `app: typer.Typer`.
- [x] T007 [P] Create `config.toml.example` at repo root with all sections populated per `contracts/cli-commands.md` Configuration: `[llm]`, `[graph]`, `[graph.neo4j]`, `[graph.jgf]`, `[scan]`, `[enrichment]`, `[audit]`, `[synthesis]`, `[synthesis.subsystem_overrides]`, `[cost.pricing.claude-sonnet-4-5]`, `[cost.estimates.enrichment]`, `[cost.estimates.audit]`, `[cost.estimates.synthesis.{class,package,module,subsystem,system_overview}]`.
- [x] T008 [P] Create `src/code_analyzer/config.py` implementing `pydantic-settings` config loader: TOML source plus `CODE_ANALYZER_*` env-var overrides per FR-030. Models for `LLMConfig`, `GraphConfig`, `Neo4jConfig`, `JgfConfig`, `ScanConfig`, `EnrichmentConfig`, `AuditConfig`, `SynthesisConfig`, `CostPricing`, `CostEstimates`.
- [x] T009 [P] Create `multimodule-fixture/pom.xml` (parent POM, `packaging=pom`, declares `domain` and `web` modules, sets Java 17 target and Spring Boot parent 3.x).
- [x] T010 [P] Create `multimodule-fixture/domain/pom.xml`, `multimodule-fixture/domain/src/main/java/com/example/domain/Greeting.java` (Lombok `@Data` POJO with `id`, `message`, `createdAt` fields) and `multimodule-fixture/domain/src/main/java/com/example/domain/GreetingRepository.java` (Spring Data interface).
- [x] T011 [P] Create `multimodule-fixture/web/pom.xml` (depends on `domain`), `multimodule-fixture/web/src/main/java/com/example/web/GreetingController.java` (`@RestController` with at least one `@GetMapping` endpoint), `GreetingService.java` (`@Service` with non-trivial business logic — at least one method that calls `GreetingRepository`), and `HelloController.java` (a second simple `@RestController` for cross-class diversity).
- [x] T012 Run `mvn -f multimodule-fixture/pom.xml -q compile` and confirm clean build. Record any required Maven settings in `multimodule-fixture/README.md`.
- [x] T013 [P] Create `README.md` scaffold at repo root referencing `quickstart.md` for full instructions; include the supported-version matrix from `plan.md` G-2.

**Checkpoint**: `uv sync` works; `pytest --version` runs; the fixture compiles cleanly with `mvn`.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Layered storage Protocols, both graph backends, the LLM single integration point, structured logging, and configuration. **Every user story depends on these.** Mirrors build prompt §12 step 3 plus the cross-stage shared infrastructure from §6.8 and §6.9.

**⚠️ CRITICAL**: No user-story work begins until this phase is complete.

### Logging, telemetry, and shared utilities

- [x] T014 [P] Implement `src/code_analyzer/logging_config.py` — `structlog` setup with two processors (JSON file at `output/logs/run-<ISO>.log.jsonl` plus Rich console). Define a `configure_logging(level, output_dir)` function used by `main.py`. Use `structlog.contextvars` for run-scoped context (run_id, project, stage).
- [x] T015 [P] Implement `src/code_analyzer/logging_events.py` — closed dotted-namespace event-key constants per [`research.md`](./research.md) §11. Export string constants like `EVENT_RUN_STARTED = "run.started"`, `EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED = "enrichment.method.llm_call.completed"`, etc.
- [x] T016 Unit test `tests/unit/test_logging_config.py::test_event_keys_in_namespace` — AST-scan `src/code_analyzer/` for `logger.{info,warning,error,debug}(<literal>, …)` call sites; assert the literal first argument matches one of the constants in `logging_events.py`. Skips files with no logger calls.

### Graph data model and protocols

- [x] T017a Implement `src/code_analyzer/graph/__init__.py` empty; `src/code_analyzer/graph/models.py` part 1 — confidence + value objects per [`data-model.md`](./data-model.md) §3.1–§3.6: `FieldConfidence` enum, `GradedField[T]` generic, value objects (`Annotation`, `Parameter`, `RequestMapping`, `InputDescription`, `OutputDescription`, `ExceptionDescription`). All with `model_config = ConfigDict(frozen=True)`.
- [x] T017b Extend `src/code_analyzer/graph/models.py` with graph node + edge models per [`data-model.md`](./data-model.md) §1: `ModuleNode`, `PackageNode`, `ClassNode`, `MethodNode`, `FieldNode`, `Edge`, `BaseNode` union. Depends on T017a. All frozen Pydantic.
- [x] T017c Extend `src/code_analyzer/graph/models.py` with spec + summary models per [`data-model.md`](./data-model.md) §3, §5: `MethodSpec`, `ClassSummary`, `PackageSummary`, `SubsystemSummary`. Add §8 invariants as Pydantic validators (generated method cannot be trivial; generated/trivial methods cannot have `spec_hash`; interface must be abstract with no `extends`; `audit_status ∈ {None, "passed", "failed"}`; `MethodSpec.spec_hash` is a 64-char hex string; `audit_status="failed"` requires `audit_rationale`). Depends on T017a + T017b.
- [x] T018 Unit test `tests/unit/test_graph_models.py` covering the §8 invariants. Each invariant has a positive and negative test. Depends on T017c.
- [x] T019 Implement `src/code_analyzer/graph/store.py` — `GraphStore` Protocol per [`contracts/graph-store.md`](./contracts/graph-store.md) Interface section. Define `NodeAlreadyExistsError`, `EdgeAlreadyExistsError`, `BackendUnavailableError`, `IntegrityError` exception types in the same module.

### Both graph backends (parity is constitutional)

- [x] T020 Implement `src/code_analyzer/graph/json_store.py` — `JsonGraphStore` using `networkx.MultiDiGraph` plus a custom JGF v2 serializer with relative-path content-store references per [`research.md`](./research.md) §3. Implements every method of `GraphStore`. `commit()` writes `output/graph.jgf.json`.
- [x] T021 [P] Implement `src/code_analyzer/graph/neo4j_store.py` — `Neo4jGraphStore` using the `neo4j` driver. Connection from `Neo4jConfig`. Implements every method of `GraphStore`. `commit()` is a transaction boundary. Includes idempotent `MERGE`-based writes that still raise `NodeAlreadyExistsError` if a duplicate `id` is detected (Cypher `MATCH` first to check).
- [x] T022 Unit test `tests/unit/test_json_store.py` — round-trip every Protocol method; assert error-contract behaviors (duplicate writes raise, missing-update raises `KeyError`); `reset()` clears all data; `commit()` is idempotent.
- [x] T023 [P] Unit test `tests/unit/test_neo4j_store.py` — same shape as T022, gated with `@pytest.mark.requires_neo4j` (skip if `NEO4J_PASSWORD` env or `testcontainers` Docker not available). Includes a `testcontainers` fixture in `tests/conftest.py`.
- [x] T024 Unit test `tests/unit/test_graph_store_protocol.py` — Protocol-conformance tests parametrized over `[json_store, neo4j_store]` fixtures per [`contracts/graph-store.md`](./contracts/graph-store.md) test obligations.
- [x] T025 [P] Unit test `tests/unit/test_imports.py` — AST-scan `src/code_analyzer/**/*.py` excluding `src/code_analyzer/graph/`; assert no `from code_analyzer.graph.json_store import …`, no `from code_analyzer.graph.neo4j_store import …`, no `isinstance(_, (Json|Neo4j)GraphStore)` outside `graph/`. **Hard Gate II static gate.**

### Content-addressed stores

- [x] T026 [P] Implement `src/code_analyzer/graph/source_store.py` — `SourceStore` Protocol + filesystem implementation per [`contracts/content-stores.md`](./contracts/content-stores.md) §1 and [`data-model.md`](./data-model.md) §4. SHA-256 keying over file bytes; `output/source/<2-char>/<hash>.java` layout; `get_method_source(hash, start, end)` returns 1-indexed inclusive slice. Raises `EncodingError` on non-UTF-8.
- [x] T027 [P] Unit test `tests/unit/test_source_store.py` per `contracts/content-stores.md` §1 test obligations: round-trip, idempotency, slicing with boundary errors, identical-content sharing.
- [x] T028 [P] Implement `src/code_analyzer/graph/spec_store.py` — `SpecStore` Protocol + filesystem implementation per `contracts/content-stores.md` §2. Pydantic JSON serialization with `indent=2`; `output/specs/<2-char>/<hash>.json` layout; `put` validates `hash == spec.spec_hash`.
- [x] T029 [P] Unit test `tests/unit/test_spec_store.py` per `contracts/content-stores.md` §2 test obligations.
- [x] T030 [P] Implement `src/code_analyzer/graph/summary_store.py` — `SummaryStore` Protocol + filesystem implementation per `contracts/content-stores.md` §3. Three sub-namespaces (`output/summaries/{class,package,subsystem}/<hash>.json`). Includes pure function `rollup_confidence(inputs: list[FieldConfidence]) -> FieldConfidence` per [`data-model.md`](./data-model.md) §7.
- [x] T031 [P] Unit test `tests/unit/test_summary_store.py` per `contracts/content-stores.md` §3 test obligations.
- [x] T032 [P] Unit test `tests/unit/test_confidence_rollup.py` — every worked example from `data-model.md` §7 (7 cases), plus boundary conditions (empty list raises, single input returns that input).

### LLM single integration point

- [x] T033 Implement `src/code_analyzer/llm/__init__.py` empty; `src/code_analyzer/llm/client.py` — `LLMClient`, `LLMCallMetadata`, exception hierarchy (`LLMConnectionError`, `LLMRateLimitError`, `LLMAuthError`, `LLMModelDeprecatedError`, `LLMSchemaValidationError`, `LLMUnexpectedError`) per [`contracts/llm-client.md`](./contracts/llm-client.md). `complete_with_tool` forces `tool_choice`; `temperature=0.0`; retry-on-validation-failure once with the validation error in a follow-up turn; cost computed from `CostPricing` config; metadata logged via `logging_events`.
- [x] T034 [P] Build the `respx` mock fixtures in `tests/conftest.py`: `mocked_llm_enrichment` (returns `submit_method_spec` tool-use with valid dynamic `MethodSpec`), `mocked_llm_audit` (returns `submit_audit_result` with parameter `failure_rate` for injecting failures), `mocked_llm_synthesis` (returns text completion with valid Markdown matching the request). Each fixture tracks request count for tests. Define `pytest_addoption` for the `--live-llm` flag and a `live_llm` marker that auto-skips when the flag is absent.
- [x] T035 Unit test `tests/unit/test_llm_client.py` per `contracts/llm-client.md` test obligations: happy paths, retry-on-validation-failure (success and exhaustion), model deprecation, rate limit, auth, cost computation, prompt_version pass-through.

### Cost tracking and reporting

- [x] T036 [P] Implement `src/code_analyzer/reporting/__init__.py` empty; `src/code_analyzer/reporting/cost_tracker.py` — `CostTracker` class subscribes to `LLMCallMetadata` events via `structlog`; maintains running totals (tokens, USD, per-stage breakdown); exposes `total_usd()` and `add_call(metadata)`. Plus pure functions `project_enrichment_cost(method_count, pricing, estimates)`, `project_audit_cost(...)`, `project_synthesis_cost(...)` per [`research.md`](./research.md) §9.
- [x] T037 [P] Unit test `tests/unit/test_cost_tracker.py` — running totals across multiple calls; per-stage breakdown; the three projection functions match the formulas in research.md §9 for known inputs.
- [x] T038 [P] Implement `src/code_analyzer/reporting/reports.py` — Markdown report writers (`write_scan_report`, `write_enrichment_report`, `write_audit_report`, `write_synthesis_report`, `write_cost_projection_report`) following the Section structures in `contracts/scanner.md`, `contracts/enricher.md`, `contracts/auditor.md`, `contracts/synthesizer.md`.

### CLI shared utilities

- [x] T039 [P] Implement `src/code_analyzer/cli/__init__.py` empty; `src/code_analyzer/cli/common.py` — backend-marker logic (`read_backend_marker(output_dir)`, `write_backend_marker(output_dir, backend)`); shared options (`--config`, `--output-dir`, `-v`/`-vv`); a small helper `load_graph_store(config, output_dir, backend_override)` that returns the right `GraphStore` based on marker + config + override.

**Checkpoint**: All foundational tests pass. `from code_analyzer.graph import GraphStore`, `from code_analyzer.llm import LLMClient`, `from code_analyzer.config import load_config` all work. `tests/unit/test_imports.py` passes (Hard Gate II static gate). The user-story phases can now begin in parallel.

---

## Phase 3: User Story 1 — Scan a project and produce a structural code graph (Priority: P1) 🎯 MVP

**Goal**: A developer points the tool at a Java Spring Boot Maven repository, runs `code-analyzer scan`, and obtains a queryable structural graph (Neo4j or JGF). Generated methods are marked. Trivial methods are marked. The verification report enumerates findings. **No LLM calls.**

**Independent Test**: Run `pytest tests/integration/test_multimodule_fixture.py::test_scan_multimodule_fixture` (no `ANTHROPIC_API_KEY`, no LLM calls, no synthesis) — assert all expected nodes / edges / stereotypes / generated-marks are present and the verification report exists.

### Cypher queries and jQAssistant integration

- [x] T040 [US1] Implement `src/code_analyzer/scanner/__init__.py` empty; `src/code_analyzer/scanner/cypher_queries.py` — string constants for the six Cypher queries per [`contracts/jqassistant.md`](./contracts/jqassistant.md) Cypher query dispatch section (classes-with-annotations, methods-with-line-ranges, invokes, accesses, inheritance + interfaces, annotation attribute values).
- [x] T041 [US1] Implement `src/code_analyzer/scanner/jqassistant.py` — `JqassistantSession` class per `contracts/jqassistant.md` Interface and Semantics. Embedded-server-mode lifecycle, dynamic Bolt-port allocation, subprocess invocation of `jqassistant.sh scan`, `query()` execution, error contract.
- [x] T042 [US1] Unit test `tests/unit/test_jqassistant.py` per `contracts/jqassistant.md` test obligations: lifecycle (port allocation), binary-not-found path, server-start-failure path, `scan_module` happy and unhappy paths (use monkeypatched `subprocess.run`).
- [x] T043 [US1] Integration test `tests/integration/test_jqassistant_real.py` — gated with `@pytest.mark.requires_jqassistant`; runs `JqassistantSession` against the multimodule-fixture's compiled classes (after `mvn compile`); asserts queries return non-empty results for `GreetingController`, `GreetingService`, `GreetingRepository`, `Greeting`. Build-prompt §12 step 2 spike artifact.

### Maven and compile orchestration

- [x] T044 [P] [US1] Implement `src/code_analyzer/scanner/maven.py` — POM parsing via `lxml`; reactor discovery (recursively walk `<modules>`); per-module `mvn help:effective-pom -pl <module>` invocation with caching; sibling-dependency resolution per `contracts/scanner.md` Sub-modules. Exposes `discover_reactor(project_path) -> list[ModuleNode]`. Detects Java target version and Spring Boot parent version per G-2 (warning, not error).
- [x] T045 [P] [US1] Implement `src/code_analyzer/scanner/compile.py` — `mvn compile` invocation per non-aggregator module, with timeout from `ScanConfig.maven_timeout_seconds`. Returns a list of `(module, succeeded, output)` tuples; failures are not raised — they are recorded for the verification report (Constitution Principle X).
- [x] T046 [P] [US1] Unit test `tests/unit/test_maven.py` — POM parsing for representative POMs (parent with `<modules>`, child with `<parent>`, child with `<dependencies>`, packaging=pom variant); Java/Spring Boot version detection edge cases (missing version, ranged version, properties-resolved version).

### Translation and source loading

- [x] T047 [US1] Implement `src/code_analyzer/scanner/translator.py` — converts jQAssistant query results into Pydantic graph models. Spring stereotype recognition: `@Controller`/`@RestController` → `controller`; `@Service` → `service`; `@Repository` → `repository`; `@Component` → `component`; `@Configuration` → `configuration`; `@Entity` → `entity`. Parses `@RequestMapping`/`@GetMapping`/`@PostMapping`/`@PutMapping`/`@DeleteMapping`/`@PatchMapping` into `RequestMapping`. Builds edges (CONTAINS, DEPENDS_ON, EXTENDS, IMPLEMENTS, INVOKES, ACCESSES, INJECTS).
- [x] T048 [US1] Unit test `tests/unit/test_translator.py` — table-driven over fake jQAssistant query results: stereotype recognition (all 6 stereotypes plus none), RequestMapping parsing (5 HTTP methods + path attribute), edge construction (each of the 7 edge kinds at least once).
- [x] T049 [P] [US1] Implement `src/code_analyzer/scanner/source_loader.py` — walks each module's `src/main/java` (and **only** `src/main/java` — silently skips `src/test/java` per G-1), calls `source_store.put_file(path)` per file, returns a mapping `{class_fqn: source_hash}`. Encoding errors recorded (not raised) for the verification report.
- [x] T050 [P] [US1] Unit test `tests/unit/test_source_loader.py` — directory walk respects the filter (a fixture with both `src/main/java` and `src/test/java` produces only main entries); encoding-error capture (a deliberately non-UTF-8 file is recorded in the result).

### Generated-method detection (FR-003)

- [x] T051 [P] [US1] Implement `src/code_analyzer/scanner/generated_detector.py` — four-signal cascade per `contracts/scanner.md` Generated-method detection cascade: `@Generated` annotations (3 FQN variants), Lombok signals (`@Data`/`@Value`/`@Getter`/`@Setter`/`@AllArgsConstructor`/`@NoArgsConstructor`/`@RequiredArgsConstructor`/`@Builder`/`@SuperBuilder` plus method-pattern match), JPA static metamodel (class name ends `_` plus `@StaticMetamodel`), synthetic flag fallback. Bias toward "user-written when uncertain".
- [x] T052 [P] [US1] Unit test `tests/unit/test_generated_detector.py` — table-driven with ~30 cases: 3 `@Generated` variants, 8 Lombok patterns (getter, setter, equals, hashCode, toString, builder, all-args constructor, no-args constructor), JPA metamodel, synthetic, plus negative cases (similar-shaped user-written methods that must NOT classify as generated).

### Trivial-method detection (FR-036, MVP per Complexity Tracking C-1)

- [x] T053 [P] [US1] Implement `src/code_analyzer/scanner/trivial_detector.py` — five structural shapes per `contracts/scanner.md` Trivial-method detection and [`research.md`](./research.md) §6: empty body, single-statement field accessor, single-statement delegate, single-statement return-of-constant, constructor with field assignments. Uses `SourceStore.get_method_source()` for source-text inspection. Skips methods already marked `is_generated=True`. Bias toward "non-trivial when uncertain".
- [x] T054 [P] [US1] Unit test `tests/unit/test_trivial_detector.py` — table-driven with ~50 cases: 5 positive examples per shape (25 total), plus 5 negative examples per shape (similar-looking non-trivial methods that must NOT classify as trivial — 25 total). Cover edge cases: getter-shaped method on a class without the named field (must be non-trivial), single-line return that calls a method with side effects (must be non-trivial).

### Scanner orchestration and CLI

- [x] T055 [US1] Implement `src/code_analyzer/scanner/scanner.py` — `Scanner` class orchestrating the 10-step workflow per `contracts/scanner.md` Scan workflow: reactor discovery → compile → jQAssistant scan → Cypher queries → translation → source loading → generated detection → trivial detection → graph write → verification report. Returns `VerificationReport` (Pydantic). Error-handling per the contract's error contract table.
- [x] T056 [US1] Implement `src/code_analyzer/cli/scan_cmd.py` — Typer command per [`contracts/cli-commands.md`](./contracts/cli-commands.md) `scan` command: flags `<project-path>`, `--backend`, `--reset`, `--module`, plus common flags. Wires backend marker. Exit codes 0 / 1 / 2 per the contract.
- [x] T057 [US1] Wire `scan_cmd` into `src/code_analyzer/main.py` so `code-analyzer scan` works.
- [x] T058 [US1] Implement `src/code_analyzer/cli/export_cmd.py` and `src/code_analyzer/cli/import_cmd.py` — round-trip JGF export/import per `contracts/cli-commands.md` commands 6 and 7. Wire into `main.py`.

### US1 integration tests

- [x] T059 [US1] Integration test `tests/integration/test_multimodule_fixture.py::test_scan_multimodule_fixture` per `contracts/scanner.md` integration test obligations. Asserts: 3 ModuleNodes; parent has `packaging="pom"`; web → domain DEPENDS_ON; controller/service/repository stereotypes; Lombok-generated methods marked; cross-module INVOKES edges; SourceStore populated; no `src/test/java` nodes.
- [x] T060 [US1] Integration test `tests/integration/test_multimodule_fixture.py::test_backend_parity` per `contracts/graph-store.md` test obligations. Runs scan against both backends, asserts node count, edge count by kind, stereotype distribution, and per-node structural-field equivalence. **Hard Gate II + SC-016 verification.**
- [x] T061 [US1] Integration test `tests/integration/test_multimodule_fixture.py::test_graph_no_content_embedded` per `contracts/graph-store.md` test obligations. Inspects JGF file contents, asserts no method-body text / spec text / summary text / Markdown headings appear in any node property. **Hard Gate I verification.**
- [x] T062 [US1] Integration test `tests/integration/test_multimodule_fixture.py::test_export_import_round_trip` — scan to Neo4j, `export-graph` to JGF, `import-graph` back into a different Neo4j database, assert node count + edge count + stereotype distribution match. **FR-005 verification.**
- [x] T063 [US1] Integration test `tests/integration/test_multimodule_fixture.py::test_scan_no_llm_key` — clears `ANTHROPIC_API_KEY`, runs `code-analyzer scan`, asserts exit 0 and no LLM-related events in the log file. **FR-006 / SC-007 verification.**

**Checkpoint**: User Story 1 is fully functional. `code-analyzer scan multimodule-fixture/ --reset` produces a graph with all expected structural information. `pytest tests/integration/test_multimodule_fixture.py -v -k "scan or backend_parity or graph_no_content or export_import or scan_no_llm_key"` passes. **MVP Slice 1 complete.**

---

## Phase 4: User Story 2 — Enrich each method with a grounded specification (Priority: P2)

**Goal**: A developer with a scanned graph runs `code-analyzer enrich`. The tool produces a `MethodSpec` with confidence-graded fields for every non-generated, non-trivial method, then runs an audit phase that samples 10% of fresh specs and applies the warn/fail thresholds. Re-running on unchanged source makes zero LLM calls.

**Independent Test**: After Phase 3 produces a graph for the fixture, run `pytest tests/integration/test_multimodule_fixture.py -k "enrich or audit or idempotent or incremental"` — assert specs populated with confidence per field, audit report present, second run produces zero new LLM calls.

### Enrichment

- [x] T064 [US2] Implement `src/code_analyzer/enrichment/__init__.py` empty; `src/code_analyzer/enrichment/walker.py` — `walk_methods(graph_store, module_filter)` returns methods in caller-depth order (reverse-topological over INVOKES, with FQN tie-break). Skips `is_generated` and `is_trivial` methods.
- [x] T065 [P] [US2] Unit test `tests/unit/test_walker.py` — given a hand-built `JsonGraphStore` with INVOKES edges (including a cycle), assert reverse-topological order with deterministic FQN tie-break, and that generated/trivial methods are filtered out.
- [x] T066 [US2] Implement `src/code_analyzer/enrichment/prompt_builder.py` — `build_enrichment_prompt(method, graph_store, source_store, spec_store) -> tuple[str, str]` per `contracts/enricher.md` Prompt building section. Produces `(system_prompt, user_prompt)`. System prompt versioned via `PROMPT_VERSION_ENRICHMENT_V1 = "enrichment-v1.0"`. Body of system prompt per build prompt §9.
- [x] T067 [P] [US2] Unit test `tests/unit/test_prompt_builder_enrichment.py` — given a method node and its graph context, assert the user prompt contains: method FQN, signature, source code, class context (FQN, stereotype, fields), callee context (FQNs of invoked methods, plus their `purpose` if spec'd), caller FQN list, annotations.
- [x] T068a [US2] Implement `src/code_analyzer/enrichment/enricher.py` part 1 — core `Enricher` class per [`contracts/enricher.md`](./contracts/enricher.md) Interface (constructor + `enrich` shell) and the cached/rebound/fresh decision logic. For each method: compute `current_spec_hash` from `SourceStore.get_method_source(...)`; on CACHED — skip with cached log event; on REBOUND — `update_node` with existing hash; on FRESH — call `prompt_builder.build_enrichment_prompt`, `llm_client.complete_with_tool(tool_name="submit_method_spec", ...)`, write to `SpecStore`, `update_node`. Sequential execution (no concurrency). No cost guardrail, no dry-run, no progress bar yet.
- [x] T068b [US2] Extend `Enricher.enrich` with cost-guardrail + flag handling per [`contracts/enricher.md`](./contracts/enricher.md): pre-call check `cost_tracker.total_usd() + estimated_call_cost > max_cost` raising `BudgetExceededError` with partial-work-preserved state; `dry_run=True` short-circuits before any LLM call and returns `CostProjection`; `module_filter` substring match against `module.id`; `force=True` bypasses cache and rebind. Depends on T068a.
- [x] T068c [US2] Add Rich progress bar to `Enricher.enrich` per [`contracts/enricher.md`](./contracts/enricher.md) Progress feedback section: counters for CACHED / REBOUND / FRESH, running cost (USD + tokens), ETA. Updates every 100 ms or every 10 methods. Depends on T068a.
- [x] T069 [US2] Implement `src/code_analyzer/cli/enrich_cmd.py` — Typer command per `contracts/cli-commands.md` `enrich` command. Flags include `--audit-ratio`, `--audit-warn-threshold`, `--audit-fail-threshold`, `--no-audit`, `--max-cost`, `--dry-run`, `--module`, `--force`. Exit codes 0 / 1 / 2 / 3. Wire into `main.py`.

### Audit

- [x] T070a [US2] Implement `src/code_analyzer/enrichment/auditor.py` part 1 — core `Auditor` class per [`contracts/auditor.md`](./contracts/auditor.md) Interface and Per-method audit section: deterministic seeded sampling (seed defaults to hash of run-start timestamp; tests inject a fixed seed); audit prompt builder; `llm_client.complete_with_tool(tool_name="submit_audit_result", ...)` per sampled method; parse `AuditResult`; update `method_node.audit_status` to `"passed"` / `"failed"` via `graph_store.update_node`. Per-element semantics only — no aggregate threshold logic yet.
- [x] T070b [US2] Extend `Auditor` with aggregate threshold logic + report writer + mode handling per [`contracts/auditor.md`](./contracts/auditor.md): compute `pass_rate = passed / total_audited`; classify as PASSED / WARNED / FAILED against `warn_threshold` and `fail_threshold`; emit `audit.threshold.warn_crossed` / `audit.threshold.fail_crossed` events; write `output/reports/audit-<ISO>.md` via `reports.write_audit_report`. Add embedded vs standalone mode dispatch (embedded uses fresh-from-this-run pool; standalone uses entire `SpecStore`); `re_audit=True` includes already-audited specs. Depends on T070a.
- [x] T071 [P] [US2] Unit test `tests/unit/test_auditor.py` — sampling determinism (same seed → same sample); threshold logic parametrized over `(pass_rate, warn, fail)` × {PASSED, WARNED, FAILED}; per-element-vs-aggregate distinction.
- [x] T072 [US2] Implement `src/code_analyzer/cli/audit_cmd.py` — Typer command per `contracts/cli-commands.md` `audit` command. Flags include `--ratio`, `--warn-threshold`, `--fail-threshold`, `--re-audit`, `--module`, common flags. Exit codes 0 / 2 / 3. Wire into `main.py`.

### US2 integration tests

- [x] T073 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_enrich_multimodule_fixture` per `contracts/enricher.md` integration test obligations. Uses `mocked_llm_enrichment`. Assert: every non-generated, non-trivial method gets a `spec_hash`; generated and trivial methods do not; `MethodSpec` retrievable from `SpecStore`; every `GradedField` has a `confidence`; counters CACHED=0, REBOUND=0, FRESH=`<expected count>` on first run.
- [x] T074 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_idempotent_rerun` per `contracts/content-stores.md` cross-cutting test obligations. Run pipeline twice; assert second run made zero LLM calls; assert produced specs are byte-identical (modulo `generated_at` field). **Hard Gate IV + Strong Principle V verification.**
- [x] T075 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_incremental_rerun` per `contracts/content-stores.md`. Mutate one method's source; re-run enrich; assert exactly one FRESH call, the rest CACHED or REBOUND. **FR-012 verification.**
- [x] T076 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_enrich_cost_guardrail` — with `--max-cost` set just below projected cost, assert clean abort with `BudgetExceededError` and partial work preserved (some methods spec'd, some not). **FR-025 / SC-011 verification.**
- [x] T077 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_enrich_dry_run` — assert zero LLM calls; cost projection report emitted. **FR-024 / SC-012 verification.**
- [x] T078 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_enrich_module_filter` — `--module domain` enriches only domain-module methods. **`--module` flag verification.**
- [x] T079 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_enrich_force` — populated cache; second run with `--force`; assert all methods become FRESH.
- [x] T080 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_audit_thresholds` — parametrized over `(failure_rate, expected_classification)`: 0.05 → PASSED, 0.15 → WARNED, 0.30 → FAILED. **FR-010 / SC-005 verification.**
- [x] T081 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_audit_no_audit_flag` — `enrich --no-audit` produces no audit report and no `audit_status` set on any method.
- [x] T082 [US2] Integration test `tests/integration/test_multimodule_fixture.py::test_audit_re_audit` — run audit, then re-audit on same specs; assert second-run results overwrite first-run results.

**Checkpoint**: User Story 2 is fully functional. The fixture has full `MethodSpec`s with audit results. Re-running enrich on unchanged source costs nothing. **MVP Slice 2 complete.**

---

## Phase 5: User Story 3 — Synthesize hierarchical Markdown documentation (Priority: P3)

**Goal**: A developer with an enriched graph runs `code-analyzer synthesize`. The tool emits Markdown to `output/docs/`: per-module `architecture.md` documents, optional per-package and per-subsystem documents based on adaptive thresholds, and a top-level `system-overview.md`. Mermaid diagrams validate. Re-running on unchanged inputs makes zero LLM calls.

**Independent Test**: After Phases 3–4, run `pytest tests/integration/test_multimodule_fixture.py -k "synthesize"` — assert all expected Markdown files written, FQN references resolve, Mermaid blocks valid, second run is byte-identical with zero new LLM calls.

### Mermaid validator

- [x] T083 [P] [US3] Implement `src/code_analyzer/synthesis/__init__.py` empty; `src/code_analyzer/synthesis/mermaid.py` — `MermaidValidationResult`, `extract_mermaid_blocks`, `validate_mermaid_block`, `validate_markdown`, `replace_block_with_fallback` per [`contracts/mermaid-validator.md`](./contracts/mermaid-validator.md). Implements all four checks (diagram-type declaration, bracket balance, arrow syntax, node identifier characters).
- [x] T084 [P] [US3] Unit test `tests/unit/test_mermaid.py` per `contracts/mermaid-validator.md` test obligations. Each of the four checks has positive and negative cases. Edge cases: empty block, comment-only block, single-line, very long block. `extract_mermaid_blocks` cases: zero / one / many / nested code fences. Curated corpus of real-world LLM-generated Mermaid (~10 samples, mix of valid and invalid).

### Prompt builders and per-level summaries

- [x] T085 [US3] Implement `src/code_analyzer/synthesis/prompt_builder.py` — versioned prompt templates per build prompt §11.1–§11.5: `PROMPT_VERSION_SYNTHESIS_CLASS_V1`, `_PACKAGE_V1`, `_MODULE_V1`, `_SUBSYSTEM_V1`, `_OVERVIEW_V1`. Functions: `build_class_prompt`, `build_package_prompt`, `build_module_prompt`, `build_subsystem_prompt`, `build_system_overview_prompt`. All confidence-aware per `data-model.md` §7.
- [x] T086 [P] [US3] Unit test `tests/unit/test_prompt_builder_synthesis.py` — given grounding inputs, assert each prompt contains the expected sections, only references entities that appear in inputs, and includes the confidence rubric instruction.
- [x] T087 [US3] Implement `src/code_analyzer/synthesis/class_summary.py` — `synthesize_class(class_node, graph_store, spec_store, summary_store, llm_client) -> ClassSummary`. Cache check via `inputs_hash`; LLM call if miss; Mermaid validation with one retry then fallback; summary write.
- [x] T088 [P] [US3] Implement `src/code_analyzer/synthesis/package_summary.py` — `synthesize_package(...)`. Same shape as class_summary.
- [x] T089 [P] [US3] Implement `src/code_analyzer/synthesis/module_doc.py` — `synthesize_module(...)`. Inputs are class summaries (collapsed mode) or package summaries (package-level mode). Output written to `output/docs/modules/<safe-encoded-coordinate>/architecture.md`.
- [x] T090 [P] [US3] Implement `src/code_analyzer/synthesis/subsystem_summary.py` — `synthesize_subsystem(...)`. Output written to `output/docs/subsystems/<id>.md`.
- [x] T091 [P] [US3] Implement `src/code_analyzer/synthesis/system_overview.py` — `synthesize_system_overview(...)`. Output written to `output/docs/system-overview.md`.

### Synthesizer orchestration and CLI

- [x] T092a [US3] Implement `src/code_analyzer/synthesis/synthesizer.py` part 1 — core `Synthesizer` class with cascade orchestration per [`contracts/synthesizer.md`](./contracts/synthesizer.md) Cascade order section. Drives the cascade: class summaries (T087) → optional package summaries (T088) → module documents (T089) → optional subsystem summaries (T090) → system overview (T091). Cache-first at every level (`summary_store.has_*` checks before LLM calls). No adaptive-hierarchy decision yet — assume collapsed mode for first cut. No audit gate, no FR-016 lint, no cost guardrail.
- [x] T092b [US3] Extend `Synthesizer` with audit-failure gate + adaptive-hierarchy decision + subsystem clustering per [`contracts/synthesizer.md`](./contracts/synthesizer.md). Audit gate: read latest audit report; if `classification == FAILED` and `ignore_audit_failure=False`, raise `AuditFailureBlocksSynthesisError` referencing the audit report path. Adaptive: per-module `package_threshold = 30` (from `SynthesisConfig`) and repo-wide `subsystem_threshold = 10` per [`research.md`](./research.md) §12; log decision per module via `synthesis.module.completed.level_used`. Subsystem clustering: naming-prefix heuristic per [`research.md`](./research.md) §7 with `[synthesis.subsystem_overrides]` config support. Depends on T092a.
- [x] T092c [US3] Extend `Synthesizer` with FR-016 reference-lint pass + cost guardrail per [`contracts/synthesizer.md`](./contracts/synthesizer.md). FR-016 lint: post-process each generated Markdown document, regex-match FQN-shaped strings, check each against `graph_store.get_node(...)`, log unmatched FQNs as `synthesis.reference_lint.warning`, include count in synthesis report. Cost guardrail: pre-call check before each LLM call against `--max-cost` raising `BudgetExceededError` with partial output preserved (Markdown files written so far stay on disk). Depends on T092a.
- [x] T093 [US3] Implement `src/code_analyzer/synthesis/writer.py` — filesystem output helpers (safe-encode coordinate, ensure-dir, write Markdown atomically).
- [x] T094 [US3] Implement `src/code_analyzer/cli/synthesize_cmd.py` — Typer command per `contracts/cli-commands.md` `synthesize` command. Flags `--max-cost`, `--dry-run`, `--module`, `--force`. Exit codes 0 / 1 / 2 / 4. Wire into `main.py`.

### US3 integration tests

- [x] T095 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_multimodule_fixture` per `contracts/synthesizer.md` integration test obligations. Assert: `output/docs/system-overview.md` exists; module documents exist for `domain` and `web` (parent skipped — packaging=pom); no subsystem documents (project has 2 < 10 modules); no package documents (each module has < 30 classes); each Markdown contains expected section headings; all FQN references resolve to graph nodes.
- [x] T096 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_idempotent` — re-run synthesize; assert zero new LLM calls and byte-identical Markdown output. **FR-019 verification.**
- [x] T097 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_incremental` — mutate one class summary's input hash; re-run; assert only that class's chain regenerates. **FR-020 verification.**
- [x] T098 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_aggregator_passthrough` — assert no module document written for parent (packaging=pom). **FR-018 verification.**
- [x] T099 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_audit_blocks_synthesis` — set audit FAILED via `mocked_llm_audit(failure_rate=0.30)`; assert `synthesize` aborts with exit 4 and clear message; assert `synthesize --force` proceeds. **FR-010 / SC-013 verification.**
- [x] T100 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_mermaid_validation` — `mocked_llm_synthesis` returns invalid Mermaid first call, valid second call; assert success with `synthesis.mermaid.retry` logged. **Mermaid-retry path verification.**
- [x] T101 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_mermaid_fallback` — `mocked_llm_synthesis` returns invalid Mermaid both calls; assert success with the block replaced by the build-prompt §11.6 fallback note. **Mermaid-fallback path verification.**
- [x] T102 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_dry_run` — assert zero LLM calls; cost projection report emitted.
- [x] T103 [US3] Integration test `tests/integration/test_multimodule_fixture.py::test_synthesize_module_filter` — with cache populated, `--module web` regenerates only web module documents; system overview always regenerates.

**Checkpoint**: User Story 3 is fully functional. The fixture has complete Markdown documentation in `output/docs/`. Re-running synthesize on unchanged inputs costs nothing. **MVP Slice 3 complete — full pipeline operational.**

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: End-to-end orchestration (`run-all`), cost analytics command, structured-log discipline, performance verification, and the build-prompt editorial follow-up flagged in `plan.md` Complexity Tracking.

### `run-all` and cost commands

- [x] T104 Implement `src/code_analyzer/cli/run_all_cmd.py` — Typer command per `contracts/cli-commands.md` `run-all` command. Forwards to `scan` → `enrich` → `synthesize` in sequence. Aborts on hard failure (exit 1 or 4). On exit 2 (cost abort) summarizes and stops. On exit 3 (audit failed) skips synthesize. Wire into `main.py`.
- [x] T105 [P] Implement `src/code_analyzer/cli/cost_cmd.py` — Typer command per `contracts/cli-commands.md` `cost` command. Parses structured log files via the `logging_events.py` namespace; aggregates totals; emits Markdown report. Flags `--from-log`, `--all-runs`, `--breakdown`, `--output`. Wire into `main.py`.
- [x] T106 [P] Unit test `tests/unit/test_cost_cmd.py` — given a fixture log file with known events, assert the parsed totals match. Per-stage breakdown, multi-run aggregation.

### End-to-end and live integration tests

- [x] T107 Integration test `tests/integration/test_run_all.py::test_run_all_multimodule_fixture` — full pipeline against the synthetic fixture with mocked LLMs; assert all stages produced their expected output and the run completes with exit 0. **SC-014 verification (mocked).**
- [x] T108 Integration test `tests/integration/test_user_project.py::test_scan_user_project` — gated on `CODE_ANALYZER_TEST_PROJECT` env var; runs scan against the user's real project; asserts at least one ModuleNode, at least one controller/service/repository stereotype, at least one generated method, populated SourceStore, verification report written. **No LLM key required.**
- [x] T109 Integration test `tests/integration/test_user_project.py::test_full_pipeline_live_llm` — gated on `CODE_ANALYZER_TEST_PROJECT` + `ANTHROPIC_API_KEY` + pytest `--live-llm` flag. Runs full `run-all` against the user's project. Asserts exit 0, all expected output files exist, no audit failure, system overview is non-empty. **SC-014 verification (live).**
- [x] T110 Integration test `tests/integration/test_user_project.py::test_performance_budgets` — same gating as T109. Wraps each stage with `time.monotonic()`; asserts scan ≤ 30 min (FR-026 / SC-001), enrich ≥ 1,000 methods/hour averaged (FR-028 / SC-002), synth ≤ 30 min (FR-027 / SC-003). Records timings in the report. **G-3 verification.**

### Cross-cutting verification

- [x] T111 [P] Add a `ruff` rule in `ruff.toml` (or `pyproject.toml`) banning `BLE` (`bare-except`) and a custom check (`# noqa: BLE001` requires inline justification comment). **Constitution Principle X automated enforcement.**
- [x] T112 [P] Update `tests/unit/test_logging_config.py::test_event_keys_in_namespace` (originally created in T016) to cover all source files now that the codebase is complete; assert no `logger.{...}` call uses an event key not defined in `logging_events.py`.
- [x] T113 [P] Build prompt editorial follow-up: edit `code-analyzer-build-prompt.md` to (a) move `is_trivial` detection language from §12 step 10 into §12 step 4, (b) update §5.1's `is_trivial` comment to remove the "always False during pass 1" phrase, (c) drop `--live-llm` from the §6.2 / §6.3 CLI flag tables, leaving only the pytest-flag mention. Per `plan.md` Complexity Tracking C-1 follow-up and `research.md` §10.

### Documentation pass

- [x] T114 Update `README.md` to reflect actual implementation (replace any scaffold placeholders): supported-version matrix from G-2, the eight CLI commands at a glance, link to `quickstart.md` and `specs/001-mvp-pipeline/` artifacts.
- [x] T115 [P] Refresh `quickstart.md` against the real CLI surface: confirm every command and flag mentioned exists in code; correct any drift; add troubleshooting entries discovered during Phases 3–5.
- [x] T116 [P] Refresh `config.toml.example` (touched in T007) so every config key documented matches what `config.py` validates.
- [x] T117 Run the full pytest suite (`pytest tests/ -v`) plus `ruff check .` plus `mypy src/`; fix any remaining issues. **Final green-bar gate.**

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: No dependencies. Tasks marked `[P]` after T001 can run in parallel.
- **Phase 2 (Foundational)**: Depends on Phase 1. **BLOCKS all user-story phases.** Within Phase 2, the dependency chain is: `models.py` (T017a → T017b → T017c, sequential) → `store.py` Protocol (T019) → `json_store.py` + `neo4j_store.py` (T020 / T021, parallel) → conformance + parity tests (T022–T025). Content stores (T026–T032) and `llm/client.py` (T033–T035) and `reporting/*` (T036–T038) and `cli/common.py` (T039) all parallel after T017c.
- **Phase 3 (User Story 1)**: Depends on Phase 2. Self-contained (no LLM, no enrichment).
- **Phase 4 (User Story 2)**: Depends on Phase 2 and on Phase 3 producing a graph (the integration tests use Phase 3's scanner against the fixture).
- **Phase 5 (User Story 3)**: Depends on Phase 4 producing specs.
- **Phase 6 (Polish)**: Depends on Phases 3–5 for the `run-all` and live tests; cross-cutting tasks (T111–T112) can begin earlier opportunistically.

### User Story Dependencies (per `spec.md` Why-this-priority sections)

- **US1 (P1)** — independent, no dependencies on other user stories. **Can ship as MVP increment 1.**
- **US2 (P2)** — depends on US1's graph output as input (the integration tests run scan first). Spec says "depends on User Story 1".
- **US3 (P3)** — depends on US2's specs as input. Spec says "depends on User Story 2".

### Within Each User Story

- Models / Protocols → implementation → CLI → integration tests, in that order.
- Implementation tasks marked `[P]` operate on different files and can run in parallel.
- Integration tests run after their implementation tasks complete (they verify the implementation).

### Parallel Opportunities

- **Phase 1**: T002–T011 are all `[P]` after T001 — different files, no interdependencies.
- **Phase 2**: After T017c (models complete), most foundational work splits into three independent tracks:
  - Track A (graph backends): T019 → T020/T021 → T022–T025.
  - Track B (content stores): T026–T032 — each store independent.
  - Track C (LLM + reporting + CLI common): T033–T039.
- **Phase 3**: T044–T046 (Maven), T047–T050 (translator + source loader), T051–T054 (detectors) split into three parallel tracks.
- **Phase 4**: Walker + prompt-builder (T064–T067) parallel with the eventual auditor work after T068a / T068b / T068c land.
- **Phase 5**: Mermaid validator (T083–T084) and per-level summary modules (T087–T091) parallelize after the prompt-builder lands.
- **Phase 6**: T104 (run-all) sequential with everything else; T105–T117 mostly parallel.

### Cross-cutting prereqs

- T021 (`mocked_llm_*` fixtures + `--live-llm` flag) is a prereq for **every** integration test in Phases 4–6. T034 satisfies this.

---

## Parallel Example: Phase 2 (Foundational)

After T017c (`graph/models.py` complete) lands, the three tracks can proceed in parallel:

```bash
# Phase-2 entry: must complete T017a → T017b → T017c sequentially first.

# Track A: graph backends and tests
Task: "Implement GraphStore Protocol in src/code_analyzer/graph/store.py"     # T019
Task: "Implement JsonGraphStore in src/code_analyzer/graph/json_store.py"      # T020
Task: "Implement Neo4jGraphStore in src/code_analyzer/graph/neo4j_store.py"    # T021 (parallel with T020)
Task: "Unit test JsonGraphStore in tests/unit/test_json_store.py"              # T022
Task: "Unit test Neo4jGraphStore in tests/unit/test_neo4j_store.py"            # T023 (parallel with T022)
Task: "Static-import gate test in tests/unit/test_imports.py"                  # T025

# Track B: content stores
Task: "Implement SourceStore in src/code_analyzer/graph/source_store.py"       # T026
Task: "Implement SpecStore in src/code_analyzer/graph/spec_store.py"           # T028
Task: "Implement SummaryStore in src/code_analyzer/graph/summary_store.py"     # T030
# (with their tests T027 / T029 / T031 / T032 in parallel)

# Track C: LLM + reporting + CLI common
Task: "Implement LLMClient in src/code_analyzer/llm/client.py"                 # T033
Task: "Build respx mock fixtures in tests/conftest.py"                         # T034
Task: "Implement CostTracker in src/code_analyzer/reporting/cost_tracker.py"   # T036
Task: "Implement reports module in src/code_analyzer/reporting/reports.py"     # T038
Task: "Implement cli/common.py for shared CLI utilities"                       # T039
```

## Parallel Example: Phase 3 (User Story 1)

```bash
# Detector pair — independent files
Task: "Implement scanner/generated_detector.py"                               # T051
Task: "Implement scanner/trivial_detector.py"                                  # T053
Task: "Unit test generated_detector.py"                                        # T052
Task: "Unit test trivial_detector.py"                                          # T054

# Maven + source loader — independent files
Task: "Implement scanner/maven.py"                                             # T044
Task: "Implement scanner/compile.py"                                           # T045
Task: "Implement scanner/source_loader.py"                                     # T049
```

---

## Implementation Strategy

### MVP First (User Story 1 only) — Ship a structural scanner

1. Complete **Phase 1** (Setup): project skeleton + fixture, ~12 tasks.
2. Complete **Phase 2** (Foundational): graph models + both backends + content stores + LLM client + reporting + logging, ~26 tasks.
3. Complete **Phase 3** (US1): scanner + verification report + scan CLI + export/import, ~24 tasks.
4. **STOP and VALIDATE**: `code-analyzer scan multimodule-fixture/` produces a graph; `pytest tests/integration/test_multimodule_fixture.py -k "scan or backend_parity or graph_no_content or export_import"` all pass.
5. Useful as is: a developer can scan a Spring Boot project and inspect its structural graph in Neo4j Browser without needing an Anthropic API key. **Constitution Principle IX checkpoint reached.**

### Incremental Delivery

1. Setup + Foundational + US1 → **MVP Slice 1**: structural-graph-only tool (works without any LLM). Validate against the user's real project (T108 test).
2. Add US2 → **MVP Slice 2**: per-method enriched specs with confidence + audit. Now produces useful method-level documentation.
3. Add US3 → **MVP Slice 3**: full pipeline with hierarchical Markdown synthesis. Production-ready MVP.
4. Add Polish (Phase 6) → **MVP final**: `run-all`, cost analytics, performance budgets verified on the user's real project, build-prompt editorial follow-up landed.

Each slice ends in a checkpoint where the analyzer is independently useful. No slice depends on the next.

### Solo-Developer Strategy

This project is single-developer. The `[P]` markers describe **task-level independence**, not parallelism in the sense of multi-developer teams. Practically:

- Within a phase, work tasks roughly in the listed order; jump to a `[P]` sibling when blocked.
- Commit at task granularity per Constitution Principle IX. Each task is sized to fit within a 30–90 minute focused session.
- Run the relevant unit / integration test after every implementation task; never accumulate untested implementation.
- Use the integration tests to drive — when a US's integration test passes, that user-story slice is done.

---

## Notes

- `[P]` markers indicate file-level independence; sequential developer execution is fine.
- Every task names exact file paths (single project, `src/`-layout per `plan.md`).
- Tests are interleaved with implementation; the constitution and the spec both demand verification per user story.
- Mocked-LLM tests (Phases 3–5 integration tests using `mocked_llm_*` fixtures) consume zero API budget; live tests are gated.
- The build-prompt editorial follow-up (T113) is documentation-only and does not block any task.
- Output of every stage is content-addressed and idempotent — re-running tasks during development is safe and cheap.
- The full task list intentionally exceeds the spec's typical 60–80 tasks because (a) the constitution mandates the static-gate and parity tests as deliverables, (b) the spec has 37 FRs and 16 SCs to cover, (c) Strong Principle IX requires that every implementation task have an explicit verification artifact (a passing test, a working command, a written report).
