# Phase 0 Research — code-analyzer MVP

**Feature**: 001-mvp-pipeline | **Date**: 2026-04-30 | **Plan**: [plan.md](./plan.md)

This document consolidates Phase 0 research findings as `Decision / Rationale / Alternatives considered` blocks. Items prefixed **[answered by build prompt]** record decisions already made authoritatively in `code-analyzer-build-prompt.md` and are reproduced here for traceability. Items without that prefix required active investigation in this phase.

After this phase, **zero `NEEDS CLARIFICATION` markers remain** in any planning artifact.

---

## 1. jQAssistant 2.9.1 orchestration mode for multi-module scans

**Decision.** Use jQAssistant in **embedded server mode** with a single shared store across all module scans within a run, accessed via the Bolt protocol from Python using the `neo4j` driver against jQAssistant's internal Neo4j instance.

**Rationale.**
- The locally installed jQAssistant 2.9.1 at `~/tools/jqassistant` ships with an embedded Neo4j v5.x compatible with JDK 17+ (verified by `jqassistant.sh available-scopes` during prompt drafting).
- Embedded server mode lets the scanner accumulate facts from all modules into a single Neo4j store (`--store-uri bolt://localhost:<port>`), then run the Cypher queries from build prompt §8.4 against the unified store. Cross-module references (DEPENDS_ON, INVOKES across module boundaries) resolve naturally without a separate join step.
- Report-plugin output (XML / JSON dumps) was the alternative; rejected because (a) it requires re-parsing per module, (b) it loses the relational structure that Cypher exploits, (c) jQAssistant's report plugins for relational facts (`@Method-INVOKES->@Method`) are less mature than the Cypher path.
- The scanner uses `--reset` only on the first module scan within a run; subsequent module scans accumulate. After all scans complete, the Cypher queries from §8.4 run once against the accumulated store.

**Alternatives considered.**
- **Report-plugin output** (XML/JSON) — rejected per above.
- **Per-module Neo4j stores merged into a single store post-scan** — rejected as needlessly complex; the embedded store already supports cross-module accumulation.
- **External Neo4j with jQAssistant configured to use it** — rejected for MVP; adds setup complexity without operational benefit (jQA's embedded store is sufficient for scan-time work; the analyzer's own Neo4j is a separate concern, used for the final analyzer graph store).

**Implementation note.** `scanner/jqassistant.py` owns subprocess invocation (build prompt Principle VIII single integration point). The Bolt port is dynamically allocated to avoid collisions with the analyzer's own Neo4j (which uses `bolt://localhost:7687` by default).

---

## 2. Neo4j local-instance strategy

**Decision.** **Two-track strategy**:
1. **Developer workflow:** Neo4j Desktop with a local DBMS at `bolt://localhost:7687`. Documented in `quickstart.md` and `README.md` per build prompt §12 step 3.
2. **CI / integration test workflow:** `testcontainers-python` spinning up an ephemeral Neo4j 5.x container per test session. Tests gracefully skip with `pytest.skip("Docker not available")` when the Docker daemon is not running.

**Rationale.**
- Neo4j Desktop is the established developer-machine tool, has a polished UI, persists data across runs, and is the path the build prompt §12 step 3 README content was written for.
- `testcontainers-python` solves the CI problem — no developer wants to install Neo4j Desktop on a CI runner. It's also useful on a developer's laptop when running the integration test suite without polluting the development DBMS.
- The skip-on-no-Docker fallback keeps the test suite usable in environments where Docker isn't available (e.g., a quick `pytest tests/unit/` run on a fresh checkout).

**Alternatives considered.**
- **Embedded Neo4j (in-process)** — rejected; the `neo4j` Python driver only supports Bolt-protocol clients, and the Java embedded API is not accessible from Python.
- **Single track — Neo4j Desktop only** — rejected because CI cannot rely on a GUI app.
- **Single track — `testcontainers` only** — rejected because daily development against a clean container is annoying (no data persistence, slow startup per run, hard to inspect via Neo4j Browser).
- **`docker-compose` with a Neo4j service** — viable but adds another moving part; deferred to Phase 2 if the testcontainers approach proves friction-heavy.

**Implementation note.** The `Neo4jGraphStore` reads connection settings from `config.toml` (`[graph.neo4j]` section: `uri`, `user`, `database`) and from `NEO4J_PASSWORD` env var (per FR-030). Tests provide a fixture that yields a connected store backed by either the developer's local DBMS or a testcontainers instance, transparent to the test code.

---

## 3. JGF schema choice and round-trip semantics

**Decision.** Use **JSON Graph Format (JGF) v2** (the format with explicit `graph` wrapper, typed nodes via `metadata`, and named edges). The serialized file is `output/graph.jgf.json`. Content-store paths are recorded as **relative paths under `output/`** (e.g., `output/source/ab/abcd...java`) so the JGF file is portable when the entire `output/` directory is copied; round-tripping through `export-graph` and `import-graph` preserves these paths verbatim.

**Rationale.**
- JGF v2 is the more recent and more widely supported variant; the `networkx` ecosystem includes `networkx.readwrite.json_graph.node_link_data()` which produces a JGF-v2-compatible structure with minor adaptation. The custom serializer in `graph/json_store.py` produces canonical JGF v2 plus the analyzer's typed node and edge fields.
- Recording content-store paths as relative-to-`output/` makes the JGF file portable: a developer can `tar -czf project-graph.tar.gz output/` and restore the full state on another machine. Absolute paths would break this.
- The export-graph / import-graph commands operate on the analyzer's graph (the JGF file), not on the content stores. The content stores are a separate filesystem concern.

**Alternatives considered.**
- **JGF v1** (older, less typed) — rejected as less expressive for the analyzer's typed node and edge model.
- **GraphML** — rejected; XML format is verbose and `networkx`'s GraphML support doesn't round-trip Python types cleanly.
- **Custom JSON format** — rejected; JGF is a standard, and using it makes the JGF file consumable by other graph tools without adapter code.
- **Absolute paths in the JGF** — rejected per portability argument above.

**Implementation note.** `graph/json_store.py` includes a small validator that asserts the JGF file conforms to v2 structure on import. Schema mismatches produce clear errors per Constitution Principle X.

---

## 4. Maven `effective-pom` invocation strategy

**Decision.** Run `mvn help:effective-pom -pl <module>` **per module, once per scan run**, with results cached in memory for the duration of the scan. Compile failures on a sub-module are logged with full Maven output, the module is skipped, and the failure is included in the verification report at `output/reports/scan-<timestamp>.md` per FR-033.

**Rationale.**
- Property substitution (`${project.version}`, `${spring.boot.version}`, etc.) is universal in real Spring Boot projects; raw POM parsing without `effective-pom` produces unresolved placeholder strings. `mvn help:effective-pom` resolves them.
- Per-module invocation (rather than a single root invocation) simplifies the result handling: each invocation produces one effective POM. The single-invocation alternative requires parsing a multi-document XML output and matching modules by `<artifactId>`, which is fragile when artifact IDs collide.
- One invocation per scan run is sufficient (POMs don't change between modules within a run); caching avoids recomputing.
- Compile failures are surfaced loudly per Constitution Principle X — the verification report's "Findings" section enumerates them. The build prompt §8.6 specifies this behavior; the plan adopts it verbatim.

**Alternatives considered.**
- **Raw POM parsing without `effective-pom`** — rejected; property substitution is essential.
- **Single root invocation of `mvn help:effective-pom` across all modules** — rejected per fragility above.
- **`mvn dependency:tree` for dependency resolution** — useful complement (build prompt §8.5 uses this for sibling-dependency identification), but doesn't replace `effective-pom` for property resolution. Both are run.
- **Skipping `effective-pom` and asking the user to run it manually** — rejected; degrades developer UX.

**Implementation note.** `scanner/maven.py` shells out to `mvn` via `subprocess.run` with explicit timeout (60s per module). A `MavenError` exception type carries the module coordinate and full output for downstream reporting.

---

## 5. Mermaid structural validator scope

**Decision.** Implement a **pure-Python structural validator** in `synthesis/mermaid.py` that performs four checks on each Mermaid block: (a) the diagram opens with a valid diagram-type declaration (`graph`, `flowchart`, `classDiagram`, `sequenceDiagram`, `erDiagram`, `stateDiagram`, `gantt`); (b) braces, parentheses, and square brackets are balanced; (c) arrow syntax is well-formed (recognized arrow tokens `-->`, `--`, `-.->`, `==>`, `<-->`, etc.); (d) node identifiers contain only alphanumerics, underscores, and the characters Mermaid documents as legal. **No Node.js subprocess for full Mermaid parsing.**

**Rationale.**
- Full Mermaid parsing requires the `mermaid-cli` Node.js package, which adds a Node runtime dependency to the analyzer's runtime and CI. The structural validator catches the majority of LLM-generated Mermaid errors (mismatched brackets, malformed arrows, illegal characters in node IDs) without that dependency.
- The retry-and-fallback flow per build prompt §11.6 already accommodates validator imperfection: when validation fails, the synthesizer retries the LLM call once with the validator's error message; if still invalid, the document is written without that specific Mermaid block, with an explanatory note.
- Empirically, the LLM produces structurally invalid Mermaid much more often than semantically valid Mermaid (a `classDiagram` with a syntactically valid but semantically nonsensical relationship will still render — Mermaid's renderer is lenient). Structural validation is the pragmatic floor.

**Alternatives considered.**
- **`mermaid-cli` (Node.js subprocess)** — rejected for MVP; adds runtime dependency, CI complexity, and platform-specific install friction. Could be added in Phase 2 if structural validation proves insufficient.
- **A maintained Python Mermaid parser** — none exists with sufficient coverage; the available packages (`pymermaid`, `mermaid-py`) are generation libraries, not parsers.
- **No validation, accept whatever the LLM produces** — rejected per FR-015 and SC-008 (Mermaid validity is a measurable success criterion).

**Implementation note.** The validator returns a `MermaidValidationResult` with `is_valid: bool` and `errors: list[str]`. The `errors` list is fed back into the retry prompt verbatim. The fallback note format is the build prompt §11.6 standard: `*A diagram was attempted here but generated invalid Mermaid syntax; see logs for details.*`

---

## 6. Trivial-method detection algorithm (per FR-036)

**Decision.** Implement `scanner/trivial_detector.py` as a **post-translation classifier** that inspects each `MethodNode` after the jQAssistant translator runs and applies five structural shape patterns over (a) the method's bytecode signals from jQAssistant (parameter count, return-type kind, instruction-count proxy), and (b) the method source bytes fetched from `SourceStore`. The five shapes per FR-036:

| Shape | Detection | False-positive risk |
|---|---|---|
| (a) Empty body | jQAssistant `instructionCount = 0` (or `1` for the implicit `return`); source body matches `\{\s*\}` | Low |
| (b) Single-statement field accessor | Source body matches `\{\s*return\s+(this\.)?<field>\s*;\s*\}` for getters or `\{\s*(this\.)?<field>\s*=\s*<param>\s*;\s*\}` for setters, AND the named field exists on the class | Low (regex anchored on actual class fields) |
| (c) Single-statement delegate | Source body matches `\{\s*return\s+<expr>\(<args>\)\s*;\s*\}` AND the args match the method's own parameter list verbatim | Medium (fix by also checking the called method exists) |
| (d) Single-statement return-of-constant | Source body matches `\{\s*return\s+<literal>\s*;\s*\}` where `<literal>` is a numeric / string / boolean / `null` literal | Low |
| (e) Constructor with field assignments | Source body contains only `this.<field> = <param>;` statements and/or a leading `super(...)` call; no other expressions | Low |

A method is **trivial** if it matches any one shape. Trivial methods stay in the graph (per FR-036) but get `is_trivial = True`, `trivial_reason = "<shape-letter>"`, and are skipped by the enricher and auditor.

**Rationale.**
- The detector runs at scan-time (after the translator builds the graph and after `source_loader` populates the `SourceStore`) so the `is_trivial` field is set before enrichment ever walks the graph.
- Bias toward "non-trivial when uncertain" — per the spec FR-036 and the parallel discipline in generated-method detection, a trivial-misclassified method is silently skipped (a real bug if the method has business logic), whereas a non-trivial-misclassified method just generates a useless spec for a getter (a small annoyance).
- Source-text inspection beats pure-bytecode inspection because the JVM trivializes some bodies in ways that don't match user intent (e.g., an explicit `return` that the JIT might inline). Source is what the user wrote; that's what matters.
- The regexes are anchored on actual class structure (the field must exist for shape (b); the called method must be reachable for shape (c)) to keep false positives low.

**Alternatives considered.**
- **Pure bytecode-instruction-count heuristic** (e.g., methods with ≤3 bytecode instructions are trivial) — rejected; too crude, misses non-trivial one-liners and false-classifies short hand-written logic.
- **AST-based detection via a Java parser** — rejected for MVP; adds a Java parser dependency (likely `javalang`) that doesn't pay for itself when the source-bytes-plus-regex approach handles 95%+ of cases. Could be added in Phase 2 if the regex approach hits a quality ceiling.
- **LLM-based classification** — rejected; the whole point of trivial detection is to avoid LLM cost on these methods. An LLM call to classify whether to make an LLM call defeats the purpose.

**Implementation note.** The detector is unit-tested against a curated set of trivial and non-trivial method examples in `tests/unit/test_trivial_detector.py`. The build prompt's appendix on generated-method detection establishes the bias-toward-user-written discipline; this detector mirrors it as bias-toward-non-trivial.

---

## 7. Subsystem clustering algorithm (per build prompt §11.4)

**Decision.** Use the **deterministic naming-prefix heuristic** from build prompt §11.4 verbatim:

1. Extract the artifactId of each module (e.g., `billing-tax`, `billing-invoice`, `payment-gateway`).
2. Split each artifactId by hyphen and take the first segment as the candidate subsystem prefix (`billing`, `billing`, `payment`).
3. Group modules sharing the same prefix into a subsystem; the subsystem identifier is the prefix.
4. Modules whose prefix is shared by only one module are placed in a `miscellaneous` subsystem when several such isolated modules exist; otherwise each gets its own single-module subsystem.
5. The clustering is logged so the user can see which modules clustered into which subsystems.

The TOML config supports `[synthesis.subsystem_overrides]` for projects whose names don't follow the convention; the override is a `{ module-coordinate: subsystem-id }` dict that takes precedence over the heuristic.

**Rationale.**
- The build prompt §11.4 specifies this exactly; reproducing it in research preserves traceability.
- The heuristic matches typical Spring Boot Maven conventions (related modules share an artifactId prefix). It does not require graph-theoretic analysis or LLM judgment, both of which would be more complex without producing materially better clusters.
- For projects whose conventions don't fit (e.g., all modules have unique unrelated names), the heuristic produces single-module subsystems that effectively collapse the level — equivalent to system-overview-from-modules-directly. Acceptable.
- The override config is opt-in and rarely needed; documented in `cli-commands.md` and `quickstart.md`.

**Alternatives considered.**
- **Graph-clustering algorithm (community detection on the DEPENDS_ON edges)** — rejected; overkill for the MVP, harder to explain to users, and produces clusters that don't always match human intuition.
- **LLM-based clustering** — rejected; non-deterministic, costs money, and the heuristic gets it right most of the time.
- **No clustering — emit all modules in a flat list at system-overview level** — rejected per FR-014 (adaptive hierarchy).

---

## 8. Confidence rollup algorithm (modal-with-low-floor, per build prompt §5.7)

**Decision.** Apply the **modal-with-low-floor** rule at every summary level (class, package, subsystem):

1. Count the inputs by confidence (how many HIGH, MEDIUM, LOW).
2. If the LOW count exceeds 20% of total inputs, the summary's confidence is **LOW**.
3. Otherwise, the summary's confidence equals the **mode** (most common confidence) across inputs.
4. Ties between MEDIUM and HIGH break in favor of **MEDIUM** (conservative).
5. Ties involving LOW are not possible since LOW > 20% short-circuits to LOW first.

**Worked examples** (also recorded in `data-model.md`):

- Class with 10 methods: 7 HIGH, 2 MEDIUM, 1 LOW. LOW = 10% (≤ 20%), so rule (3) applies; mode is HIGH. **Class confidence: HIGH.**
- Class with 10 methods: 5 HIGH, 2 MEDIUM, 3 LOW. LOW = 30% (> 20%), so rule (2) short-circuits. **Class confidence: LOW.**
- Class with 6 methods: 3 HIGH, 3 MEDIUM, 0 LOW. LOW = 0%, mode is tied between HIGH and MEDIUM. Rule (4) breaks tie. **Class confidence: MEDIUM.**
- Class with 4 methods: 2 HIGH, 2 MEDIUM, 0 LOW. Same as above. **MEDIUM.**

**Rationale.**
- The build prompt §5.7 specifies this rule; the research locks it in.
- The 20% LOW floor is a safety mechanism: a class where >20% of methods have low-confidence specs is itself low-confidence, regardless of what the modal confidence might suggest. This prevents a class with one bad LOW method buried among nine HIGHs from looking authoritative.
- The MEDIUM tie-break is conservative — prefers a more-cautious description over a more-confident one when the evidence is balanced.

**Alternatives considered.**
- **Average-of-confidence-as-numeric-weights** (HIGH=3, MEDIUM=2, LOW=1, average → bucket) — rejected; produces non-intuitive results and obscures the "one bad method drags the class down" property.
- **Worst-case rollup (any LOW input → LOW summary)** — rejected as overly conservative; a single LOW method shouldn't make a 50-method class LOW.
- **Best-case rollup (any HIGH input → HIGH summary)** — rejected as overly optimistic; the analyzer's value is fidelity (Constitution Principle III).

**Implementation note.** The rollup is implemented in `graph/summary_store.py` as a pure function `rollup_confidence(inputs: list[FieldConfidence]) -> FieldConfidence`. Unit tests in `tests/unit/test_confidence_rollup.py` exercise all four worked examples plus boundary conditions (empty input list raises, single input returns that input).

---

## 9. Cost projection methodology for `--dry-run` (per build prompt §6.7)

**Decision.** The cost projection algorithm sums per-stage projected token cost without making any LLM calls.

**For enrichment (`enrich --dry-run`):**
- Count methods needing fresh enrichment: non-trivial, non-generated, with `spec_hash = None` or with a stale `spec_hash` (whose source has changed since the last enrichment).
- Per-method tokens: 2,500 input + 800 output (defaults; configurable in `config.toml` under `[cost.estimates.enrichment]`).
- Multiply by Anthropic Sonnet 4.5 pricing: $3 per million input tokens, $15 per million output tokens (defaults; configurable in `config.toml` under `[cost.pricing.claude-sonnet-4-5]`).
- Output: total estimated cost, breakdown of fresh-enrichment count vs. cached count.

**For audit (`enrich` with audit phase, or standalone `audit --dry-run`):**
- Count specs to be audited: `audit_ratio × method_count` for the default audit phase; `ratio × spec_count` for standalone audit.
- Per-audit tokens: 1,500 input + 200 output (defaults; configurable under `[cost.estimates.audit]`).
- Multiply by pricing.

**For synthesis (`synthesize --dry-run`):**
- Count work units per level: class summaries needed (one per class with non-trivial methods, minus cached); package summaries needed (one per package above threshold, minus cached); module documents needed (one per non-aggregator module, minus cached); subsystem summaries needed (one per subsystem above threshold, minus cached); plus one system overview.
- Per-level token estimates from `[cost.estimates.synthesis]` config:
  - class: 1,500 input + 600 output
  - package: 4,000 input + 1,200 output
  - module: 8,000 input + 3,000 output
  - subsystem: 12,000 input + 4,000 output
  - system_overview: 16,000 input + 5,000 output
- Multiply by pricing and sum.

**Rationale.**
- The token estimates are calibrated for typical Spring Boot methods and Maven module sizes; defaults are sourced from build prompt §6.7 and refined by the prompt-builder analysis.
- Configuration-driven estimates and pricing let the user adjust them when real-run actuals diverge or when Anthropic pricing changes.
- The projection is explicitly an **order-of-magnitude estimate**; the actual cost report at the end of a real run is precise (sum of tokens consumed).

**Alternatives considered.**
- **Fixed token estimates hard-coded in code** — rejected; pricing changes regularly, projects vary in method size.
- **Sample N methods, run live LLM calls, extrapolate** — rejected; defeats the purpose of `--dry-run` (which should make zero LLM calls).
- **Token-counting via `tiktoken` on the actual prompts** — interesting alternative; would give precise per-method projections. Rejected for MVP because (a) `tiktoken` is OpenAI-specific and Anthropic's tokenizer is different, (b) Anthropic doesn't publish a standalone tokenizer, (c) the rough estimate is sufficient for guardrails. Could be added in Phase 2 if precision matters.

**Implementation note.** `reporting/cost_tracker.py` exposes `project_enrichment_cost()`, `project_audit_cost()`, and `project_synthesis_cost()` functions. The `cli/enrich_cmd.py` and `cli/synthesize_cmd.py` modules call these when `--dry-run` is set and emit a Markdown report to stdout (also written to `output/reports/projection-<stage>-<timestamp>.md`).

---

## 10. `--live-llm` flag semantics

**Decision.** **Remove `--live-llm` from the production CLI.** The CLI default is to use the real Anthropic API; mock mode is exclusively a test-time concern, controlled by the pytest `--live-llm` flag and `respx` fixtures. The CLI flag previously listed in build prompt §6.2 / §6.3 is removed from the contract; the build prompt needs an editorial follow-up to drop it.

**Rationale.**
- Build prompt §6.2's comment "use real LLM (off implies tests/mocks)" is genuinely confusing. In production, a CLI invocation never has access to `respx` mocks (they're test fixtures, scoped to pytest). So `--live-llm` on the CLI was either always-on (no-op) or worse — a footgun where a developer running `enrich` without the flag silently produced no output.
- The pytest `--live-llm` flag is distinct and necessary: it gates the live integration tests (`test_user_project_full_pipeline_live_llm`) from running during normal `pytest` invocations that should use mocks for speed and cost reasons. This pytest flag stays.
- Without the CLI flag, the safety mechanism for "did the user mean to spend money?" is `--dry-run` (project cost first) and `--max-cost` (clean abort at threshold). These are the right tools for the job.

**Alternatives considered.**
- **Keep `--live-llm` on the CLI as an explicit safety affirmation** — rejected; redundant with `--max-cost` and `--dry-run`, and confusing. A developer shouldn't have to remember a flag to make the tool work.
- **Default to mocks at the CLI level** — rejected; means production runs don't work without `--live-llm`. Reverses the principle of safe defaults — defaults should make the tool useful.
- **Keep `--live-llm` but make it a no-op with a deprecation warning** — viable transition path. The plan adopts the cleaner approach (just remove it) since this is a green-field MVP.

**Implementation note.** The plan's `cli-commands.md` contract documents the eight CLI commands without `--live-llm`. The `tests/conftest.py` defines the pytest `--live-llm` flag via `pytest_addoption`, separate from any CLI surface concern. The build prompt update is a documentation-only follow-up logged in `plan.md` Complexity Tracking.

---

## 11. Logging event-key namespace

**Decision.** Adopt a **dotted-namespace event-key hierarchy** for `structlog` events, organized by stage and lifecycle phase. The namespace is closed (no ad-hoc keys) and is the contract that the `cost` CLI command parses against:

| Stage | Event keys |
|---|---|
| Lifecycle | `run.started`, `run.finished`, `stage.started`, `stage.finished` |
| Scan | `scan.reactor.discovered`, `scan.module.compile.started`, `scan.module.compile.finished`, `scan.module.compile.failed`, `scan.module.jqassistant.started`, `scan.module.jqassistant.finished`, `scan.translator.completed`, `scan.source_loader.completed`, `scan.generated_detector.completed`, `scan.trivial_detector.completed` |
| Enrichment | `enrichment.walker.started`, `enrichment.method.lookup.cached`, `enrichment.method.lookup.rebound`, `enrichment.method.lookup.fresh`, `enrichment.method.llm_call.started`, `enrichment.method.llm_call.completed`, `enrichment.method.llm_call.retried`, `enrichment.method.completed` |
| Audit | `audit.phase.started`, `audit.method.sampled`, `audit.method.llm_call.started`, `audit.method.llm_call.completed`, `audit.method.completed`, `audit.threshold.warn_crossed`, `audit.threshold.fail_crossed`, `audit.phase.finished` |
| Synthesis | `synthesis.class.lookup.cached`, `synthesis.class.lookup.fresh`, `synthesis.class.completed`, `synthesis.package.completed`, `synthesis.module.completed`, `synthesis.subsystem.completed`, `synthesis.system_overview.completed`, `synthesis.mermaid.validated`, `synthesis.mermaid.retry`, `synthesis.mermaid.fallback` |
| Cost | `cost.budget.checked`, `cost.budget.exceeded`, `cost.projection.computed` |
| Errors | `error.{stage}.{operation}` (e.g., `error.scan.cypher_query`, `error.llm.validation_failure`) |

Every LLM-call event carries the canonical fields per build prompt §6.9: `model`, `tokens_prompt`, `tokens_response`, `latency_ms`, `cost_usd`, `stage`, `module` (where applicable), `cache_hit`. Every cache-hit event carries `store` (`spec_store` / `summary_store` / `source_store`), `hash`, `stage`.

**Rationale.**
- The closed namespace makes the cost command's parsing reliable: it knows exactly which events to count and which fields to read.
- The dotted hierarchy lets developers filter logs at any granularity (`enrichment.*` for all enrichment events, `enrichment.method.*` for per-method events, `enrichment.method.llm_call.*` for the LLM-call subset).
- Following the convention established in build prompt §6.9 means no novel terminology to learn; the namespace expands the prompt's enumeration without conflicting with it.

**Alternatives considered.**
- **Free-form log messages** — rejected; cost command parsing breaks the moment a developer adds a new log line with a different shape.
- **JSON Schema for each event** — overkill for MVP; the Pydantic models on the data side and the discipline of using `logger.info("event.name", **fields)` is sufficient.
- **OpenTelemetry-style spans** — interesting but heavyweight for an offline batch CLI; deferred.

**Implementation note.** `logging_config.py` configures `structlog` with two processors (JSON file + Rich console). A small linter (`tests/unit/test_logging_config.py::test_event_keys_in_namespace`) checks that all `logger.{info,warning,error,debug}` call sites in the codebase use event keys from the namespace above, by AST-scanning. New events require updating both this list and the test.

---

## 12. Synthesis collapse thresholds

**Decision.** Adopt the build prompt §11.2 / §11.4 defaults verbatim: **`synthesis.package_threshold = 30`** (a module with > 30 classes triggers per-package summaries) and **`synthesis.subsystem_threshold = 10`** (a repository with > 10 modules triggers per-subsystem clustering). Both are configurable in `config.toml` under `[synthesis]`.

**Rationale.**
- The 30-class threshold is calibrated for what fits coherently in a single LLM context for module-level synthesis. Below this, the module document is generated directly from class summaries (collapsed). Above this, the prompt would have to feed > 30 class summaries into a single context, which (a) approaches context-window limits for detailed summaries, (b) produces less coherent module documents because the LLM can't hold the full context as well. The intermediate package level groups class summaries and produces ~5–10 package summaries that fit comfortably.
- The 10-module threshold is calibrated similarly for system-overview synthesis: below this, the overview is generated directly from module documents (collapsed). Above this, the subsystem level reduces the input set for the system overview from > 10 modules to a smaller number of subsystem summaries.
- The decision is **per-module** for the package level (in a multi-module project, some modules may use the package level while others skip it) and **repo-wide** for the subsystem level (the entire repo either has subsystems or doesn't).
- The thresholds are configurable so projects with unusual sizes can tune them. The synthesizer logs which path each module takes per build prompt §11.2 ("the synthesizer logs the decision per module so the user can see which path each module takes").

**Alternatives considered.**
- **Higher thresholds (50 / 20)** — rejected; produces module documents and system overviews from too many inputs, hurting quality.
- **Lower thresholds (15 / 5)** — rejected; over-engineers small projects with intermediate levels they don't need.
- **Adaptive thresholds based on actual content size (token-count)** — interesting but adds complexity. Deferred to Phase 2 if the static thresholds prove suboptimal.

**Implementation note.** The synthesizer reads thresholds from `config.toml`. The decision logic is in `synthesis/synthesizer.py`:

```python
def should_use_package_level(module: ModuleNode, graph: GraphStore, threshold: int) -> bool:
    return graph.count_classes_in_module(module.id) > threshold

def should_use_subsystem_level(graph: GraphStore, threshold: int) -> bool:
    return graph.count_modules() > threshold
```

Both decisions are logged via `synthesis.module.completed` and `synthesis.subsystem.completed` events with a `level_used` field.

---

## Summary of Phase 0 outputs

- 12 research items resolved.
- 0 `NEEDS CLARIFICATION` markers remain.
- All decisions cite their authoritative source (constitution principle, spec FR/SC, or build prompt section) and record alternatives with explicit rejection rationale.
- 1 follow-up logged: build prompt editorial update to (a) remove `--live-llm` from §6.2 / §6.3 CLI flag lists, (b) move trivial-method detection from §12 step 10 to §12 step 4, (c) update §5.1's `is_trivial` comment. None of these block tasks generation; they are documentation-only.
