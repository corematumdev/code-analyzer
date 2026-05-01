# Contract: Synthesis stage

**Module**: `src/code_analyzer/synthesis/` | **Plan**: [../plan.md](../plan.md)
**FRs**: FR-013 (Hierarchical synthesis), FR-014 (Adaptive hierarchy), FR-016 (No hallucinated references), FR-017 (Dual-consumer formatting), FR-018 (Aggregator passthrough), FR-019 (Synthesis idempotence), FR-020 (Synthesis incrementality), FR-027 (Performance)
**Constitutional Gates**: I, IV; Strong Principles V, VI, X

## Purpose

The synthesis stage produces hierarchical Markdown documentation by cascading LLM-generated summaries: per-class, optionally per-package (when a module exceeds 30 classes), per-module (one document per non-aggregator module), optionally per-subsystem (when the project exceeds 10 modules), and a single system overview at the top. Each level is content-addressed in `SummaryStore` so that re-runs make zero LLM calls on unchanged inputs and granular incrementality regenerates only the dependency chain affected by a change.

## Interface

```python
class Synthesizer:
    def __init__(
        self,
        graph_store: GraphStore,
        spec_store: SpecStore,
        summary_store: SummaryStore,
        llm_client: LLMClient,
        cost_tracker: CostTracker,
        config: SynthesisConfig,
    ) -> None: ...

    def synthesize(
        self,
        dry_run: bool = False,
        max_cost: float | None = None,
        module_filter: str | None = None,
        force: bool = False,
        ignore_audit_failure: bool = False,  # corresponds to --force when audit failed
    ) -> SynthesisReport: ...
```

## Sub-modules

| Module | Responsibility |
|---|---|
| `synthesis/synthesizer.py` | Top-level orchestration. Decides which levels to use (collapse-threshold logic). Drives the cascade. |
| `synthesis/class_summary.py` | Class summary generation (LLM call per non-skipped class). |
| `synthesis/package_summary.py` | Package summary generation (LLM call per package above threshold). |
| `synthesis/module_doc.py` | Module document generation (LLM call per non-aggregator module). |
| `synthesis/subsystem_summary.py` | Subsystem summary generation (LLM call per subsystem when active). |
| `synthesis/system_overview.py` | System overview generation (one LLM call per run). |
| `synthesis/prompt_builder.py` | Versioned prompt templates per build prompt §11.1–§11.5. |
| `synthesis/mermaid.py` | Mermaid diagram helpers + structural validator (see `contracts/mermaid-validator.md`). |
| `synthesis/writer.py` | Filesystem output: writes Markdown to `output/docs/...`. |

## Semantics

### Audit-failure gate (FR-010 / SC-013)

Before any synthesis work:
- Read the latest audit report. If `classification == FAILED` and `ignore_audit_failure=False`, raise `AuditFailureBlocksSynthesisError` with a clear message pointing to the audit report.
- The error includes the path to the audit report and notes that `--force` overrides.

### Adaptive hierarchy decision (FR-014)

Per research.md §12 (collapse thresholds):

```python
package_threshold = config.synthesis.package_threshold      # default 30
subsystem_threshold = config.synthesis.subsystem_threshold  # default 10

# Per-module decision:
for module in graph_store.get_modules():
    if module.packaging == "pom":
        skip(module)  # FR-018 aggregator passthrough
    elif graph_store.count_classes_in_module(module.id) > package_threshold:
        synthesize_with_package_level(module)
    else:
        synthesize_collapsed(module)  # class summaries directly into module doc

# Repo-wide decision:
if graph_store.count_modules() > subsystem_threshold:
    synthesize_with_subsystem_level()
else:
    synthesize_system_overview_from_modules()
```

Each decision is logged via `synthesis.module.completed` and `synthesis.subsystem.completed` events with a `level_used` field per build prompt §11.2 ("the synthesizer logs the decision per module so the user can see which path each module takes").

### Cascade order

1. **Class summaries** (synthesizer iterates classes in the graph). For each non-skipped class:
   - Compute `inputs_hash` per data-model.md §6.3.
   - If `summary_store.has_class(inputs_hash)`: cache hit. Skip LLM call. Log `synthesis.class.lookup.cached`.
   - Else: build prompt (member method specs as input grounding), call LLM, validate Mermaid blocks, store summary. Log `synthesis.class.completed` with `tokens` and `cost_usd`.
2. **Package summaries** (only for modules above threshold). For each package in such a module:
   - Compute `inputs_hash`. Cache check. LLM call if needed.
   - Log `synthesis.package.completed`.
3. **Module documents.** For each non-aggregator module:
   - Inputs are class summaries (collapsed mode) or package summaries (package-level mode).
   - Compute `inputs_hash`. Cache check. LLM call if needed.
   - The module document is written to `output/docs/modules/<safe-encoded-coordinate>/architecture.md` (the safe encoding replaces `:` with `--` so the path is filesystem-safe).
   - Log `synthesis.module.completed` with `level_used`.
4. **Subsystem summaries** (only when subsystem level is active). For each subsystem produced by the naming-prefix heuristic (research.md §7):
   - Inputs are module documents in the subsystem.
   - Compute `inputs_hash`. Cache check. LLM call if needed.
   - Written to `output/docs/subsystems/<subsystem-id>.md`.
   - Log `synthesis.subsystem.completed`.
5. **System overview.** Single LLM call.
   - Inputs: subsystem summaries (when subsystem level active) or module documents (otherwise).
   - Written to `output/docs/system-overview.md`.

### Mermaid validation (FR-015 / SC-008)

Each LLM call that produces Mermaid blocks runs the structural validator (`contracts/mermaid-validator.md`) on each block. Validation failure triggers one retry with the validator's error in the user prompt; persistent failure replaces the block with the fallback note (build prompt §11.6 standard).

### Confidence-aware prompts

Synthesis prompts at every level are confidence-aware (per data-model.md §7):
- HIGH-confidence inputs: state as fact.
- MEDIUM: hedge ("appears to", "based on the source").
- LOW: omit or note uncertainty ("the source is unclear about ...").

The rolled-up confidence flows up the hierarchy and is recorded on each summary's `confidence` field.

### Reference grounding (FR-016)

The synthesis prompts instruct the model to:
- Use only class FQNs, method FQNs, and module coordinates that appear in the input grounding.
- Refuse to invent stereotypes, frameworks, or concepts not in the inputs.
- When uncertain about a relationship, hedge ("the codebase suggests" rather than "the codebase implements").

The synthesizer post-processes each generated Markdown document to flag any FQN-shaped string that doesn't match a known graph node (best-effort lint; logged but not failed). Persistent FQN-shaped non-matches are recorded in the synthesis report.

### Dual-consumer formatting (FR-017)

Module documents follow the build prompt §11.3 structure:
- Front-matter `# <module-coordinate>` heading.
- `## Purpose` (one paragraph).
- `## Public surface` (controllers, services, repositories — references to class FQNs).
- `## Inter-module dependencies` (cross-module DEPENDS_ON edges — bulleted list).
- `## Cross-module method calls` (cross-module INVOKES edges — bulleted list with caller and callee FQNs).
- `## Mermaid diagram` (architecture diagram with classes as nodes, INVOKES as edges).
- `## Confidence` (rolled-up confidence and counts).

System overview follows §11.5 structure: high-level architecture diagram, narrative overview, technology stack inferred from POMs, key abstractions. Confidence-aware throughout.

### Idempotence and incrementality (FR-019, FR-020)

- Idempotence: re-running synthesize on unchanged inputs (no enrichment in between, no source changes) hits cache at every level. Zero LLM calls. The Markdown output is byte-identical (Strong Principle V via cache).
- Incrementality: changing one method's source mutates that method's `spec_hash`, which propagates `inputs_hash` change to its class summary, that class's package summary (if active), its module document, that module's subsystem summary (if active), and the system overview. All other summaries hit cache.

### Performance (FR-027 / SC-003)

The cascade is sequential (no concurrency). Performance is dominated by LLM call latency. Synthesis ≤30 min on production-scale codebases is verified by `tests/integration/test_user_project.py::test_performance_budgets` (gated on `CODE_ANALYZER_TEST_PROJECT` and `--live-llm`).

## Error contract

| Condition | Behavior |
|---|---|
| `AuditFailureBlocksSynthesisError` | Run aborts before any LLM call. |
| Mermaid validation fails after retry | Block replaced with fallback note (FR-015). Logged. Continues. |
| `LLMSchemaValidationError` (text completion fails to be coherent) | Logged; level skipped (e.g., one class summary fails); included in synthesis report. Higher levels handle the gap by hedging on confidence. |
| `LLMRateLimitError` / `LLMConnectionError` | Same retry behavior as enrichment. |
| `BudgetExceededError` | Clean abort. Partial Markdown output preserved. |
| Class summary references a method FQN not in its inputs | Logged as best-effort lint warning. Does not fail. Listed in synthesis report. |

## Test obligations

**Unit tests**:
- `tests/unit/test_synthesizer.py` — collapse-threshold decision (parametrized).
- `tests/unit/test_prompt_builder.py` (synthesis side) — given grounding inputs, assert prompt contains the expected sections and no hallucinated content from the test setup.
- `tests/unit/test_mermaid.py` — see `contracts/mermaid-validator.md`.
- `tests/unit/test_confidence_rollup.py` — see data-model.md §7.

**Integration tests** (in `tests/integration/test_multimodule_fixture.py`, using `mocked_llm_synthesis` fixture):
- `test_synthesize_multimodule_fixture`:
  - System overview written to `output/docs/system-overview.md`.
  - Module documents written for `domain` and `web` (parent skipped — packaging=pom).
  - No subsystem documents (project has 2 < 10 modules).
  - No package documents (each module has < 30 classes).
  - Each Markdown document is non-empty and contains the expected section headings.
  - All FQN references in module documents resolve to actual graph nodes (FR-016 lint).
- `test_synthesize_idempotent` (FR-019): re-run synthesize, assert zero new LLM calls and byte-identical output.
- `test_synthesize_incremental` (FR-020): mutate one class summary's input hash by changing a method spec, re-run, assert only that class's chain regenerates.
- `test_audit_blocks_synthesis` (FR-010): with audit FAILED, assert `synthesize` aborts; with `--force`, assert it proceeds.
- `test_synthesize_aggregator_passthrough` (FR-018): assert no module document for parent (packaging=pom).
- `test_synthesize_dry_run`: zero LLM calls, cost projection produced.
- `test_synthesize_module_filter`: with `--module web`, only web module documents regenerate (others reused from cache or skipped).

## Synthesis report (build prompt §6.10)

Written to `output/reports/synthesis-<ISO>.md`. Sections:

1. **Summary.** Total summaries generated by level, total tokens, total cost USD, wall-clock duration per level.
2. **Hierarchy decisions.** For each module: which level was used (collapsed / package). Repo-wide: whether subsystem level was active.
3. **Mermaid validation.** Total blocks generated, count of validation retries, count of fallback notes.
4. **Reference lint.** Count of FQN-shaped strings in generated docs that didn't match graph nodes (FR-016 sentinel).
5. **Cache behavior.** Cache hit / miss counts per level.
6. **Cost vs. projection.** Difference between actual cost and `--dry-run` projection.
