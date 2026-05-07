# Contract: Enrichment stage

**Module**: `src/code_analyzer/enrichment/` | **Plan**: [../plan.md](../plan.md)
**FRs**: FR-007 (MethodSpec with confidence), FR-008 (Grounding), FR-011 (Resume safety), FR-012 (Granular re-enrichment), FR-021 (Progress feedback), FR-024 (Cost projection), FR-025 (Cost guardrail)
**Constitutional Gates**: III (Grounded Specifications), IV (Content Addressing), V (Reproducibility)

## Purpose

The enrichment stage produces a `MethodSpec` for every non-trivial, non-generated method in the graph. It is the most expensive stage (LLM calls per method) and the most safety-critical for cost: idempotency on unchanged inputs and granular re-enrichment on changes are non-negotiable per Hard Gate IV.

The stage is sequential (no concurrency in MVP per build prompt §11.7) and traverses the graph in caller-depth order so that downstream methods are processed before their callers (a method's spec is informed by the specs of the methods it calls).

## Interface

```python
class Enricher:
    def __init__(
        self,
        graph_store: GraphStore,
        source_store: SourceStore,
        spec_store: SpecStore,
        llm_client: LLMClient,
        cost_tracker: CostTracker,
        config: EnrichmentConfig,
    ) -> None: ...

    def enrich(
        self,
        dry_run: bool = False,
        max_cost: float | None = None,
        module_filter: str | None = None,
        force: bool = False,
    ) -> EnrichmentReport:
        """Run enrichment over the graph. Returns the enrichment report."""

    def project_cost(self, module_filter: str | None = None) -> CostProjection:
        """Compute the cost projection for the upcoming run. Used by
        --dry-run."""
```

## Sub-modules

| Module | Responsibility |
|---|---|
| `enrichment/walker.py` | Graph traversal in caller-depth order. Filters out generated and trivial methods. |
| `enrichment/prompt_builder.py` | Builds the enrichment system + user prompts per build prompt §9. Versioned via `prompt_version` constants. |
| `enrichment/enricher.py` | Main loop. Implements cached / rebound / fresh decision logic. Applies cost guardrails. |

## Semantics

### Walker order

`enrichment/walker.py` traverses methods in caller-depth order:

1. Build the call graph (INVOKES edges) from `graph_store`.
2. Compute the strongly-connected-component condensation (Tarjan or NetworkX `strongly_connected_components`).
3. Reverse-topologically sort the DAG of components.
4. Within each component, order methods by FQN for determinism.
5. Skip methods where `is_generated=True` or `is_trivial=True`.
6. Skip methods that belong to modules excluded by `--module` filter.

**Why caller-depth.** A method's spec is more accurate when the methods it calls have already been spec'd; the prompt can include their summaries as grounding evidence. Reverse-topological order ensures a method's callees are spec'd before it.

### Cached / rebound / fresh decision (per build prompt §10 / §12 step 5)

For each method `m`:

1. Compute `current_spec_hash = SHA-256(SourceStore.get_method_source(m.class.source_hash, m.source_start_line, m.source_end_line))`.
2. **If `m.spec_hash == current_spec_hash` and `spec_store.has(current_spec_hash)`:** **CACHED.** Skip. Log `enrichment.method.lookup.cached`. No LLM call.
3. **Else if `spec_store.has(current_spec_hash)`:** **REBOUND.** The spec already exists in the store (possibly from a different method with byte-identical source — data-model.md §3.4 Property B). Update `m.spec_hash` to point at the existing spec. Log `enrichment.method.lookup.rebound`. No LLM call.
4. **Else:** **FRESH.** Build the prompt, call the LLM, validate the response, store the spec, update `m.spec_hash` on the graph node. Log `enrichment.method.lookup.fresh` then `enrichment.method.llm_call.{started,completed}` then `enrichment.method.completed`.

This three-way decision is what makes FR-011 and FR-012 work. A method whose source bytes are unchanged hits CACHED. A method whose source bytes match a sibling method's spec hits REBOUND. Only genuinely-new method source produces a FRESH LLM call.

### Prompt building (per build prompt §9)

`enrichment/prompt_builder.py` produces `(system_prompt, user_prompt)` for each method. The system prompt is constant per `prompt_version` and instructs the model on:
- The required structured output format (`submit_method_spec` tool with `MethodSpec.model_json_schema()` as `tool_input_schema`).
- Grounding discipline: every claim must be supported by source evidence; insufficient evidence → LOW confidence, never fabricated content.
- Confidence rubric: HIGH (clear evidence), MEDIUM (inferable but not direct), LOW (uncertain or insufficient evidence).
- The dual-consumer formatting requirement (FR-017): plain Markdown body in `business_logic_summary`, structured fields elsewhere.

The user prompt is per-method:
- Method FQN, signature, modifiers.
- Method source code (from `SourceStore`).
- Class context: class FQN, stereotype, superclass, implemented interfaces, sibling method names, declared fields.
- Callee context: for each method this method invokes, include its `purpose` (if already spec'd) or its FQN (if not yet spec'd).
- Caller context: list of caller FQNs (for context, not for grounding — the model is told not to assume caller behavior).
- Annotations on this method (especially `@RequestMapping` variants for endpoints).
- Module / package context (one paragraph).

The prompt template is versioned in code (`PROMPT_VERSION_ENRICHMENT_V1 = "enrichment-v1.0"`) so future revisions can be tracked.

### LLM call

Calls `llm_client.complete_with_tool(...)` with:
- `tool_name="submit_method_spec"`.
- `tool_input_schema=MethodSpec.model_json_schema()`.
- `response_model=MethodSpec`.
- `prompt_version="enrichment-v1.0"`.

The call is forced to use the tool via `tool_choice={"type": "tool", "name": "submit_method_spec"}`. The retry-on-validation-failure behavior is in `LLMClient` (per `contracts/llm-client.md`).

### Cost guardrail (`--max-cost`)

Before each LLM call, the enricher checks `cost_tracker.total_usd() + estimated_call_cost > max_cost`. If so:
- Log `cost.budget.exceeded` with running total and remaining method count.
- Commit any pending graph writes (so partial work is persisted).
- Raise `BudgetExceededError` carrying the partial-work-preserved state.
- The CLI catches the error and prints a clean abort message with the remaining count and how to resume.

This satisfies FR-025 / SC-011: clean abort, partial work preserved, no in-flight LLM calls truncated.

### Dry-run (`--dry-run`)

When `dry_run=True`:
- Walker runs as normal, classifying each method as CACHED / REBOUND / FRESH.
- For FRESH methods, no LLM call. The cost projection accumulates per `cost_tracker.project_enrichment_cost(...)` per research.md §9.
- Returns a `CostProjection` (no specs written).

### Module filter (`--module`)

When `module_filter` is non-None:
- Walker only emits methods belonging to modules whose `id` matches the filter (substring or coordinate match).
- The filter applies to enrichment-target selection; cross-module callees that aren't in the filtered set are still referenced in the prompt as callee context (with whatever spec they already have, or just their FQN).

### Force (`--force`)

When `force=True`:
- All non-trivial, non-generated methods become FRESH (cache and rebind ignored).
- Used to regenerate specs when the prompt template version changes.
- Logged as `enrichment.force_regenerate` at run start.

### Progress feedback (FR-021)

Rich progress bar shows:
- Current method index / total.
- Counters for CACHED / REBOUND / FRESH (FRESH = LLM calls, CACHED+REBOUND = cache hits).
- Running cost (USD, tokens) and ETA.

Updates every 100ms or every 10 methods, whichever is sooner.

## Error contract

| Condition | Behavior |
|---|---|
| `LLMSchemaValidationError` from client | Logged; method's `spec_hash` left as None (failure flagged on the node); enrichment continues with subsequent methods. Failure listed in enrichment report. |
| `LLMRateLimitError` | Sleep for the suggested duration, retry once. Second failure logged and method skipped (recorded in report). |
| `LLMConnectionError` (transient network) | Retry with exponential backoff up to 3 times. Persistent failure raises and aborts the run (Constitution Principle X — surface persistent failure). |
| `LLMAuthError` | Abort run immediately with clear message — config / env-var fix needed. |
| `BudgetExceededError` | Clean abort with partial work preserved (FR-025). |
| Method's `class_node` has no `source_hash` (scan failure earlier) | Method skipped; logged as `error.enrichment.missing_source`; included in report. |
| `SourceStore.get_method_source` raises `ValueError` (line range out of bounds, e.g., source mutated mid-run) | Logged; method skipped; included in report. |

## Test obligations

**Unit tests**:
- `tests/unit/test_walker.py` — given a fake graph with INVOKES edges, assert traversal order is reverse-topological with deterministic FQN tie-break.
- `tests/unit/test_prompt_builder.py` — given a method node and its context, assert the produced prompt contains the expected sections, the right method source, the right callee summaries.

**Integration tests** (in `tests/integration/test_multimodule_fixture.py`, using `mocked_llm_enrichment` fixture):
- `test_enrich_multimodule_fixture` per build prompt §7.3:
  - All non-generated, non-trivial methods get a `spec_hash`.
  - Generated methods (Greeting's Lombok-generated getters/setters/equals/hashCode/toString) get no `spec_hash`.
  - Trivial methods get no `spec_hash`.
  - Each `MethodSpec` is retrievable from `SpecStore` and its `confidence` populated on every `GradedField`.
  - Counters: CACHED=0, REBOUND=0, FRESH=<expected count> on first run.
- `test_idempotent_rerun` (Hard Gate IV verification): see `contracts/content-stores.md` for full description.
- `test_incremental_rerun` (FR-012 verification): see `contracts/content-stores.md`.
- `test_cost_guardrail`: with `--max-cost` set just below the projected cost, assert clean abort with partial work preserved (some methods enriched, some not, all FRESH ones below the budget).
- `test_dry_run`: assert `--dry-run` makes zero LLM calls and produces a cost projection.
- `test_module_filter`: with `--module domain`, assert only domain-module methods receive specs.
- `test_force`: with cache populated, run again with `--force`, assert all methods became FRESH.

## Enrichment report (build prompt §6.10)

Written to `output/reports/enrichment-<ISO>.md`. Sections:

1. **Summary.** Total methods, FRESH count, REBOUND count, CACHED count, total tokens, total cost USD.
2. **Per-module breakdown.** Method counts and cost per module.
3. **Failures.** Methods that failed enrichment (validation, rate-limit-retry-exhausted, missing source). Each lists FQN and reason.
4. **Confidence distribution.** Histogram of LOW / MEDIUM / HIGH counts across all `GradedField`s in the run's specs.
5. **Cost vs. projection.** Difference between actual cost and `--dry-run` projection (validates the cost-projection methodology over time).
