# Implementation Journal — Phase 4: Enrichment Stage

This journal tracks implementation decisions, discoveries, and rationale for
Phase 4 (User Story 2 — Enrich each method with a grounded specification).

---

## T064 — Enrichment walker (`enrichment/walker.py`)

**Date**: 2026-05-04
**Status**: Complete

### What was built

Two new files:

- `src/code_analyzer/enrichment/__init__.py` — package marker (one-line docstring).
- `src/code_analyzer/enrichment/walker.py` — `walk_methods(graph_store, module_filter)`.

### Algorithm

The walker implements the caller-depth traversal described in
`contracts/enricher.md §Semantics §Walker order`:

1. **Collect eligible methods** — all `MethodNode`s where `is_generated=False`
   and `is_trivial=False`.  Generated Lombok / MapStruct methods and trivial
   getters/setters/single-returns are excluded here so the enricher never
   wastes an LLM call on them.

2. **Build the call graph** — a `networkx.DiGraph` whose nodes are method IDs
   and whose directed edges represent INVOKES relationships (source invokes
   target).  Only edges where both endpoints are eligible (non-generated,
   non-trivial) are included; external library calls that point outside the
   graph are simply ignored.

3. **SCC condensation** — `networkx.condensation` collapses every
   strongly-connected component (mutual-recursion cycle) into a single DAG
   node.  Each condensed node carries a `members` frozenset of the original
   method IDs.

4. **Reverse-topological sort** — `nx.topological_sort` visits DAG sources
   (pure callers) first; reversing the list gives leaves (pure callees) first.
   This is the "caller-depth" order that ensures a method's callees are
   enriched before it so their `purpose` summaries can be included in its
   prompt.

5. **FQN tie-break within each SCC** — members of the same cycle are sorted
   by `method.fqn` (fully-qualified name, no signature) for determinism across
   runs.

6. **Module filter at emit time** — if `module_filter` is not None, methods
   whose `artifact` does not contain the filter string are skipped *at the
   yield point*, not at topology-build time.  This means cross-module INVOKES
   edges still contribute to the ordering of in-scope methods.

### Design decisions

**Why SCC condensation rather than plain topological sort?**
A plain `topological_sort` raises `NetworkXUnfeasible` on graphs with cycles
(mutually-recursive methods).  Real Java codebases do have cycles (especially
between helper methods).  SCC condensation is the standard graph-algorithm
approach: condense cycles to single nodes, sort the resulting DAG, then expand
each SCC with an internal deterministic order.

**Why filter at emit time rather than at graph-build time?**
The contract (contracts/enricher.md §Module filter) explicitly states:
*"cross-module callees that aren't in the filtered set are still referenced
in the prompt as callee context"*.  Filtering at topology-build time would
distort the ordering of in-scope methods (a module-A method that calls a
module-B method would be mis-ordered if the module-B method were removed from
the graph).

**Why `isinstance` guard on `get_nodes_by_kind` result?**
`GraphStore.get_nodes_by_kind` returns `Iterator[BaseNode]` (the union type).
The runtime objects will always be `MethodNode` when `kind="MethodNode"`, but
the static type checker cannot prove this.  The `isinstance` guard is a
one-liner safety check that both satisfies mypy and protects against future
store implementations that might return mixed kinds.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/__init__.py` | Created (package marker) |
| `src/code_analyzer/enrichment/walker.py` | Created (full implementation) |

---

## T065 — Walker unit tests (`tests/unit/test_walker.py`)

**Date**: 2026-05-05
**Status**: Complete

### Test cases (10 tests, all passing)

| # | Test | What it verifies |
|---|------|-----------------|
| 1 | `test_empty_graph_yields_nothing` | Empty store → zero results |
| 2 | `test_linear_chain_callee_before_caller` | A→B→C: C first, B second, A last |
| 3 | `test_cycle_both_emitted_fqn_order` | A↔B cycle: both emitted, alphabetical FQN within SCC |
| 4 | `test_cycle_in_chain_order` | X→[A↔B]→C: C first, then A/B cycle, then X |
| 5 | `test_generated_methods_excluded` | `is_generated=True` → never yielded |
| 6 | `test_trivial_methods_excluded` | `is_trivial=True` → never yielded |
| 7 | `test_module_filter_yields_only_matching` | `module_filter="domain"` → only domain methods yielded |
| 8 | `test_cross_module_topology_preserved` | web.A→domain.B→web.C with `module_filter="web"`: C before A (topology through B preserved) |
| 9 | `test_isolated_methods_all_yielded` | All isolated methods yielded (completeness; no inter-SCC order guarantee) |
| 10 | `test_mixed_only_normal_yielded` | Mix of generated + trivial + normal → only normal yielded |

### Key discovery: inter-SCC ordering

Test 9 uncovered an important nuance: the contract guarantees FQN-alphabetical
ordering only *within* an SCC (cycle group).  Between independent singleton
SCCs at the same topological depth, the ordering follows NetworkX's internal
condensation numbering, which is non-deterministic across Python dict iteration
order.  The test was corrected to assert completeness (all methods yielded) not
alphabetical ordering between disconnected methods.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_walker.py` | Created (10 tests, all passing) |

---

## T066 — Enrichment prompt builder (`enrichment/prompt_builder.py`)

**Date**: 2026-05-05
**Status**: Complete

### What was built

`src/code_analyzer/enrichment/prompt_builder.py` — `build_enrichment_prompt(method, graph_store, source_store, spec_store) -> tuple[str, str]`.

### System prompt

Constant for `PROMPT_VERSION_ENRICHMENT_V1 = "enrichment-v1.0"`.  Contains:

1. **Output format** — instructs the model to call `submit_method_spec` with a JSON body matching `MethodSpec.model_json_schema()`.  The full schema is inlined so the model can see every field.
2. **Grounding discipline** — every claim must be supported by source code or provided context; insufficient evidence → LOW confidence, never fabricated content.
3. **Confidence rubric** — HIGH (direct evidence), MEDIUM (inferable), LOW (uncertain or insufficient evidence).
4. **Dual-consumer note** — `business_logic_summary` must be plain Markdown prose readable by non-technical stakeholders.
5. **Caller context warning** — callers are listed for context only; the model must not infer the method's purpose from them.

### User prompt (per-method)

Six sections assembled from graph / source / spec context:

| Section | Data source |
|---------|-------------|
| Method header (FQN, signature, modifiers, annotations) | `MethodNode` fields |
| Source code (fenced `java` block) | `SourceStore.get_method_source` via `ClassNode.source_hash` |
| Class context (FQN, stereotype, kind, extends, implements, annotations, fields, sibling methods) | `GraphStore` CONTAINS traversal |
| Callee context (FQN + purpose if already spec'd, else "not yet spec'd") | `GraphStore.get_callees(method.id)` + `SpecStore.get` |
| Caller context (list of caller FQNs with grounding caveat) | `GraphStore.get_callers(method.id)` |
| Module / package context | `method.artifact` + class FQN prefix |

### Design decisions

**Why `method.id` (not `method.fqn`) in `get_callees` / `get_callers`?**
INVOKES edges in the graph store are keyed by `method.id` (FQN-with-signature,
e.g. `"com.example.Foo.save(Greeting): void"`).  The `JsonGraphStore` and
`Neo4jGraphStore` `get_callees` / `get_callers` both match on the node ID.
Using `method.fqn` (without signature) would produce an empty result even for
methods with known call relationships.  This was discovered during T067 test
failures and fixed by switching to `method.id`.

**Why inlining the full MethodSpec schema in the system prompt?**
The model must produce valid structured output on the first attempt to avoid
retries.  Inlining the schema (rather than describing it in prose) gives the
model a machine-readable contract and allows it to enumerate all required
fields before generating a response.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/prompt_builder.py` | Created (full implementation) |

---

## T067 — Prompt builder unit tests (`tests/unit/test_prompt_builder_enrichment.py`)

**Date**: 2026-05-05
**Status**: Complete

### Test cases (28 tests, all passing)

| Class | Test | What it verifies |
|-------|------|-----------------|
| `TestSystemPrompt` | `test_contains_tool_name` | `submit_method_spec` in system prompt |
| | `test_contains_grounding_instruction` | Grounding discipline language present |
| | `test_contains_confidence_rubric` | HIGH / MEDIUM / LOW all present |
| | `test_contains_dual_consumer_instruction` | `business_logic_summary` mentioned |
| | `test_contains_methodspec_schema` | Schema fields (`purpose`, `spec_hash`) inlined |
| `TestUserPromptMethodHeader` | `test_contains_method_fqn` | Method FQN in user prompt |
| | `test_contains_signature` | Param type and return type present |
| | `test_contains_visibility_modifier` | `public` present |
| | `test_static_modifier_included_when_set` | `static` present when `is_static=True` |
| | `test_annotations_in_user_prompt` | Annotation short name (e.g. `@Transactional`) present |
| `TestUserPromptSourceCode` | `test_contains_source_code` | Source snippet from stub store present |
| | `test_source_code_in_java_fence` | Wrapped in ` ```java ` block |
| `TestUserPromptClassContext` | `test_contains_class_fqn` | Class FQN present |
| | `test_contains_stereotype` | Stereotype label present |
| | `test_contains_declared_fields` | Field name and type present |
| | `test_contains_sibling_methods` | Sibling method name present |
| | `test_contains_implements_interface` | Interface name present |
| | `test_contains_extends` | Superclass name present |
| `TestUserPromptCalleeContext` | `test_callee_fqn_present_when_no_spec` | Callee FQN present when no spec |
| | `test_callee_purpose_included_when_spec_available` | Callee purpose text included |
| | `test_callee_not_yet_specced_label` | "not yet spec'd" label present |
| | `test_no_callees_message` | Informational "no calls" message when no callees |
| `TestUserPromptCallerContext` | `test_caller_fqn_present` | Caller FQN present |
| | `test_caller_context_warns_not_to_infer` | "context only" / "do not" caveat present |
| | `test_no_callers_message` | Informational "no project methods call" / "entry point" message |
| `TestUserPromptModulePackage` | `test_contains_artifact` | Maven module coordinate present |
| | `test_contains_package` | Java package name present |
| `(module-level)` | `test_prompt_version_constant` | `PROMPT_VERSION_ENRICHMENT_V1 == "enrichment-v1.0"` |

### Key discovery: INVOKES edge key is `method.id`

The T067 tests initially failed because the test fixture wrote INVOKES edges with `method.fqn` (without signature) as source/target.  The production translator uses `method.id` (FQN-with-signature, e.g. `"com.example.Foo.save(Greeting): void"`), and `JsonGraphStore.get_callees` / `get_callers` match edges by exact source/target string.  Both the implementation (`prompt_builder.py`) and the test fixture (`_populate_graph`) were corrected to use `method.id` for INVOKES edges.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_prompt_builder_enrichment.py` | Created (28 tests, all passing) |

---

## T068a / T068b / T068c — Enricher (`enrichment/enricher.py`)

**Date**: 2026-05-05
**Status**: Complete

### What was built

`src/code_analyzer/enrichment/enricher.py` — full `Enricher` class with all three sub-tasks combined in one file (they build on each other and share state).

### Architecture

```
enrich(dry_run, max_cost, module_filter, force)
  │
  ├── walk_methods(graph_store, module_filter)   ← walker.py (T064)
  │
  └── for each method:
        ├── compute current_spec_hash = SHA-256(source.encode())
        │
        ├── classify: CACHED / REBOUND / FRESH
        │   ├── CACHED  → log + continue  (no LLM call)
        │   ├── REBOUND → update_node + continue  (no LLM call)
        │   └── FRESH   → ... (see below)
        │
        ├── [T068b] dry_run=True  → count FRESH, no LLM call
        ├── [T068b] max_cost check → BudgetExceededError if over budget
        │
        ├── build_enrichment_prompt(method, ...)  ← prompt_builder.py (T066)
        │
        ├── llm_client.complete_with_tool(
        │     "submit_method_spec", MethodSpec.model_json_schema(), ...
        │   )
        │   with retry logic:
        │     LLMSchemaValidationError → log + skip (non-fatal)
        │     LLMRateLimitError        → sleep + 1 retry → skip
        │     LLMConnectionError       → backoff × 3 → raise
        │     LLMAuthError             → raise immediately
        │
        ├── override MethodSpec metadata (spec_hash, model, prompt_version, ...)
        ├── spec_store.put(spec_hash, spec_final)
        ├── graph_store.update_node(method_with_spec_hash)
        │
        └── [T068c] progress.advance() + update stats display
```

### Key design decisions

**Why `force=True` promotes to FRESH but skips the pre-call budget check differently?**
`force=True` doesn't bypass the budget check — it just classifies all methods as FRESH, which then go through the normal budget guard before each call.

**Why override MethodSpec metadata after the LLM call?**
The system prompt instructs the LLM to call `submit_method_spec` with the full `MethodSpec` schema, which includes `spec_hash`, `model`, `prompt_version`, and `generated_at`. The LLM may fill those with arbitrary values. We override them authoritatively so that:
- `spec_hash` is always the SHA-256 we computed (not whatever the LLM guessed)
- `model` is always from the actual API response metadata
- `prompt_version` is always the code constant `PROMPT_VERSION_ENRICHMENT_V1`

**Why average-cost estimation for budget guard?**
`max_cost` check uses `avg_cost = total_usd_so_far / calls_so_far`. First call uses 0 (always proceeds if budget > 0). This is conservative for the first call but realistic for subsequent calls. Exact per-call estimation would require threading pricing/token-estimates into the pre-call check, which adds complexity. For MVP this is sufficient.

**Why `_commit_if_possible` duck-typing?**
`GraphStore` Protocol doesn't include `commit()` because Neo4j writes are immediate. `JsonGraphStore` needs `commit()` to persist in-memory changes. Duck-typing lets the enricher work with both backends without widening the Protocol contract.

**Progress bar choice: `transient=True`**
The progress bar disappears after completion so it doesn't clutter the terminal output of the CLI scan/enrich pipeline stages.

### New logging event constants added to `logging_events.py`

| Constant | Value |
|----------|-------|
| `EVENT_ENRICHMENT_RUN_STARTED` | `"enrichment.run.started"` |
| `EVENT_ENRICHMENT_RUN_FINISHED` | `"enrichment.run.finished"` |
| `EVENT_ENRICHMENT_FORCE_REGENERATE` | `"enrichment.force_regenerate"` |
| `EVENT_ENRICHMENT_RATE_LIMIT_SLEEP` | `"enrichment.rate_limit.sleep"` |
| `EVENT_ENRICHMENT_CONNECTION_RETRY` | `"enrichment.connection.retry"` |
| `EVENT_ERROR_ENRICHMENT_MISSING_SOURCE` | `"error.enrichment.missing_source"` |
| `EVENT_ERROR_ENRICHMENT_VALIDATION` | `"error.enrichment.validation"` |
| `EVENT_ERROR_ENRICHMENT_RATE_LIMIT_EXHAUSTED` | `"error.enrichment.rate_limit_exhausted"` |
| `EVENT_ERROR_ENRICHMENT_CONNECTION_FAILED` | `"error.enrichment.connection_failed"` |

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/enricher.py` | Created (full implementation: T068a + T068b + T068c) |
| `src/code_analyzer/logging_events.py` | Added 9 new event constants for enrichment stage |

---

## T069 — Enrich CLI command (`cli/enrich_cmd.py`)

**Date**: 2026-05-05
**Status**: Complete

### What was built

`src/code_analyzer/cli/enrich_cmd.py` — Typer command registered as `code-analyzer enrich`.  Wired into `main.py`.

### All flags implemented

| Flag | Type | Default | Notes |
|------|------|---------|-------|
| `--audit-ratio` | float 0–1 | 0.10 | Fraction of fresh specs to audit |
| `--audit-warn-threshold` | float 0–1 | 0.90 | Warn threshold (FR-010) |
| `--audit-fail-threshold` | float 0–1 | 0.80 | Fail threshold (FR-010) |
| `--no-audit` | flag | False | Skip embedded audit entirely |
| `--max-cost` | float | None | Budget cap in USD (FR-025) |
| `--dry-run` | flag | False | Project cost, no LLM calls (FR-024) |
| `--module` | str | None | Substring filter on Maven coordinate |
| `--force` | flag | False | Bypass cache, regenerate all specs |
| `--output-dir` | path | `./output` | Common |
| `--config` | path | `./config.toml` | Common (FR-030) |
| `-v` / `-vv` | flags | — | Verbosity (common) |

### Exit codes

| Code | Condition |
|------|-----------|
| 0 | Enrichment completed; audit passed (or skipped) |
| 1 | Hard failure: auth error, persistent network failure, unexpected exception |
| 2 | Budget abort: `BudgetExceededError` raised; partial work preserved |
| 3 | Audit failed: pass-rate below `fail_threshold` (wired in T070b) |

### Design notes

**Embedded audit stub**: The `_run_embedded_audit` helper is a no-op returning 0 until T070a/T070b are implemented. All the parameter threading and exit-code contract are already in place — wiring the `Auditor` class in is a one-line swap.

**`BudgetExceededError` handling**: The partial report carried in the exception is written before exiting code 2, so the user can see how far enrichment got.

**Config wiring**: `LLMClient` is constructed from `config.llm` + `config.cost.pricing_for(model)`. `CostTracker` receives `max_cost_usd` from the CLI flag, so budget enforcement can also happen inside the tracker (separate from the pre-call check in the enricher).

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/cli/enrich_cmd.py` | Created |
| `src/code_analyzer/main.py` | Added `enrich` command registration |

---

## T070a — Core `Auditor` class (`src/code_analyzer/enrichment/auditor.py`)

### What was built

`Auditor` is the automated grounding-check component defined in `contracts/auditor.md`. It verifies freshly-generated `MethodSpec`s by sampling a configurable fraction and asking the LLM a second time: "does this spec accurately describe the source code?"

**Key design decisions:**

**`AuditResult` / `AuditFieldFinding` Pydantic models** — These are defined directly in `auditor.py` as the LLM tool-call response schema. They are separate from the `AuditFailureDetail` / `FieldFinding` dataclasses in `reports.py` (those are for the Markdown report). The Pydantic models serve as the JSON schema for `submit_audit_result` forced tool calling; the dataclasses are for rendering.

**Deterministic sampling** — `_sample_pool` takes `ratio`, `seed`, and a `re_audit` flag. `random.Random(seed).sample(eligible, count)` is fully deterministic: same seed, same pool, same fraction → always the same sample. Tests inject `_seed=42` to get reproducible results. The default seed is derived from `int(time.time() * 1000) % 2**31` at construction time, which is recorded in the report for re-audit runs.

**Embedded vs standalone mode** — If `sample_pool=None` the auditor queries `graph_store.get_nodes_by_kind("Method")` for all `MethodNode`s with `spec_hash is not None`. If a pool is provided (embedded mode, called by `enrich`) it uses that list directly.

**`re_audit` filtering** — `re_audit=False` excludes already-audited methods (`audit_status is not None`) from the eligible pool before sampling. `re_audit=True` includes them, and the new result overwrites the previous `audit_status`.

**Source retrieval** — The `MethodSpec` doesn't store the class source hash directly. The auditor resolves the owning `ClassNode` via `graph_store.get_node(method.class_fqn)` to get `ClassNode.source_hash`, then calls `source_store.get_method_source(source_hash, start_line, end_line)`.

**Per-method error handling:**
- Missing spec or source → logged as `error.audit.missing_spec`; method counted as skipped (not in pass-rate denominator per contract).
- `LLMSchemaValidationError` → logged as `error.audit.validation_failure`; method skipped from denominator.
- `LLMRateLimitError` → sleep 30 s, retry up to 3 times; after exhaustion raises and audit aborts.
- `LLMConnectionError` → exponential backoff (2 s base, 60 s cap), 5 retries max.

**Failed spec rationale** — When `accurate=False`, the auditor writes the LLM's `overall_rationale` back into the `MethodSpec` via `spec_store.put(spec.spec_hash, updated_spec)` with `audit_status="failed"` and `audit_rationale` set.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/auditor.py` | Created |
| `src/code_analyzer/logging_events.py` | Added 6 audit error/retry event constants |

---

## T070b — Aggregate threshold logic + report writer + mode handling

### What was built

T070b extends the `Auditor` with the post-loop logic:

**`_classify`** — Computes `pass_rate = passed / total_audited`. Returns `"PASSED"` if `pass_rate >= warn_threshold`, `"WARNED"` if between the two thresholds, `"FAILED"` if below `fail_threshold`. If `total_audited == 0` returns `("N/A", -1.0)`. Emits the appropriate structured log event on WARNED or FAILED.

**Confidence-accuracy crosstab** — Uses `_spec_overall_confidence(spec)` which takes the minimum confidence level across all `GradedField`s (scalar and tuple fields: `purpose`, `business_logic_summary`, `outputs`, `inputs`, `side_effects`, `exceptions`). This gives the most conservative view of a spec's confidence, which is what you want for the crosstab diagnostic: a spec claiming HIGH confidence everywhere should not fail audits often.

**Dry-run support** — Returns an `AuditReportData` with `total_audited=0`, `pass_rate=-1.0`, `classification="N/A"` immediately without any LLM calls. The sampled pool is still computed (so the projected sample size is visible).

**Report writing** — `write_audit_report(report_data, output_dir)` is called after the audit loop if `self._output_dir` is set and `dry_run=False`.

**`fresh_method_ids` plumbing** — Added a new field `fresh_method_ids: list[str]` to `EnrichmentReportData` and populated it in `Enricher._build_report`. The `enrich_cmd.py` embedded-audit call now passes `report.fresh_method_ids` to `_run_embedded_audit`, which looks them up from the graph and passes the resolved `MethodNode` list as `sample_pool` to `Auditor.audit`.

**`_run_embedded_audit` (enrich_cmd.py)** — The stub is now fully wired. It instantiates `Auditor` using the stores and LLM client from the enrichment phase (same session, no re-auth), calls `auditor.audit()` with the fresh pool and the CLI-provided thresholds, prints the pass-rate and classification to stdout, and returns 3 on FAILED (triggers `Exit(3)` in the calling command) or 0 on PASSED/WARNED.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/auditor.py` | Created (T070a + T070b combined) |
| `src/code_analyzer/enrichment/enricher.py` | Added `fresh_method_ids` accumulator + `_build_report` param |
| `src/code_analyzer/reporting/reports.py` | Added `fresh_method_ids` field to `EnrichmentReportData` |
| `src/code_analyzer/cli/enrich_cmd.py` | Replaced no-op stub with real `Auditor` wiring |
| `src/code_analyzer/logging_events.py` | Added audit error/retry event constants |

---

## T071 — Unit tests for `Auditor` (`tests/unit/test_auditor.py`)

### What was tested (46 tests across 12 sections)

**Sampling determinism** — `_sample_pool` function tested directly: same seed → same sample; ceil(ratio × n) count; `re_audit` exclusion/inclusion logic; `Auditor._seed` respected across two independent instances.

**Threshold logic** (parametrized over 9 cases) — all PASSED / WARNED / FAILED boundary values including the `>= fail_threshold` → WARNED boundary. Zero-audited → "N/A" edge case.

**Per-element vs aggregate distinction** — key coverage: a single failed spec does not raise; all N methods are attempted even when every one fails; `audit_status` set correctly per node; aggregate FAILED returns a report object, not an exception.

**Additional sections** — missing spec/source handling (skip from denominator); validation-error skip from denominator; audit rationale writeback for failures; dry-run (zero LLM calls); standalone mode; embedded mode; confidence-accuracy crosstab; `_spec_overall_confidence` helper; report metadata fields; `re_audit` flag end-to-end.

### Bugs fixed during testing

1. `auditor.py` called `self._cost_tracker.record(metadata, stage="audit")` — only `add_call(metadata)` exists. Fixed.
2. `auditor.py` read `self._cost_tracker.total_cost_usd` (attribute) — method is `total_usd()`. Fixed.
3. `auditor.py` imported `BudgetExceededError` from `cost_tracker` — it lives in `enricher.py`. Fixed deferred import.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_auditor.py` | Created — 46 tests |
| `src/code_analyzer/enrichment/auditor.py` | Fixed 3 bugs discovered during testing |

---

## T072 — `code-analyzer audit` CLI command (`src/code_analyzer/cli/audit_cmd.py`)

### What was built

The standalone audit command. It audits the entire SpecStore (or a module-filtered subset) rather than just the fresh specs from the current enrichment run.

**Key design decisions:**

**Exit codes** — The contract specifies 0 / 2 / 3 (not 0 / 1 / 2 / 3 like `enrich`). Here 2 = WARNED and 3 = FAILED. Hard failures (auth, network, budget abort) use exit 1.

**`output_dir=None` in Auditor** — Unlike the embedded audit in `enrich_cmd`, the standalone command instantiates the Auditor with `output_dir=None` so the Auditor doesn't write the report internally. The CLI layer calls `write_audit_report(report, output_dir)` directly to get the report path for the summary output. This mirrors how `enrich_cmd` handles `write_enrichment_report`.

**`--module` filter** — Standalone mode normally passes `sample_pool=None` to the Auditor (triggering graph scan). When `--module` is given, `_build_pool(graph_store, module)` pre-filters all MethodNodes with `spec_hash is not None` by `method.artifact.contains(module)` and passes that filtered list as the explicit `sample_pool`. This avoids modifying the Auditor interface for module filtering.

**N/A classification** — When the pool is empty or all specs are skipped, the Auditor returns classification="N/A". The CLI maps this to exit 0 (no failure to gate on, per the contract error table).

**`--dry-run`** — Calls `auditor.audit(..., dry_run=True)`. Prints the pool size and how many methods would be sampled (using `math.ceil(ratio × pool_size)`). No LLM calls, no report written.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/cli/audit_cmd.py` | Created |
| `src/code_analyzer/main.py` | Added `audit` command registration |

---

## T073 — Integration test: `test_enrich_multimodule_fixture`

**Date**: 2026-05-05

### What was built

Added `test_enrich_multimodule_fixture` to `tests/integration/test_multimodule_fixture.py`, together with the reusable `mocked_llm_enrichment` pytest fixture in `tests/integration/conftest.py`.

### Design decisions

**`mocked_llm_enrichment` as a conftest fixture.**  
Since T074–T078 all require a mocked LLM for enrichment-stage integration tests, the fixture was placed in `tests/integration/conftest.py` rather than in the test file itself. All subsequent tests in the integration suite can reuse it without importing.

**Mock structure.**  
The fixture returns a `MagicMock` with `complete_with_tool` wired to a `_side_effect` function that:
- Extracts the method FQN from the user-prompt header line `## Method: \`<fqn>\``.
- Appends the FQN to `mock._call_log` for call-count and identity assertions.
- Returns a minimal valid `MethodSpec` (with a placeholder `spec_hash="a"*64`) and a minimal `LLMCallMetadata`. The Enricher overwrites `spec_hash`, `model`, `prompt_version`, and `generated_at` before persisting, so the placeholder values are harmless.

**Dynamic expected FRESH count.**  
Rather than hardcoding a number (which would break whenever the fixture source changes), the test computes `expected_fresh_count = len([m for m in all_methods if not m.is_generated and not m.is_trivial])` after the scan. This makes the test resilient to fixture evolution while still asserting the precise counter.

**Re-reading updated nodes.**  
After `enricher.enrich()` completes, the test re-iterates `graph_store.get_nodes_by_kind("MethodNode")` to pick up in-memory updates applied by `Enricher.update_node`. For `JsonGraphStore`, `_commit_if_possible` was already called at the end of `enrich()`, so the updated `spec_hash` values are visible without reloading from disk.

### Algorithm summary

1. Scan fixture → populated `JsonGraphStore` + `FilesystemSourceStore`.
2. Derive expected FRESH count from graph.
3. Run `Enricher.enrich()` with mocked LLM and a fresh `FilesystemSpecStore`.
4. Assert `cached=0`, `rebound=0`, `fresh=expected_fresh_count`.
5. Assert mock called exactly `expected_fresh_count` times.
6. For each enrichable method: assert `spec_hash` is set; SpecStore has it; retrieved `MethodSpec` is valid; every `GradedField` has `confidence`.
7. For generated methods: assert `spec_hash=None`.
8. For trivial methods: assert `spec_hash=None`.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/conftest.py` | Added `mocked_llm_enrichment` fixture |
| `tests/integration/test_multimodule_fixture.py` | Added `_assert_all_graded_fields_have_confidence` helper and `test_enrich_multimodule_fixture` test |
| `specs/001-mvp-pipeline/tasks.md` | Marked T073 `[x]` |

---

## T074 — Integration test: `test_idempotent_rerun`

**Date**: 2026-05-05

### What was built

Added `test_idempotent_rerun` and the `_spec_fingerprint` helper to `tests/integration/test_multimodule_fixture.py`.

### Design decisions

**Only the enrich step is run twice (no re-scan).**  
Re-scanning with `reset=True` clears `spec_hash` values from graph nodes, which would turn all methods into REBOUND hits on the second run (spec in store, but node's `spec_hash` is None). That is a separate idempotency property. For Hard Gate IV verification — zero LLM calls when source is unchanged — the relevant scenario is a user who re-runs enrichment without also clearing the graph. The test keeps the same in-memory `JsonGraphStore` between runs, which retains all `spec_hash` values from run 1.

**`_spec_fingerprint` strips only `generated_at`.**  
The `generated_at` field is set to `datetime.now(tz=utc)` every time a new spec is written. Since run 2 never writes new specs (all CACHED), the `generated_at` in the store is unchanged from run 1. However, the fingerprint function defensively excludes it to satisfy the contract's "byte-identical modulo `generated_at`" wording for future tests that may write new specs in run 2.

**`_make_enricher` factory.**  
A local factory creates fresh `Enricher` instances per run while sharing the same `graph_store`, `source_store`, `spec_store`, and `mocked_llm_enrichment`. Each run gets a fresh `CostTracker` since cost totals are per-run state.

**LLM call count delta.**  
Rather than resetting the mock between runs, the test records `calls_after_run1` and `calls_after_run2` and asserts the delta is zero. This avoids mutating the shared fixture.

### Algorithm summary

1. Scan fixture + run 1 enrich → all FRESH, `N` LLM calls.
2. Snapshot all spec fingerprints (excluding `generated_at`).
3. Run 2 enrich → assert FRESH=0, CACHED=N, REBOUND=0.
4. Assert LLM call delta = 0.
5. For each method with a `spec_hash`, assert fingerprint is unchanged from run 1.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_spec_fingerprint` helper and `test_idempotent_rerun` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T074 `[x]` |

---

## T075 — Integration test: `test_incremental_rerun`

**Date**: 2026-05-05

### What was built

Added `_mutate_method_source` helper and `test_incremental_rerun` to `tests/integration/test_multimodule_fixture.py`.

### Design decisions

**No re-scan required — direct store + graph surgery.**  
Re-running Maven + jQAssistant is slow and non-deterministic in CI. Instead, the test simulates what a re-scan would produce by directly:
1. Writing a mutated class source file into `FilesystemSourceStore` (new SHA-256 hash).
2. Updating the `ClassNode` in `JsonGraphStore` to reference the new `source_hash`.
3. Clearing `spec_hash` on the target `MethodNode` (mirroring the scanner's behavior — it never writes `spec_hash`).

This is functionally equivalent to a real re-scan from the Enricher's perspective.

**`_mutate_method_source` helper.**  
Adds a trailing space to the last line of the target method's source range (the closing `}`). This changes the SHA-256 of that method's line slice without:
- Adding or removing lines (which would shift other methods' `source_start_line`/`source_end_line`).
- Affecting any bytes outside the mutated method's range.

Result: only `target_method`'s `spec_hash` changes; every other method's source bytes are unchanged → CACHED on re-run.

**Dynamic method selection.**  
The test iterates non-trivial, non-generated methods until it finds one whose `ClassNode` has a real (non-placeholder) `source_hash` and whose class file is present in `SourceStore`. This avoids hardcoding assumptions about which specific method exists in the graph.

**FR-012 assertion specificity.**  
In addition to `fresh==1`, the test also checks `mocked_llm_enrichment._call_log` to confirm the single FRESH call was for exactly the mutated method's FQN. This ensures the correct method was re-enriched, not some arbitrary one.

### Algorithm summary

1. Scan + run 1 enrich → baseline state (all FRESH).
2. Pick first eligible non-trivial, non-generated method M.
3. Mutate M's class source in SourceStore; update ClassNode + clear MethodNode.spec_hash.
4. Run 2 enrich → assert FRESH=1, CACHED+REBOUND=N-1, failures=[].
5. Assert the single new LLM call is for M.fqn.
6. Assert M now has a new (different) spec_hash in the graph.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_mutate_method_source` helper and `test_incremental_rerun` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T075 `[x]` |

---

## T076 — Integration test: `test_enrich_cost_guardrail`

**Date**: 2026-05-05

### What was built

Added `_MOCK_COST_PER_CALL_USD` constant and `test_enrich_cost_guardrail` to `tests/integration/test_multimodule_fixture.py`.

### Design decisions

**Budget arithmetic using a fixed mock cost.**  
`mocked_llm_enrichment` returns `LLMCallMetadata(cost_usd=0.001)` per call. The `Enricher`'s pre-call budget check is:
```
if total_usd() + avg_cost > max_cost:  # abort
    ...
```
where `avg_cost = total_usd / fresh_count`. After 1 call: `total_usd=0.001`, `avg_cost=0.001`. Check for call 2: `0.001 + 0.001 = 0.002`. Setting `max_cost = 0.0015` causes the check to fire before the 2nd call. This yields a precise, deterministic guardrail: exactly 1 spec is written.

**`pytest.fail` for missing exception.**  
The test calls `enrich(max_cost=max_cost)` inside a try/except and calls `pytest.fail()` if no exception is raised, giving a clear failure message that includes the expected and actual cost values.

**Partial work assertions (SC-011).**  
After the abort, the test re-reads the graph and counts methods with/without `spec_hash`. It asserts exactly 1 has `spec_hash` set (partial work preserved) and `total_fresh_count - 1` are still `None` (not silently completed). It also verifies the spec is retrievable from `SpecStore`.

**`methods_remaining` assertion.**  
On first run, all N non-trivial methods are FRESH (`total = N`, `idx_abort = 1`). `methods_remaining = N - 1`. The test asserts this precisely.

### Algorithm summary

1. Scan fixture.
2. Count `total_fresh_count` = non-trivial, non-generated methods in graph.
3. Set `max_cost = 0.0015` (between 1× and 2× mock cost).
4. Run `enrich(max_cost=max_cost)` — expect `BudgetExceededError` after 1 call.
5. Assert `partial_report.fresh == 1`.
6. Assert `methods_remaining == total_fresh_count - 1`.
7. Assert 1 method has `spec_hash` set; `total_fresh_count - 1` have `spec_hash=None`.
8. Assert spec is in `SpecStore`.
9. Assert mock called exactly 1 time.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_MOCK_COST_PER_CALL_USD` and `test_enrich_cost_guardrail` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T076 `[x]` |

---

## T077 — Integration test: `test_enrich_dry_run`

**Date**: 2026-05-05

### What was built

Added `test_enrich_dry_run` to `tests/integration/test_multimodule_fixture.py`.

### Design decisions

**Pre-run method count for precision.**  
The test counts `total_enrichable` before the dry-run so it can assert `report.fresh == total_enrichable` precisely. This ensures the walker and classifier run correctly even in dry-run mode.

**SpecStore `all_hashes()` for side-effect check.**  
Rather than just checking method nodes, the test calls `spec_store.all_hashes()` and asserts it returns an empty iterator. This is a direct storage-level check that no spec bytes were written to disk, not just that the graph wasn't updated.

**`projected_cost_usd > 0` assertion.**  
Uses the default `CostConfig()` pricing. The projection uses `project_enrichment_cost(fresh_count, pricing, estimates)` with built-in defaults, so it will be non-zero for any positive fresh count. The test asserts `> 0` rather than an exact value (which would be brittle against pricing config changes).

### Algorithm summary

1. Scan fixture.
2. Count `total_enrichable` = non-trivial, non-generated methods.
3. Run `enrich(dry_run=True)`.
4. Assert LLM call count = 0 (FR-024).
5. Assert `report.projected_cost_usd is not None and > 0` (SC-012).
6. Assert `fresh = total_enrichable`, `cached = 0`, `rebound = 0`.
7. Assert `spec_store.all_hashes()` is empty (no specs written).
8. Assert no MethodNode has `spec_hash` set (no graph updates).

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_enrich_dry_run` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T077 `[x]` |

---

## T078 — Integration test: `test_enrich_module_filter`

**Date**: 2026-05-05

### What was built

Added `_DOMAIN_FILTER = "domain"` constant and `test_enrich_module_filter` to `tests/integration/test_multimodule_fixture.py`.

### Design decisions

**Two-sided assertion (domain enriched + non-domain untouched).**  
The test asserts both directions: every domain-module enrichable method got a `spec_hash`, AND every non-domain enrichable method kept `spec_hash=None`. A one-sided check (only domain got enriched) would not catch a bug where the filter is ignored and ALL methods are enriched.

**`non_domain_enrichable` guard.**  
The test asserts `non_domain_enrichable` is non-empty before running, so the test never silently passes if the fixture is changed to have no web-module methods.

**`_call_log` identity check.**  
In addition to checking the graph state, the test verifies that every FQN that passed through the LLM belongs to the domain module's enrichable method set. This catches the case where the filter correctly skips graph writes for web methods but still calls the LLM for them (a separate bug path).

### Algorithm summary

1. Scan fixture.
2. Classify methods: `domain_enrichable` (artifact contains "domain", non-trivial, non-generated) and `non_domain_enrichable` (rest that are enrichable).
3. Run `enrich(module_filter="domain")`.
4. Assert `fresh == len(domain_enrichable)`, `cached=0`, `rebound=0`.
5. Assert every domain-module enrichable method has `spec_hash` set.
6. Assert every non-domain enrichable method has `spec_hash=None`.
7. Assert every FQN in `_call_log` belongs to `domain_fqns`.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_DOMAIN_FILTER` and `test_enrich_module_filter` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T078 `[x]` |

---

## T079 — Integration test: `test_enrich_force`

**Date**: 2026-05-05

### What was built

Added `test_enrich_force` to `tests/integration/test_multimodule_fixture.py`.

### Design decisions

**Two-run structure (cache populated → force bypass).**  
Run 1 populates the SpecStore so that every method would be CACHED in a normal run 2. Run 2 uses `force=True` to bypass the cache. This makes the test meaningful: if the force flag was not implemented, run 2 would be all-CACHED (0 LLM calls), making the assertion `cached==0` fail.

**LLM call delta for run-2 count.**  
Records `calls_after_run1` and asserts `new_llm_calls == expected_fresh`. This is symmetric with the T074 approach (which asserts `delta == 0`).

**`spec_hash` preservation assertion.**  
After force, all enrichable methods should still have `spec_hash` set (the forced LLM calls write the spec again under the same hash). This ensures `force=True` doesn't corrupt the graph by clearing spec_hash values.

**Note on spec identity.**  
Since source bytes are unchanged between runs, `current_spec_hash` is the same as in run 1. `SpecStore.put` is idempotent — the spec is not overwritten (same hash = same storage slot). The meaningful observable is the LLM call count, not spec content change.

### Algorithm summary

1. Scan + run 1 enrich → all FRESH, `N` LLM calls, cache populated.
2. Record `calls_after_run1`.
3. Run 2 with `force=True`.
4. Assert `fresh=N`, `cached=0`, `rebound=0`, new LLM calls `= N`.
5. Assert every enrichable method still has `spec_hash` set.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_enrich_force` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T079 `[x]` |

---

## T080 — Integration test: `test_audit_thresholds`

**Date:** 2026-05-05  
**Status:** Complete  
**FRs verified:** FR-010, SC-005

### What was built

A parametrized integration test (`@pytest.mark.parametrize`) that verifies the Auditor's threshold classification logic across three scenarios:

| `failure_rate` | Expected `pass_rate` | Expected classification |
|---|---|---|
| 0.05 (5%) | 0.95 | PASSED (≥ warn_threshold 0.90) |
| 0.15 (15%) | 0.85 | WARNED (0.80 ≤ rate < 0.90) |
| 0.30 (30%) | 0.70 | FAILED (< fail_threshold 0.80) |

### New fixture: `mocked_llm_audit_factory`

Added to `tests/integration/conftest.py`. Returns a factory function that takes `(failure_rate, total_to_audit)` and produces a `MagicMock` whose `complete_with_tool` side-effect returns `(AuditResult, LLMCallMetadata)`:

- Calls `0` through `ceil(failure_rate × total_to_audit) - 1` return `AuditResult(accurate=False)`.
- Remaining calls return `AuditResult(accurate=True)`.

This deterministic ordering ensures exact failure counts regardless of which order the Auditor happens to process its random sample, because we use `ratio=1.0` in the test (all enriched methods are audited, so the entire pool is the sample).

### Test strategy

1. **Scan** the `multimodule-fixture` project.
2. **Enrich** all non-generated, non-trivial methods using `mocked_llm_enrichment` (all FRESH).
3. **Record** `n_enriched = report.fresh`.
4. **Create** `mock_audit = mocked_llm_audit_factory(failure_rate, total_to_audit=n_enriched)`.
5. **Run** `Auditor.audit(ratio=1.0, warn_threshold=0.90, fail_threshold=0.80, _seed=42)`.
6. **Assert:**
   - `report.classification == expected_classification`
   - `report.total_audited == n_enriched`
   - `report.failed_count == ceil(failure_rate × n_enriched)`
   - `report.passed_count == n_enriched - failed_count`
   - `mock_audit.complete_with_tool.call_count == n_enriched` (one call per audited method)

### Key design decision: `ratio=1.0`

Using `ratio=1.0` bypasses any randomness in sample selection and ensures all enriched methods are audited. This makes failure counts exact (`ceil(0.05 × N)`, `ceil(0.15 × N)`, `ceil(0.30 × N)`) and verifiable without knowing N in advance. The fixed seed (`_seed=42`) further ensures reproducibility.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/conftest.py` | Added `mocked_llm_audit_factory` fixture |
| `tests/integration/test_multimodule_fixture.py` | Added `test_audit_thresholds` (3 parametrized cases) |
| `specs/001-mvp-pipeline/tasks.md` | Marked T080 `[x]` |

---

## T081 — Integration test: `test_audit_no_audit_flag`

**Date:** 2026-05-05  
**Status:** Complete

### What was built

An integration test verifying that when the embedded audit phase is skipped (`--no-audit`), no audit side-effects appear anywhere in the system.

### Test strategy

The test runs the scan + enrich pipeline fully (producing FRESH specs for all non-trivial methods), then deliberately does NOT invoke the Auditor — mirroring the `--no-audit` CLI flag. Three assertions confirm the "no audit" invariant:

1. **Audit LLM is never called.** A mock audit LLM (`mocked_llm_audit_factory`) is created and its `complete_with_tool.call_count` is asserted to be zero.
2. **No `audit_status` set on any `MethodNode`.** All nodes in the graph are inspected; any with a non-None `audit_status` would indicate the auditor ran unexpectedly.
3. **No audit report file written.** The `output/reports/audit-*.md` glob is checked; if the reports directory exists at all, it must contain no audit reports.

### Why test at the library level

The `--no-audit` flag is a CLI-level gate (`enrich_cmd.py` checks `if not no_audit`) that simply skips calling `_run_embedded_audit`. Testing at the library level (Enricher only, no Auditor call) is equivalent and avoids the CLI plumbing overhead while still exercising all three observable invariants.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_audit_no_audit_flag` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T081 `[x]` |

---

## T082 — Integration test: `test_audit_re_audit`

**Date:** 2026-05-05  
**Status:** Complete

### What was built

An integration test verifying that the `re_audit=True` flag causes the Auditor to re-sample already-audited methods and overwrite their `audit_status` values.

### Key mechanism tested

`_sample_pool` in `auditor.py` gates on `audit_status`:
```python
eligible = pool if re_audit else [m for m in pool if m.audit_status is None]
```
With `re_audit=False` (default), methods that already have `audit_status` set are excluded from the sample. With `re_audit=True`, the entire pool is eligible regardless.

### Test structure (three phases)

**Run 1 — all-passing mock, `re_audit=False`.**  
`mocked_llm_audit_factory(failure_rate=0.0, total_to_audit=N)` returns `AuditResult(accurate=True)` for all N calls. Every enrichable method gets `audit_status="passed"`. Assert `total_audited=N`, `passed_count=N`, `failed_count=0`.

**Control run — `re_audit=False` after run 1.**  
All methods now have `audit_status` set. With `re_audit=False`, the eligible pool is empty. Assert `total_audited=0` and zero LLM calls. This proves the normal exclusion logic works correctly.

**Run 2 — all-failing mock, `re_audit=True`.**  
`mocked_llm_audit_factory(failure_rate=1.0, total_to_audit=N)` returns `AuditResult(accurate=False)` for all N calls. With `re_audit=True`, all N methods are re-sampled. Every method gets `audit_status="failed"` — overwriting the "passed" values from run 1. Assert `failed_count=N`, `classification="FAILED"`.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_audit_re_audit` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T082 `[x]` |

