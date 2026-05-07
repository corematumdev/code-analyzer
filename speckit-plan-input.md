# `/speckit.plan` prompt — code-analyzer MVP

> Paste everything below the divider as the message body of `/speckit.plan`.
> The planner reads the text below, plus `specs/001-mvp-pipeline/spec.md`
> and `.specify/memory/constitution.md`, and produces `plan.md`,
> `research.md`, `data-model.md`, `contracts/`, and `quickstart.md` under
> `specs/001-mvp-pipeline/`. The implementation reference document is
> `code-analyzer-build-prompt.md` at the repository root — the planner
> reads this for tech-stack and structural details that aren't in the
> spec or constitution.

---

Build the `code-analyzer` MVP described in `specs/001-mvp-pipeline/spec.md`.
The implementation reference is `code-analyzer-build-prompt.md` at the
repository root; treat it as authoritative for tech stack (§3), project
structure (§4), data model (§5), CLI surface (§6), test fixtures (§7),
jQAssistant integration (§8), prompts (§9–§11), and build order (§12),
**except where it conflicts with `spec.md` or `constitution.md` — in
which case the spec and constitution win, and the discrepancy MUST be
recorded in the Complexity Tracking section of `plan.md` so the build
prompt can be reconciled before tasks are generated.** Read all three
documents before drafting `plan.md`. Architectural deviation from any of
them requires a Complexity Tracking entry with justification; a
deviation without one is a defect in the plan.

**Active reconciliation pass (mandatory first step).** Before drafting
`plan.md`, perform a systematic conflict-detection pass across the three
authoritative documents. For each functional requirement (`FR-001`
through `FR-036`) and each success criterion (`SC-001` through `SC-016`)
in `spec.md`, locate the corresponding section in
`code-analyzer-build-prompt.md` and confirm it is supported. Flag any
silent gaps (a spec requirement with no corresponding build-prompt
guidance) and any silent conflicts (a spec requirement that the build
prompt's design contradicts) in the Complexity Tracking section. The
trivial-detection conflict surfaced below is one such case discovered
during this prompt's drafting — there may be others. Do not pick a
source as authoritative without recording the choice.

## Authoritative scope reconciliation

There is one known conflict between `spec.md` and the build prompt that
must be resolved in the plan, in favor of the spec:

**Trivial-method classification (FR-036) is an MVP requirement, not Pass 2.**
The spec's `FR-036` makes trivial-method classification — the five
structural shapes (empty body, single-statement field accessor,
single-statement delegate, single-statement return-of-constant, simple
field-assigning constructor) — a `MUST` for the MVP. The build prompt's
§12 Pass 2 step 10 currently bundles trivial detection with
generated-detection hardening; the plan MUST move trivial detection
into Pass 1 alongside generated-method detection (build prompt §12
step 4). Pass 2 step 10 is reduced to *hardening* both detectors for
edge cases discovered during Pass 1 operation. Record this in
Complexity Tracking with a note that the build prompt needs a
follow-up edit.

The plan should treat the spec's `Out of Scope (MVP)` list as binding
and ensure no plan content silently re-introduces deferred capabilities.

## Tech stack (decisions, not options)

Python 3.11+ with type hints throughout. `uv` for package management.
Single `pyproject.toml`. `src/`-layout. CLI built with `typer` + `rich`.
Logging via `structlog` with two output processors — JSON to
`output/logs/run-<ISO>.log.jsonl` and Rich rendering to console.
Configuration via TOML + Pydantic `BaseSettings` with environment-variable
overrides for sensitive values (per `FR-030`). LLM via the Anthropic
SDK (`claude-sonnet-4-5`, `temperature=0`), accessed only through
`src/code_analyzer/llm/client.py`, using the tool-use mechanism for
structured output. Testing with `pytest` + `respx` (HTTP-layer mocking
of the Anthropic SDK; build prompt §7.4). The `claude-sonnet-4-5`
identifier is the recommended starting point; the build prompt §6.8
notes Anthropic's deprecation lifecycle and the discipline of not
silently changing models.

## Storage architecture (Constitution Hard Gate I)

Two graph backends, both first-class, both implemented from build prompt
§12 step 3 of Pass 1:

- **`Neo4jGraphStore`** (default, per spec `FR-004`) via the `neo4j`
  Python driver. Recommended for production-scale codebases.
- **`JsonGraphStore`** (opt-in via `--backend jgf`) via `networkx` plus
  custom JGF serialization. Used for development against the synthetic
  fixture and as a portable artifact format.

Three filesystem-backed content-addressed stores under `output/`:

- **`SourceStore`** keyed by SHA-256 of file content (build prompt §5.5).
- **`SpecStore`** keyed by SHA-256 of method source-text bytes — *not*
  the file hash and *not* a derived combination of file-hash and
  line-range (build prompt §5.6 has the precise definition and rationale).
- **`SummaryStore`** keyed recursively: class summaries by hash of
  constituent spec hashes plus class structural fingerprint; package
  summaries by hash of constituent class summaries plus package FQN;
  subsystem summaries by hash of constituent module fingerprints plus
  subsystem identifier (build prompt §5.7).

Markdown documents write to `output/docs/` and are not stored in any of
the above (build prompt §5.8). Graph nodes carry only structural fields
plus reference hashes — never source text, never spec content, never
summary content, never Markdown. The Markdown output directory layout
is specified in build prompt §5.8 (`output/docs/system-overview.md`,
`output/docs/modules/<safe-coordinate>/architecture.md`,
`output/docs/subsystems/<id>.md` when subsystem level is active).

**Two non-obvious properties of `spec_hash` that the design depends on
(both from build prompt §5.6).** First, **method line ranges are not
cached across scans** — the scanner re-extracts each method's
`source_start_line` and `source_end_line` from the current source file
on every `scan` run. This is essential to the rebound-hash property:
when a file is edited above an unchanged method, the method's line
range shifts but its source bytes are unchanged, so its `spec_hash` is
unchanged and the SpecStore lookup hits without an LLM call. Second,
**two methods with byte-identical source share a single MethodSpec**
(rare but real for boilerplate that escapes the trivial detector or
identical CRUD methods across modules); the shared spec's `method_fqn`
field records the FQN of one such method, and consumers recover the
full FQN from the graph node, not from the spec.

## Architectural invariants — the four Hard Gates

The plan's Constitution Check section MUST enumerate all four Hard Gates
(I, II, III, IV) and explain how the design conforms. The Strong
Principles (V through X) MUST also be addressed, though without
mandatory verification tests. Specifically:

- **I — Layered Storage with Referential Graph.** A
  `test_graph_no_content_embedded` integration test inspects both
  backends and asserts no source/spec/summary/Markdown content appears
  in graph storage. Distinctive method-body fragments, distinctive
  spec text, distinctive summary text, and distinctive Markdown
  headings MUST all be absent from graph storage.

- **II — Backend Abstraction Discipline.** All graph access goes through
  the `GraphStore` Protocol in `graph/store.py`. Both backends are
  implemented from Pass 1 step 3 and pass identical Protocol-conformance
  unit tests plus a `test_backend_parity` integration test (node counts,
  edge counts by kind, stereotype distribution, structural-field
  equivalence). No `isinstance(GraphStore...)` checks anywhere outside
  `graph/`.

- **III — Grounded Specifications with Confidence.** Enrichment produces
  `MethodSpec` with per-field graded confidence (`HIGH` / `MEDIUM` /
  `LOW`) per `FR-007`. After bulk enrichment, an audit phase samples
  specs (default `--audit-ratio 0.10`, per `FR-009`) and verifies each
  via a second LLM call. Audit pass-rate is checked against
  `--audit-warn-threshold` (default `0.90`) and
  `--audit-fail-threshold` (default `0.80`); below the fail threshold,
  synthesis refuses to run without `--force` (per `FR-010`,
  Constitution Principle X). The behavior on per-element audit failure
  vs. aggregate audit failure differs (per Constitution Principle X
  text); per-element failures flag `audit_status = "failed"` on the
  method node; aggregate failures mark the run audit-failed and gate
  synthesis.

- **IV — Content Addressing for Cost Recovery.** Re-runs on unchanged
  source make zero LLM calls (`test_idempotent_rerun`, mapping to
  `SC-004`). A single method-source change invalidates only that
  method's spec, its class summary, and the chain of higher-level
  summaries that depend on it (`FR-012`, `FR-020`,
  `test_incremental_rerun`).

Strong principles to address explicitly in the Constitution Check:

- **V — Reproducibility.** A `test_reproducibility` test runs enrichment
  twice on the same input and asserts the resulting `MethodSpec`s are
  byte-identical (modulo metadata fields like `generated_at` and run
  IDs).
- **VI — Observability.** Every LLM call logs structured metadata
  (model, prompt-token count, response-token count, latency, status,
  estimated cost). Every cache hit in `SpecStore` and `SummaryStore`
  logs. Cost reports per stage are produced (`FR-023`). `--max-cost`
  and `--dry-run` per `FR-024`, `FR-025`.
- **VII — Static Analysis Boundary.** No code execution, no runtime
  trace capture; consistent with the spec's Out of Scope list.
- **VIII — Single Integration Points.** External integrations live in
  exactly one module each: `scanner/jqassistant.py` (jQAssistant
  subprocess + Cypher queries), `scanner/maven.py` and
  `scanner/compile.py` (Maven reactor and `mvn compile`), `llm/client.py`
  (Anthropic SDK), `graph/neo4j_store.py` (Neo4j driver). Pipeline code
  reaches these only through their public APIs.
- **IX — Incremental Verifiable Progress.** Downstream `/speckit.tasks`
  decomposes each build-order step into 30–90-minute sub-tasks, each
  with explicit verification.
- **X — Error Transparency.** All `try/except` blocks either re-raise,
  log-and-flag, or carry an explicit comment justifying silent
  recovery. `bare except: pass` is forbidden.

## CLI surface

Typer commands per build prompt §6 and spec `FR-034a`: `scan`, `enrich`,
`synthesize`, `audit`, `run-all`, `export-graph`, `import-graph`, `cost`.

Stages are independently re-runnable (`FR-034a`). The "current backend"
marker at `output/.backend` records the backend chosen at scan time so
later stages stay consistent. The plan's `cli-commands.md` contract
MUST specify:
- The marker file format (backend identifier plus connection metadata).
- Behavior when the user passes `--backend` on a stage other than
  `scan` and the backend differs from the marker (clear error pointing
  at re-scan or `export-graph`/`import-graph`).
- Behavior when the marker is missing (clear error pointing at running
  `scan` first).

Every command that makes LLM calls supports `--dry-run` (cost projection
without API calls, per `FR-024`) and `--max-cost <dollars>` (clean abort
at threshold; partial work preserved, per `FR-025`). Verbosity flags
`-v` / `-vv` are global. The `--audit-warn-threshold` and
`--audit-fail-threshold` flags on `enrich` are configurable per `FR-010`.

Other significant flags the contract document MUST cover with full
semantics: `--reset` on `scan` and `import-graph` (clear backend before
operation), `--module <coordinate>` on `enrich` / `synthesize` / `audit`
(restrict to a single Maven module — important for incremental work on
large projects), `--no-audit` on `enrich` (skip the audit phase
entirely), `--re-audit` on the standalone `audit` command (also re-audit
specs whose `audit_status` is already set, instead of the default of
auditing only specs with `audit_status = None`), and `--force` on
`synthesize` (proceed even when the most recent enrichment failed
audit).

## Performance and scale (anchored to spec FRs and SCs)

- Scan ≤ 30 min on hundred-MB structural graphs (`FR-026`, `SC-001`).
- Enrichment ≥ 1,000 methods per hour subject to API rate limits
  (`FR-028`, `SC-002`).
- Synthesis ≤ 30 min on production-scale codebases (`FR-027`, `SC-003`).
- Graph queryable on a developer laptop at any project size when Neo4j
  is the backend (`FR-029`).
- Sequential enrichment in MVP — concurrency is out of scope.

## Test fixtures and gating

Two integration test paths (build prompt §7):

- **Synthetic multi-module fixture** committed at `multimodule-fixture/`
  (build prompt §7.1). Used for precise structural assertions.
- **Developer's external project** gated by `CODE_ANALYZER_TEST_PROJECT`
  env var (build prompt §7.2). Used for property-based assertions.
  Skips cleanly when env var is unset.

LLM mocking strategy per build prompt §7.4: three `respx`-based fixtures
in `tests/conftest.py` — `mocked_llm_enrichment`, `mocked_llm_audit`
(parameterized by failure rate so tests can exercise threshold logic),
and `mocked_llm_synthesis`. All three track request counts so cache-hit
assertions work.

Live-LLM tests gated additionally by `ANTHROPIC_API_KEY` env var and a
`--live-llm` pytest CLI flag.

## Project structure

Single Python CLI project, `src/`-layout, per build prompt §4. Modules:
`cli/`, `graph/`, `scanner/`, `enrichment/`, `synthesis/`, `llm/`,
`reporting/`, plus top-level `main.py`, `logging_config.py`, `config.py`.
Tests under `tests/{unit,integration}/`. Runtime output under `output/`
(gitignored; contains `source/`, `specs/`, `summaries/`, `docs/`,
`reports/`, `logs/`, plus the `.backend` marker). Synthetic fixture at
`multimodule-fixture/`. The plan should select **single project
(Option 1)** in its Project Structure decision.

## Phase 0 research priorities

The build prompt resolves most decisions explicitly; `research.md`
should consolidate the remaining ones as Decision / Rationale /
Alternatives blocks with zero remaining `NEEDS CLARIFICATION` markers.
Consolidate at minimum the following items, validating each against the
locally installed jQAssistant 2.9.1 binary at `~/tools/jqassistant`
where applicable:

1. **jQAssistant 2.9.1 orchestration mode for multi-module scans.**
   Embedded server vs report-plugin output. The decision affects how
   scan iterates over modules and how Cypher queries are run. Document
   the chosen mode and its implications for incremental scans.

2. **Neo4j local-instance strategy.** Neo4j Desktop for development vs
   `testcontainers-python` for CI, with a clean skip when Docker is
   unavailable. The build prompt §12 step 3 lists the README content
   for Neo4j Desktop setup that the chosen strategy must support.

3. **JGF schema choice (v1 vs v2)** and how content-store paths are
   recorded for round-trip through `export-graph` / `import-graph`
   (`FR-005`). The export and import contracts depend on this.

4. **Maven `effective-pom` invocation strategy.** How property
   substitution is resolved for multi-module reactors and how compile
   failures surface in the verification report (`FR-033`, `FR-031`).

5. **Mermaid structural validator scope.** Pure-Python checks for
   diagram-type declaration, balanced brackets/braces, well-formed
   arrows, legal node identifiers — no Node.js subprocess. The
   validator is implemented in `synthesis/mermaid.py` (build prompt
   §11.6). Document the specific check set.

6. **Trivial-method detection algorithm** (per `FR-036`). The detector
   needs to recognize five structural shapes from jQAssistant's
   bytecode-derived output: empty body, single-statement field
   accessor, single-statement delegate, single-statement
   return-of-constant, and field-assigning constructors. Document how
   each shape is detected (Cypher pattern? bytecode inspection?
   line-count heuristic?) and how false positives/negatives are
   minimized. Trivial methods stay in the graph but are excluded from
   enrichment and audit.

7. **Subsystem clustering algorithm** for the cascading synthesis
   level. The build prompt specifies deterministic naming-prefix
   clustering with optional config overrides (`synthesis.subsystem_overrides`).
   Document the algorithm precisely, including how the prefix is
   extracted from artifact IDs, how single-module "subsystems" are
   handled, and how the override config is structured.

8. **Confidence rollup algorithm** at each summary level (modal-with-
   low-floor: > 20% LOW inputs ⇒ LOW summary; otherwise mode of
   inputs; ties between MEDIUM and HIGH break to MEDIUM). Document
   the precise rule with a worked example (build prompt §5.7 has the
   rule; research.md confirms it propagates through synthesis prompts
   correctly per `FR-008`).

9. **Cost projection methodology** for `--dry-run` (`FR-024`). The
   build prompt §6.7 specifies the algorithm: count work units of
   each type, multiply by per-unit token estimates, multiply by
   model pricing. Document the per-unit estimates (2,500/800
   enrichment input/output tokens; 1,500/200 audit; per-level
   synthesis estimates from §6.7), where they live in TOML config
   (`cost.estimates`), and where pricing lives (`cost.pricing`) so
   both can be updated when Anthropic prices change.

10. **`--live-llm` flag semantics.** The build prompt lists
    `--live-llm` as both an `enrich` / `synthesize` CLI flag (§6.2,
    §6.3, with the cryptic comment "use real LLM (off implies
    tests/mocks)") and as a pytest CLI flag for live integration
    tests (§7.4). The CLI flag's actual production semantics are
    ambiguous: is the default to use real LLM (with `--live-llm` a
    no-op safety affirmation), or is the default to use mocks (with
    `--live-llm` opting in to real calls)? Resolve this with the
    user; the planner's recommendation is that **production CLI
    runs default to live LLM** (mocks are a test concern, not a CLI
    concern) and that the `--live-llm` CLI flag be removed in favor
    of clear defaults — but document the chosen resolution in
    `cli-commands.md`. The pytest `--live-llm` flag is distinct and
    stays.

11. **Logging event-key namespace.** The build prompt §6.9 lists
    dotted-namespace event keys for structured logging:
    `enrichment.method.completed`, `audit.method.completed`,
    `synthesis.class.completed`, `cost.budget.exceeded`, etc.
    Document the full namespace hierarchy as part of the
    observability contract (so the cost command in §6.7 can parse
    log files reliably). The cost-tracker module subscribes to
    these events; document the subscription mechanism.

12. **Synthesis collapse thresholds.** The build prompt names the
    defaults (30 classes per module triggers per-package summaries,
    10 modules per repo triggers per-subsystem clustering, both
    overridable in TOML under `synthesis.package_threshold` and
    `synthesis.subsystem_threshold`). Document the rationale (LLM
    context-window calibration; smaller modules don't benefit from
    the extra level) and how the per-module decision (package
    level) interleaves with the repo-wide decision (subsystem
    level).

For all other items, cite the build-prompt section that already
resolves them so traceability is complete.

## Phase 1 design artifacts

`data-model.md` reproduces build prompt §5 in narrative form: graph
nodes (`ModuleNode`, `PackageNode`, `ClassNode`, `MethodNode` with
`is_generated`, `generated_by`, `is_trivial`, `trivial_reason`,
`spec_hash`, `audit_status`; `FieldNode`), edges (`CONTAINS`,
`DEPENDS_ON`, `EXTENDS`, `IMPLEMENTS`, `INVOKES`, `ACCESSES`,
`INJECTS`), `MethodSpec` with graded confidence per field
(`GradedField[T]` with `HIGH`/`MEDIUM`/`LOW` and optional rationale),
the three content-store data shapes (`ClassSummary`, `PackageSummary`,
`SubsystemSummary`), the hashing definitions (especially the precise
definition of `spec_hash` as SHA-256 of method source bytes — *not*
file hash, *not* file-hash + line-range derivation), the modal-with-
low-floor confidence-rollup rule with worked examples, and the
trivial-method classification fields per `FR-036`. Include the two
non-obvious `spec_hash` properties named in the storage architecture
section: line ranges are re-extracted from the current source on every
scan (not cached), and byte-identical method source produces a shared
spec (with `method_fqn` recording one of the methods; consumers
recover the actual FQN from the graph).

`contracts/` exposes one document per integration boundary:

- `graph-store.md` — the `GraphStore` Protocol with both-backend parity
  obligation. Every Protocol method, its semantics, and the parity test
  it must pass.
- `content-stores.md` — `SourceStore`, `SpecStore`, `SummaryStore`
  Protocols with idempotency contracts and content-addressing
  semantics. Includes the precise `spec_hash` definition and the
  hierarchical hashing rules for summaries.
- `llm-client.md` — `LLMClient` interface (`complete_with_tool` and
  `complete_text`) and the `LLMCallMetadata` schema (model, tokens,
  latency, cost). Includes the structured-output convention: tool-use
  with named tools `submit_method_spec` (enrichment) and
  `submit_audit_result` (audit), forced via
  `tool_choice={"type":"tool","name":"<tool>"}` and
  `tool_input_schema = MethodSpec.model_json_schema()`. Includes
  retry-on-validation-failure semantics (one retry with the validation
  error in a follow-up user turn; if still invalid, raise — no silent
  fallback). Includes model-deprecation handling (build prompt §6.8):
  surface deprecation errors clearly rather than silently switching
  models. Includes the `httpx_client` injection point that lets tests
  swap in a `respx`-mocked client.
- `scanner.md` — Maven reactor discovery, compile orchestration,
  jQAssistant invocation contract, the Cypher queries from build
  prompt §8.4, the translator output schema, the verification report
  format produced at end of scan (build prompt §6.10), and the
  generated-method-detector and trivial-method-detector algorithms.
  The generated-method detector applies signals in priority order
  (`@Generated` annotation > Lombok class-level annotations + method
  patterns > JPA static metamodel > `synthetic` flag fallback) and
  biases toward "user-written when uncertain" — misclassifying
  generated as user-written is a small annoyance (a useless spec for
  a getter); misclassifying user-written as generated is a real bug
  (real business logic silently skipped). See build prompt appendix
  for the full cascade.
- `enricher.md` — the per-method enrichment workflow (cached / rebound
  / fresh logic from build prompt §5.6), the prompt-builder context
  assembly (callers, callees, cross-module annotation), confidence
  scoring per field, integration with the cost tracker, and the
  cost-report format produced at end of enrichment (build prompt
  §6.10: total LLM calls, cached lookups by store, tokens consumed,
  estimated dollar cost, per-module breakdown, cache hit rate,
  projected cost for next run).
- `auditor.md` — the audit phase contract: sampling strategy
  (newly-generated specs by default; the standalone `audit` command's
  `--re-audit` flag re-audits prior-audited specs), threshold logic
  (warn / fail), the audit prompt structure, the `--no-audit` flag's
  effect on the enrichment workflow, and the audit-report format
  (build prompt §6.10) — when the fail threshold is crossed the
  report's first line states this prominently per `FR-010` and
  Constitution Principle X.
- `synthesizer.md` — the cascading synthesis orchestration: per-class →
  per-package (when threshold met) → per-module → per-subsystem
  (when threshold met) → system overview. The level-skip decision
  logic (per-module for package level, repo-wide for subsystem level).
  The subsystem clustering algorithm. The confidence-aware prompt
  patterns (HIGH stated as fact, MEDIUM hedged, LOW omitted or noted).
- `mermaid-validator.md` — the structural-validation contract: input
  is a Mermaid block string; output is a valid/invalid result with
  structured error info. Validation rules: diagram-type declaration,
  balanced brackets, well-formed arrows, legal identifiers. Retry-
  and-fallback flow per build prompt §11.6.
- `cli-commands.md` — Typer signatures for all eight commands, the
  `output/.backend` marker convention with conflict-detection
  behavior, the `--dry-run` and `--max-cost` semantics on every
  LLM-using command, the verbosity flags.
- `jqassistant.md` — subprocess invocation contract, the Cypher
  queries, and the multi-module orchestration strategy.

`quickstart.md` is operational. It walks a developer through:
- `uv sync`
- jQAssistant 2.9.1 setup verification (binary at `~/tools/jqassistant`,
  `mvn` on path)
- Neo4j Desktop setup and the `NEO4J_PASSWORD` env var
- `ANTHROPIC_API_KEY` env var (optional for scan, required from
  `enrich` onward)
- compiling the multi-module fixture (`mvn compile` at fixture root)
- running `scan` against both backends
- mocked-LLM `enrich`, `synthesize` (via the test suite's `--live-llm
  off` mode)
- live-LLM `enrich`, `synthesize` against the fixture
- end-to-end `run-all`
- pointing the test suite at `CODE_ANALYZER_TEST_PROJECT`
- inspecting cost reports and the verification report

## Scope discipline

The MVP is the build prompt's Pass 1 (steps 1–9 of §12) **with trivial
detection moved into Pass 1 step 4** (per the Authoritative Scope
Reconciliation section above). Pass 2 hardening (steps 10–12, reduced
to: detector hardening for harder cases, explicit checkpointing /
`--resume`, and the parity verification report) is deferred and the
plan should mark it deferred.

The spec's `Out of Scope (MVP)` list is binding: capability
identification, cross-artifact federation, MyBatis XML, JSP/Thymeleaf,
properties/YAML analysis, stored procedures, brownfield governance,
human review workflow, vector-embedding retrieval, real-time IDE
integration, web UI, plugin architecture, custom user-provided prompts,
parallel enrichment, scan/enrichment/synthesis of test code under
`src/test/java`, target projects on Java 8/11 or Spring Boot 1.x are
all excluded.

## Working agreement (Strong Principle IX)

The plan should record that downstream `/speckit.tasks` MUST decompose
each step in the build order into 30–90-minute sub-tasks, each with
explicit verification (passing test, working command, concrete
artifact). The user reviews each step's sub-task decomposition before
any code is written for that step. Commits happen at sub-task
granularity and at step granularity. Real LLM is used from step 5
onward — there are no placeholder specs in Pass 1.

## Output requirements

Produce:

- **`plan.md`** with Technical Context, Constitution Check (all four
  Hard Gates and the six Strong Principles enumerated and addressed,
  with verification mechanisms named), Project Structure (single
  project, `src/`-layout), and Complexity Tracking. The Complexity
  Tracking MUST include the trivial-detection scope reconciliation
  (Pass 2 → Pass 1 move) and any other discrepancies between
  `spec.md` and `code-analyzer-build-prompt.md` discovered during
  planning.

- **`research.md`** with the twelve Phase 0 items above resolved as
  Decision / Rationale / Alternatives blocks and zero remaining
  `NEEDS CLARIFICATION` markers.

- **`data-model.md`** per the Phase 1 description above.

- **Ten `contracts/*.md` files** per the Phase 1 list above.

- **`quickstart.md`** per the Phase 1 description above.

Update `.cursor/rules/specify-rules.mdc` between the SPECKIT START/END
markers to point at the new plan. Re-evaluate the Constitution Check
after Phase 1 and confirm it still passes — particularly that no
contract or research item silently re-introduces deferred capabilities
or violates a Hard Gate.

If during planning you discover further conflicts between `spec.md`,
`constitution.md`, and `code-analyzer-build-prompt.md`, surface each
explicitly in Complexity Tracking with the specific section references
and a recommended resolution. Do not silently pick one source as
authoritative; the user needs to know what conflicts exist so the
documents can be reconciled before tasks generation.

**Plan-completeness self-check (mandatory before reporting completion).**
After Phase 1 finishes, perform a coverage check: for each of the 37
functional requirements (`FR-001` through `FR-036`, including `FR-034a`)
and each of the 16 success criteria (`SC-001` through `SC-016`) in
`spec.md`, identify which plan / research / contract artifact addresses
it. Any FR or SC that maps to no artifact is a coverage gap; record it
in `plan.md` under a "Coverage Gaps" subsection of Complexity Tracking
(or, if there are none, state that explicitly). Likewise, for each of
the 10 constitutional principles, identify the artifact(s) that
demonstrate conformance. The final Constitution Check must reference
these artifacts by name, not just by principle number.

**Completion report.** When reporting completion to the user, include:
the path to `plan.md`; the count and paths of files produced under
`specs/001-mvp-pipeline/contracts/`; whether the Constitution Check
passed both pre-Phase-0 and post-Phase-1; the count of Phase 0 research
items resolved; the count of Coverage Gaps recorded (zero is the goal);
and the count of Complexity Tracking entries recorded. The user should
be able to tell from the report alone whether the plan is ready for
`/speckit.tasks` or whether it needs revision.
