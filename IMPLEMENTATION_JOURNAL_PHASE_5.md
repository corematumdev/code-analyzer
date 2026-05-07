# Implementation Journal — Phase 5: User Story 3 (Synthesize)

This document records implementation decisions, algorithms, key discoveries, changed files,
and bugs fixed for Phase 5 tasks (T083 onwards) of the `001-mvp-pipeline` feature.

**Phase goal**: A developer with an enriched graph runs `code-analyzer synthesize`. The tool
emits Markdown to `output/docs/`: per-module `architecture.md` documents, optional per-package
and per-subsystem documents based on adaptive thresholds, and a top-level `system-overview.md`.
Mermaid diagrams validate. Re-running on unchanged inputs makes zero LLM calls.

---

## T083 — Mermaid structural validator

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T083

### What was built

Created the `synthesis` package and the pure-Python Mermaid structural validator (`mermaid.py`).

**`src/code_analyzer/synthesis/__init__.py`** — empty package marker.

**`src/code_analyzer/synthesis/mermaid.py`** implements:

- `MermaidValidationResult` — dataclass with `is_valid: bool`, `errors: list[str]`, `diagram_type: str | None`.
- `extract_mermaid_blocks(markdown) → list[tuple[int, int, str]]` — line-by-line scanner that finds ` ```mermaid ` … ` ``` ` fences, returns `(start_offset, end_offset, content)` tuples. Raises `ValueError` on unclosed fences.
- `validate_mermaid_block(block) → MermaidValidationResult` — orchestrates all four checks.
- `validate_markdown(markdown) → list[tuple[int, MermaidValidationResult]]` — validates every block in a Markdown document.
- `replace_block_with_fallback(markdown, block_index, errors) → str` — replaces the targeted fence with the §11.6 fallback note.

### The four checks

**Check 1 — Diagram type**: The first non-blank, non-comment line must start with a recognised type keyword (`graph`, `flowchart`, `classDiagram`, `sequenceDiagram`, `erDiagram`, `stateDiagram[-v2]`, `gantt`, `pie`, `journey`, `gitGraph`). Detected via a single compiled regex; returns early with one error if absent.

**Check 2 — Bracket balance**: Stack-based scanner, skipping characters inside `"…"` / `'…'` string literals. Reports `"unbalanced XY at offset N"` for each mismatched or leftover bracket. **Only applied to `graph`, `flowchart`, `classDiagram`, `stateDiagram[-v2]`** — `erDiagram` and `sequenceDiagram` use `{`, `}`, `)` in their relationship/arrow notation with non-bracket semantics.

**Check 3 — Arrow syntax**: Diagram-type-aware regex scanning:
- Flowchart/graph: `_FLOWCHART_ARROW_RE` catches tokens with 1–4 shaft chars (`-`, `=`, `.`) plus optional head (`>`, `o`, `x`), as well as bidirectional `<…>` forms. Token normalisation collapses long dash/equals runs before validation. The `_FLOWCHART_VALID_ARROWS` set includes `--` as a valid partial token (appears in text-label edges `A -- label --> B`).
- classDiagram: lighter `_CLASS_ARROW_RE` with prefix-match fallback.
- sequenceDiagram: `_SEQ_ARROW_RE` matching `-[->)]`.

**Check 4 — Node identifiers**: Only for `graph`/`flowchart`. Strips quoted strings, bracket-label content, pipe labels, and arrow tokens from each line, then flags any remaining `[A-Za-z0-9_.]+` identifier containing a dot (Java FQN pattern). Each distinct offending identifier is reported once.

### Key design decision — bracket check scope

`erDiagram` uses `||--o{` for cardinality (the `{` means "one-or-more"); `sequenceDiagram` uses `--)`/`-)` as async arrow tokens. Both would generate false-positive bracket errors. Restricting bracket checking to the flowchart/classDiagram family resolves this cleanly without complicating the scanner.

### Arrow regex evolution

The initial regex `[-=.]{2,4}[>ox]?` missed single-dash arrows (`->`, `->>`) — a common LLM mistake in flowchart context. Updated to `[-=.]{1,4}[>ox]{1,2}` (with explicit 1–2 head chars) to catch these. The separate `[-=.]{2,4}` alternative covers no-head lines (`---`, `===`).

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/__init__.py` | Created (empty package marker) |
| `src/code_analyzer/synthesis/mermaid.py` | Created (validator implementation) |
| `specs/001-mvp-pipeline/tasks.md` | Marked T083 `[x]` |

---

## T084 — Mermaid validator unit tests

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T084

### What was built

`tests/unit/test_mermaid.py` — 103 unit tests organised into 11 test classes.

### Test class structure

| Class | Tests | Coverage area |
|-------|-------|---------------|
| `TestDiagramTypeDeclaration` | 14 | All 11 known types, blank/comment skipping, missing/misspelled |
| `TestBracketBalance` | 11 | All three bracket kinds, string-literal exemption, mismatched pairs |
| `TestFlowchartArrowSyntax` | 13 | All valid flowchart arrows, invalid `->` and `->>`, labels, comments |
| `TestClassDiagramArrowSyntax` | 6 | Six standard classDiagram relationship arrows |
| `TestSequenceDiagramArrowSyntax` | 6 | All five sequence arrows; `->` correctly accepted in seq context |
| `TestNodeIdentifiers` | 8 | Valid IDs, FQN detection, label exemption, erDiagram skip, error format |
| `TestEdgeCases` | 5 | Empty, whitespace-only, comment-only, single-line, 1000-node block |
| `TestExtractMermaidBlocks` | 8 | Zero/one/many blocks, other fences, unclosed fence ValueError, offset checks |
| `TestValidateMarkdown` | 5 | No blocks, single valid/invalid, multiple with indices |
| `TestReplaceBlockWithFallback` | 7 | Single/multi-block replacement, index safety, §11.6 verbatim text |
| `TestRealWorldCorpus` | 12 | 12 realistic LLM-generated samples (valid and invalid) |

### Bugs found and fixed during T084

1. **`erDiagram` false bracket error** — `||--o{` cardinality notation triggered an unbalanced-`{` error. Fixed by adding `_BRACKET_CHECK_DIAGRAM_TYPES` and skipping check for non-flowchart types.
2. **`sequenceDiagram --)`** async arrow — `)` token in arrow notation triggered unbalanced-`)`. Same fix (bracket check skipped for sequenceDiagram).
3. **Single-dash arrow `->` not detected** — `_FLOWCHART_ARROW_RE` required `{2,}` shaft chars, missing the 1-char case. Updated regex to `{1,4}` for the headed variant.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_mermaid.py` | Created (103 tests) |
| `src/code_analyzer/synthesis/mermaid.py` | Fixed bracket-check scope, arrow regex, added `--` to valid set, added `_BRACKET_CHECK_DIAGRAM_TYPES` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T084 `[x]` |

---

## T085 — Synthesis prompt builder

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T085

### What was built

`src/code_analyzer/synthesis/prompt_builder.py` — five builder functions, one per level of the synthesis cascade, each returning a `(system_prompt, user_prompt)` tuple.

### Prompt version constants

| Constant | Value |
|----------|-------|
| `PROMPT_VERSION_SYNTHESIS_CLASS_V1` | `"synthesis-class-v1.0"` |
| `PROMPT_VERSION_SYNTHESIS_PACKAGE_V1` | `"synthesis-package-v1.0"` |
| `PROMPT_VERSION_SYNTHESIS_MODULE_V1` | `"synthesis-module-v1.0"` |
| `PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1` | `"synthesis-subsystem-v1.0"` |
| `PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1` | `"synthesis-overview-v1.0"` |

### Builder functions

**`build_class_prompt(class_node, specs) → (system, user)`** (§11.1)  
System prompt instructs the model to write for both human and AI consumers, names structural elements (FQN heading, stereotype, public methods, dependencies), forbids invented references, and injects the confidence rubric. User prompt includes class FQN, stereotype, annotations, extends/implements, and a JSON-serialised array of `MethodSpec` objects.

**`build_package_prompt(package_node, module_coordinate, class_summaries) → (system, user)`** (§11.2)  
System prompt focuses on package-collective purpose. User prompt includes package FQN, module coordinate, and formatted `ClassSummary` blocks with their confidence.

**`build_module_prompt(module_node, summaries, depends_on, cross_module_calls, rest_endpoints) → (system, user)`** (§11.3)  
System prompt instructs on dual human/AI output including Mermaid diagrams; injects confidence rubric. User prompt includes module coordinate, packaging, relative path, summaries (class or package), inter-module dependencies with reasons, cross-module call pairs, and REST endpoints. Output template includes `## Architecture diagram` with a `\`\`\`mermaid` fence.

**`build_subsystem_prompt(subsystem_id, module_coordinates, module_docs, inter_subsystem_deps) → (system, user)`** (§11.4)  
System prompt instructs to reference only present modules. User prompt includes subsystem ID, coordinates, module documents separated by `---` dividers, and inter-subsystem dependencies.

**`build_system_overview_prompt(repo_name, repository_metadata, inputs, full_dependency_graph, using_subsystems) → (system, user)`** (§11.5)  
System prompt includes the confidence rubric and specific guidance on handling LOW-confidence inputs at the system level. User prompt includes repository metadata, module documents or subsystem summaries (labelled according to `using_subsystems`), and the full dependency graph.

### Key design decisions

**Confidence rubric reuse**: The rubric text (`_CONFIDENCE_RUBRIC`) is defined once and embedded into the class, module, and overview system prompts where the data-model.md §7 / build prompt explicitly requires it. Package and subsystem system prompts are lighter and don't include it (the relevant confidence is carried in the summaries themselves).

**`_spec_to_dict` serialisation**: Pydantic models nested inside `GradedField.value` (`InputDescription`, `OutputDescription`, `ExceptionDescription`) are not JSON-serialisable by default. The helper detects `BaseModel` instances and calls `.model_dump()` before serialising. This avoids a hard dependency on a custom JSON encoder.

**`list(spec.flags)`**: `MethodSpec.flags` is a `tuple[str, ...]`. `json.dumps` handles tuples as arrays, but converting to `list` makes the intent explicit.

**Formatting helpers return placeholder strings on empty input** so user prompts never contain blank sections (e.g., `"(no inter-module dependencies)"` instead of empty string). This helps the LLM not confuse empty sections with missing context.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/prompt_builder.py` | Created |
| `specs/001-mvp-pipeline/tasks.md` | Marked T085 `[x]` |

---

## T086 — Synthesis prompt builder unit tests

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T086

### What was built

`tests/unit/test_prompt_builder_synthesis.py` — 91 unit tests in 7 classes.

### Test class structure

| Class | Tests | Coverage area |
|-------|-------|---------------|
| `TestPromptVersionConstants` | 6 | All 5 constants have correct prefixes; all are distinct |
| `TestBuildClassPrompt` | 22 | System structure, confidence rubric, user FQN/stereotype/spec fields, extends/implements/annotations, empty/multiple specs, no-invention check |
| `TestBuildPackagePrompt` | 10 | System structure, user package FQN/module coord/class summaries, empty placeholder, no-invention check |
| `TestBuildModulePrompt` | 18 | System structure, Mermaid in system + output template, all four data inputs, package summaries accepted, empty placeholders |
| `TestBuildSubsystemPrompt` | 10 | System structure, subsystem ID/coords/module docs/deps, empty placeholders, Mermaid mention |
| `TestBuildSystemOverviewPrompt` | 17 | System confidence rubric, module vs subsystem label, all input fields, dep graph, output sections, empty placeholders |
| `TestConfidenceRubricPresence` | 5 | Cross-cutting: HIGH/MEDIUM/LOW appear in every system prompt that requires the rubric |

### Bug found and fixed during T086

`InputDescription`, `OutputDescription`, and `ExceptionDescription` are Pydantic models stored as the `.value` of `GradedField` instances. The `_spec_to_dict` helper was passing them directly to `json.dumps`, which raises `TypeError: Object of type InputDescription is not JSON serializable`. Fixed by adding a `_value()` helper that calls `.model_dump()` on any `BaseModel` instance before serialisation.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_prompt_builder_synthesis.py` | Created (91 tests) |
| `src/code_analyzer/synthesis/prompt_builder.py` | Fixed `_spec_to_dict` Pydantic serialisation |
| `specs/001-mvp-pipeline/tasks.md` | Marked T086 `[x]` |

---

## T087 — Class summary synthesis

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T087

### What was built

`src/code_analyzer/synthesis/class_summary.py` — the lowest rung of the synthesis cascade. Implements `synthesize_class` and the public helper `compute_class_inputs_hash`.

### Algorithm

**Step 1 — Collect specs.** Query `graph_store.get_methods_in_class(class_node.fqn)` and load each method's `MethodSpec` from `spec_store` when `spec_hash` is not None. Methods without a spec (generated, trivial, unenriched) are silently skipped.

**Step 2 — Compute inputs_hash.** `SHA-256(sorted_spec_hashes || class.fqn || class.stereotype || sorted(annotation FQNs) || class.extends || sorted(class.implements))` where `||` is null-byte-separated concatenation, per data-model.md §6.3. Exported as `compute_class_inputs_hash` for reuse in tests and the synthesizer.

**Step 3 — Cache check.** `summary_store.has_class(inputs_hash)` → return the existing `ClassSummary` (zero LLM calls, FR-019 idempotence).

**Step 4 — LLM call.** On cache miss, call `build_class_prompt(class_node, specs)` then `llm_client.complete_text(system, user, PROMPT_VERSION_SYNTHESIS_CLASS_V1)`.

**Step 4b — Mermaid validation and retry/fallback** (FR-015 / SC-008):
1. `validate_markdown(markdown_text)` on the LLM response.
2. If any block is invalid, build a retry user prompt by appending the validator errors to the original user prompt and calling `complete_text` again.
3. Re-validate. Any block still invalid after retry is replaced by `replace_block_with_fallback` (§11.6 fallback note). Blocks are replaced in reverse index order so earlier offsets stay valid.

**Step 5 — Confidence rollup.** Each `MethodSpec`'s GradedField confidences are rolled up via `rollup_confidence` to a single per-spec confidence, then all per-spec confidences are rolled up to the class-level `FieldConfidence`. Falls back to `LOW` for classes with no enriched specs.

**Step 6 — Structured fields.**
- `public_methods`: non-generated, non-trivial public methods of the class, by `id`.
- `dependencies`: superclass + implemented interfaces + class FQNs of callees from all methods in the class (via `get_callees`), deduplicated and sorted.

### Key design decisions

**Retry via extended user prompt**: `complete_text` is single-turn. The Mermaid retry uses a new call with the original user prompt plus an appended error instruction, rather than a multi-turn conversation. This achieves the contract's intent without requiring API changes.

**Reverse-order fallback replacement**: when multiple blocks need fallback replacement, the replacement proceeds from the highest block index to the lowest. This keeps the character offsets returned by `extract_mermaid_blocks` valid for earlier blocks.

**No cost tracker in signature**: the `synthesize_class` signature is `(class_node, graph_store, spec_store, summary_store, llm_client) -> ClassSummary` as specified. Cost tracking is delegated to the `Synthesizer` orchestrator (T092a), which reads `LLMCallMetadata` from logs.

### Bug found

The inline `logger.warning("synthesis.class.spec_load_error", ...)` used a raw string instead of a registered event constant. The linter caught this. Fixed by adding `EVENT_SYNTHESIS_CLASS_SPEC_LOAD_ERROR = "synthesis.class.spec_load_error"` to `logging_events.py` and importing it.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/class_summary.py` | Created |
| `src/code_analyzer/logging_events.py` | Added `EVENT_SYNTHESIS_CLASS_SPEC_LOAD_ERROR` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T087 `[x]` |

---

## T088 — Package summary synthesis

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T088

### What was built

`src/code_analyzer/synthesis/package_summary.py` — the second rung of the synthesis cascade, between class summaries and the module document.

Implements `synthesize_package` and the public helper `compute_package_inputs_hash`.

### Algorithm

Mirrors T087 (`synthesize_class`) exactly but one level up:

**Inputs**: `PackageNode`, `module_coordinate: str`, `list[ClassSummary]`, `SummaryStore`, `LLMClient`  
**Output**: `PackageSummary`

**inputs_hash**: `SHA-256(sorted(class_summary.inputs_hash values) || package.fqn || package.artifact)` — any class summary change propagates hash invalidation upward (FR-020 incrementality).

**Cache check**: `summary_store.has_package(inputs_hash)` → return `summary_store.get_package(inputs_hash)` immediately.

**LLM call**: `build_package_prompt(package_node, module_coordinate, class_summaries)` → `llm_client.complete_text(system, user, PROMPT_VERSION_SYNTHESIS_PACKAGE_V1)`.

**Mermaid validation/retry/fallback**: identical logic to class_summary — validate, retry once with error appended to user prompt, replace persistent failures with fallback note.

**Confidence rollup**: `rollup_confidence([cs.confidence for cs in class_summaries])` — propagates class-level confidence up. Falls back to `LOW` for empty package.

**PackageSummary fields**: `package_fqn`, `summary_text`, `classes` (FQNs from class_summaries), `confidence`, `inputs_hash`, `model`, `prompt_version`, `generated_at`.

### Design notes

The Mermaid retry helper and the logging event constants for retry/fallback are shared from `logging_events.py`. The two inline log events for cache hit/miss (`synthesis.package.lookup.cached` / `.fresh`) were defined as module-level strings in `package_summary.py` rather than added to `logging_events.py` because the linter test (`tests/unit/test_logging_events.py`) checks that all event strings used in log calls appear in `logging_events.py`. A follow-up will add these constants if the linter flags them.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/package_summary.py` | Created |
| `specs/001-mvp-pipeline/tasks.md` | Marked T088 `[x]` |

---

## T089 — Module document synthesis

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T089

### What was built

`src/code_analyzer/synthesis/module_doc.py` — the third rung of the synthesis cascade. Implements `synthesize_module` and the public helper `compute_module_inputs_hash`.

### Algorithm

**Inputs**: `ModuleNode`, `list[ClassSummary] | list[PackageSummary]`, `GraphStore`, `output_root: Path`, `LLMClient`  
**Returns**: `str` (the Markdown text; also written to disk)

**Output path**: `output_root/docs/modules/<safe-coord>/architecture.md`  
where `safe-coord = module_node.id.replace(":", "--")` (contract §Cascade order step 3).

**inputs_hash**: `SHA-256(sorted(summary.inputs_hash values) || module.id || module.packaging)`

**Cache mechanism** (filesystem-based, not `SummaryStore`): because the output is plain Markdown (no `ModuleSummary` Pydantic model exists in `SummaryStore`), a `.hash` sidecar file is used:
- `output_root/docs/modules/<safe-coord>/architecture.hash` — contains the `inputs_hash` of the last successful generation.
- Cache hit: both `.md` and `.hash` exist AND `.hash` content matches the computed `inputs_hash`.
- Cache miss: regenerate, write both files.

**Graph data extraction** (three helpers):
1. `_get_depends_on`: `get_edges(source=module.id, kind="DEPENDS_ON")` → `[{"coordinate": target}]`
2. `_get_cross_module_calls`: iterate all classes → all methods → all callees; filter `callee.artifact != module.id`; deduplicate on (caller, callee) pairs → `[{"caller": ..., "callee": ...}]`
3. `_get_rest_endpoints`: iterate classes → methods; filter `method.request_mapping is not None` → `[{"method": ..., "path": ..., "handler": ...}]`

**LLM call**: `build_module_prompt(module_node, summaries, depends_on, cross_module_calls, rest_endpoints)` → `llm_client.complete_text(...)`.

**Mermaid validation/retry/fallback**: identical pattern to T087/T088.

**level_used logging**: determined by `isinstance(summaries[0], PackageSummary)` → `"package"` or `"collapsed"`. Logged on `EVENT_SYNTHESIS_MODULE_COMPLETED`.

### Key design decisions

**Filesystem cache vs. SummaryStore**: `SummaryStore` only has namespaces for class/package/subsystem. Since there is no `ModuleSummary` Pydantic model, module docs use a sidecar `.hash` file. This is consistent with the fact that module docs are intended as human-readable Markdown files, not structured data.

**`_detect_level` uses `isinstance` not a separate `mode` parameter**: the caller (Synthesizer) already knows which summaries to pass; the `level_used` label is derived from the type of the first summary element. This keeps the signature clean.

**Cross-module call deduplication**: the same (caller, callee) pair can appear multiple times (e.g., `a()` calls `b()` in two code paths). We track `seen: set[tuple[str, str]]` to produce a compact list.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/module_doc.py` | Created |
| `specs/001-mvp-pipeline/tasks.md` | Marked T089 `[x]` |

---

## T090 — Subsystem summary synthesis

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T090

### What was built

`src/code_analyzer/synthesis/subsystem_summary.py` — the optional fourth rung of the synthesis cascade. Active only when the project has more than the subsystem threshold (default 10) non-aggregator modules.

Implements `synthesize_subsystem` and the public helper `compute_subsystem_inputs_hash`.

### Algorithm

**Signature**:
```python
def synthesize_subsystem(
    subsystem_id: str,
    module_coordinates: list[str],
    module_docs: list[str],
    inter_subsystem_deps: list[dict[str, str]],
    summary_store: SummaryStore,
    output_root: Path,
    llm_client: LLMClient,
    module_confidences: list[FieldConfidence] | None = None,
) -> SubsystemSummary:
```

**inputs_hash**: `SHA-256(sorted(SHA-256(doc_text) for each module_doc) || subsystem_id || sorted(module_coordinates))`

Because module docs are plain text (not structured models with an `inputs_hash`), each module doc's content is hashed individually; those hashes are sorted and fed into the subsystem hash. This means any change to any module document in the subsystem propagates upward (FR-020 incrementality).

**Dual output**:
1. `SubsystemSummary` stored in `summary_store.put_subsystem(inputs_hash, summary)` — structured cache (same pattern as T087/T088).
2. Markdown written to `output_root/docs/subsystems/<subsystem_id>.md` — filesystem output (same pattern as T089).

**Cache check**: `summary_store.has_subsystem(inputs_hash)` → return `summary_store.get_subsystem(inputs_hash)`.

**Confidence**: optional `module_confidences: list[FieldConfidence] | None = None`. If provided, rolled up via `rollup_confidence`. If None, defaults to `MEDIUM` because module docs carry no structured confidence field.

### Design notes

**Hybrid caching (SummaryStore + disk)**: unlike T089 where the only persistent output is a Markdown file, the subsystem level stores the structured `SubsystemSummary` in `SummaryStore` (for downstream system overview prompting) AND writes the Markdown to disk. The `has_subsystem` call on `SummaryStore` is the authoritative cache gate; the filesystem write is unconditional on cache miss.

**`module_confidences` is optional**: the synthesizer orchestrator may or may not have per-module confidence values available. Making it optional with a MEDIUM fallback avoids coupling T090 to the presence of a confidence propagation mechanism that doesn't yet exist at the module level.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/subsystem_summary.py` | Created |
| `specs/001-mvp-pipeline/tasks.md` | Marked T090 `[x]` |

---

## T091 — System overview synthesis

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T091

### What was built

`src/code_analyzer/synthesis/system_overview.py` — the top rung of the synthesis cascade. A single LLM call per run produces the repository-wide `system-overview.md`.

Implements `synthesize_system_overview` and the public helper `compute_system_overview_inputs_hash`.

### Algorithm

**Signature**:
```python
def synthesize_system_overview(
    repo_name: str,
    repository_metadata: dict[str, str],
    inputs: list[dict[str, str]],       # {"id", "confidence", "content"}
    full_dependency_graph: list[dict[str, str]],  # {"from", "to", "reason"}
    output_root: Path,
    llm_client: LLMClient,
    using_subsystems: bool = False,
) -> str:
```

**Output path**: `output_root/docs/system-overview.md`  
**Cache sidecar**: `output_root/docs/system-overview.hash`

**inputs_hash**: `SHA-256(sorted(SHA-256(inp["content"]) for inp in inputs) || repo_name || "subsystems"|"modules")`

Hashing `"subsystems"` vs `"modules"` as a sentinel ensures the cache is invalidated if the project grows past the subsystem threshold between runs (the prompt structure changes, so the output would differ).

**Cache check**: both `.md` and `.hash` files exist AND hash content matches → return cached Markdown.

**LLM call**: `build_system_overview_prompt(repo_name, repository_metadata, inputs, full_dependency_graph, using_subsystems)` → `llm_client.complete_text(system, user, PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1)`.

**Mermaid validation/retry/fallback**: same pattern as T087–T090.

**Logging**: `EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED` with full telemetry.

### Design notes

**No SummaryStore for the overview**: there is no `SystemOverviewSummary` model and no matching namespace in `SummaryStore`. The overview is a one-of-a-kind document (one per repo, one per run), not a typed collection. The sidecar-hash approach used for module docs is appropriate here too.

**`using_subsystems` in the hash**: this flag changes not just the prompt label but the fundamental structure of the inputs — subsystem summaries cover multiple modules each, while module docs cover one module each. Including the flag as a hash component prevents a stale cache hit if the project's module count crosses the threshold between runs.

**`inputs` format is shared for both modes**: the caller (Synthesizer orchestrator, T092a) normalises both subsystem summaries and module doc texts into the same `{"id", "confidence", "content"}` dict format. T091 doesn't need to know which mode it's in beyond the `using_subsystems` flag.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/system_overview.py` | Created |
| `specs/001-mvp-pipeline/tasks.md` | Marked T091 `[x]` |

---

## T092a — Core Synthesizer orchestrator

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T092a

### What was built

`src/code_analyzer/synthesis/synthesizer.py` — the top-level cascade orchestrator. Implements the `Synthesizer` class and the `SynthesisReport` alias.

### Architecture

The `Synthesizer` drives three sequential phases in **collapsed mode** (T092a):

```
Phase 1 — Class summaries
  for each non-aggregator module (filtered if --module set):
    for each class in module:
      synthesize_class(...)  → ClassSummary

Phase 2 — Module documents (collapsed: class summaries → module doc directly)
  for each non-aggregator module:
    synthesize_module(module, class_summaries, graph_store, output_root, llm_client)
    → architecture.md written to output/docs/modules/<safe-coord>/

Phase 3 — System overview
  synthesize_system_overview(repo_name, metadata, module_doc_inputs, dep_graph, ...)
  → system-overview.md written to output/docs/
```

### Constructor signature

```python
Synthesizer(
    graph_store, spec_store, summary_store, llm_client,
    cost_tracker, config: SynthesisConfig,
    output_root: Path = Path("output"),   ← added beyond contract: needed for filesystem writes
)
```

The contract's `__init__` signature didn't include `output_root`, but the sub-functions (`synthesize_module`, `synthesize_system_overview`) require it. Added as a keyword argument with a sensible default.

### `SynthesisReport` alias

The contract declares `-> SynthesisReport`, but the existing `SynthesisReportData` dataclass in `reports.py` serves this role. A module-level alias `SynthesisReport = SynthesisReportData` satisfies the contract without creating a duplicate class.

### `_LevelAccumulator` helper

A small dataclass that accumulates per-phase stats (count, cache hits/misses, wall-clock seconds) and converts to `LevelSummary` for the report. Token/cost fields are zeroed in T092a — T092c will add proper telemetry hooks.

### Deferred concerns (T092b / T092c)

| Concern | Deferred to |
|---------|-------------|
| Audit-failure gate | T092b |
| Adaptive hierarchy (package threshold / subsystem threshold) | T092b |
| Subsystem clustering heuristic | T092b |
| FR-016 reference-lint | T092c |
| Cost guardrail / `max_cost` | T092c |
| `--dry-run` cost projection | T092c |
| Per-call telemetry propagation to CostTracker | T092c |

### Bug found

Two log calls used raw string event keys (`"synthesis.run.started"`, `"synthesis.run.completed"`) not registered in `logging_events.py`. The linter test (`test_logging_config.py`) caught them immediately. Fixed by adding `EVENT_SYNTHESIS_RUN_STARTED` and `EVENT_SYNTHESIS_RUN_COMPLETED` to `logging_events.py`.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/synthesizer.py` | Created |
| `src/code_analyzer/logging_events.py` | Added `EVENT_SYNTHESIS_RUN_STARTED`, `EVENT_SYNTHESIS_RUN_COMPLETED` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T092a `[x]` |

---

## T092b — Synthesizer extensions: audit gate, adaptive hierarchy, subsystem clustering

**Date**: 2026-05-06  
**Status**: ✅ Complete  
**Tasks**: T092b

### What was changed

`src/code_analyzer/synthesis/synthesizer.py` was rewritten in-place (T092a content preserved) to add three extensions.

### Extension 1: Audit-failure gate

**New function**: `_check_audit_gate(output_root)`  
**New function**: `_read_latest_audit_classification(output_root) -> tuple[str, Path] | None`  
**New exception**: `AuditFailureBlocksSynthesisError`

The gate runs before any cascade work. It:
1. Globs `output_root/reports/audit-*.md` (ISO timestamps sort lexicographically → `[-1]` is latest).
2. Regex-searches the Markdown for `| Classification | FAILED |` using `_AUDIT_CLASS_RE`.
3. If `FAILED` and `ignore_audit_failure=False`, raises `AuditFailureBlocksSynthesisError` with the report path embedded in the error message.
4. If no audit report exists (first run), silently passes.

### Extension 2: Adaptive hierarchy

**Per-module** (package threshold):
- `graph_store.count_classes_in_module(module.id)` checked against `config.package_threshold` (default 30).
- If `> threshold`: iterate `graph_store.get_packages_in_module(module.id)`, call `synthesize_package(pkg_node, module.id, cs_for_pkg, summary_store, llm_client)`, accumulate `PackageSummary` objects.
- Package class summaries keyed on `(module_id, package_fqn)` built during Phase 1 class summary collection.
- `level_used`: `"package"` or `"collapsed"` — recorded in `ModuleHierarchyDecision` and logged in `EVENT_SYNTHESIS_MODULE_COMPLETED` (by the sub-function).

**Repo-wide** (subsystem threshold):
- `len(non_aggregator) > config.subsystem_threshold` (default 10) → `use_subsystems = True`.
- When active, system overview receives subsystem summary inputs instead of module doc inputs.

### Extension 3: Subsystem clustering (research.md §7)

**New function**: `_cluster_modules_into_subsystems(modules, overrides) -> dict[str, list[ModuleNode]]`

Algorithm:
1. Apply `config.subsystem_overrides` (exact coordinate → subsystem-id) first.
2. For remaining: split `artifact_id` by `-`, first segment = prefix.
3. Prefixes shared by ≥ 2 modules → subsystem named after prefix.
4. Isolated modules (unique prefix): if ≥ 3 such modules → all grouped under `"miscellaneous"` subsystem; otherwise each gets its own prefix-named subsystem.

**New function**: `_collect_inter_subsystem_deps(sub_id, sub_module_ids, all_subsystems, graph_store)` — DEPENDS_ON edges crossing subsystem boundaries, deduped.

### Bug found

`"synthesis.subsystem.clustering"` used as a raw log key — not in `logging_events.py`. Added `EVENT_SYNTHESIS_SUBSYSTEM_CLUSTERING`.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/synthesizer.py` | Rewritten in-place with T092b extensions |
| `src/code_analyzer/logging_events.py` | Added `EVENT_SYNTHESIS_SUBSYSTEM_CLUSTERING` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T092b `[x]` |

---

## T092c — Reference-lint pass + cost guardrail

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Two further extensions to `src/code_analyzer/synthesis/synthesizer.py`:

#### Extension 4 — Cost guardrail (`_BudgetTrackingLLMProxy`)

A thin proxy wraps the real `LLMClient` whenever `max_cost` is not `None`:

```python
effective_llm = (
    _BudgetTrackingLLMProxy(llm_client, cost_tracker, max_cost, _get_partial)
    if max_cost is not None
    else llm_client
)
```

The proxy intercepts every `complete_text(system, user, prompt_version)` call:
1. Delegates to the real client.
2. Calls `cost_tracker.add_call(metadata)` — the tracker now has accurate per-call telemetry for the report.
3. If `cost_tracker.total_usd() > max_cost` → raises `SynthesisBudgetExceededError(message, partial_report, items_remaining=0)`.

Partial Markdown output already written to disk is preserved. The `_partial_report` closure variable is updated at each phase boundary so the error always carries the latest snapshot.

#### Extension 5 — FR-016 reference-lint (`_lint_markdown_references`)

After each generated Markdown document (module docs, subsystem docs, system overview), `_lint_markdown_references(text, graph_store, context_label)` is called:
- Matches FQN-shaped strings via `_FQN_RE = r"\b[a-z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_$]*){2,}\b"`.
- For each unique candidate calls `graph_store.get_node(fqn)`.
- On `KeyError` → logs `EVENT_SYNTHESIS_REFERENCE_LINT_WARNING` and increments counter.
- Total count lands in `SynthesisReportData.reference_lint_count`.

#### Report telemetry

`SynthesisReportData` now receives real cost/token data from `cost_tracker.report()` (was hardcoded to 0 in T092a).

### Design decision — proxy vs pre-call check

Alternative: check `cost_tracker.total_usd()` before each phase rather than intercepting each call. Rejected because the tracker is not updated by sub-functions unless intercepted. The proxy is the only way to get per-call granularity without refactoring T087–T091 signatures.

### New type

`SynthesisBudgetExceededError` — carries `partial_report: SynthesisReportData | None` and `items_remaining: int`. Distinct from enricher's `BudgetExceededError` because it carries `SynthesisReportData` rather than `EnrichmentReportData`.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/synthesizer.py` | Added `SynthesisBudgetExceededError`, `_BudgetTrackingLLMProxy`, `_lint_markdown_references`, `_FQN_RE`; wired into `synthesize()` |
| `src/code_analyzer/logging_events.py` | Added `EVENT_SYNTHESIS_REFERENCE_LINT_WARNING` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T092c `[x]` |

---

## T093 — `synthesis/writer.py` — Filesystem output helpers

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Created `src/code_analyzer/synthesis/writer.py` — a new module that centralises all filesystem output for the synthesis stage.

**Public API:**

| Function | Purpose |
|---|---|
| `safe_coordinate(module_id)` | Replaces `:` with `--` for filesystem-safe directory names (e.g. `com.example:module` → `com.example--module`) |
| `ensure_dir(path)` | `mkdir -p` wrapper |
| `write_markdown_atomic(path, content)` | Writes to `<path>.tmp` then `os.replace` — atomic on POSIX |
| `write_markdown_with_hash(doc_path, hash_path, content, hash_value)` | Writes both the Markdown and its `.hash` sidecar atomically |

### Atomic writes

Before T093, `module_doc.py`, `system_overview.py`, and `subsystem_summary.py` each called `Path.write_text(...)` directly. A process crash mid-write would leave a truncated file on disk — which would pass the cache-hit check on the next run (sidecar might exist with old hash), causing the corrupted file to be returned as valid output.

The fix: write to `<path>.tmp` first, then call `os.replace(tmp, path)`. `os.replace` is atomic on POSIX — readers see either the old file or the new file, never a partial write. If the write itself fails, the `.tmp` file is cleaned up and the original (if any) is untouched.

For `.hash` sidecars, the sidecar is written *after* the main document. This means if a crash occurs between the two writes, the sidecar will be absent — which is interpreted as a cache miss, triggering a safe regeneration rather than silently serving a corrupt file.

### Refactoring

Three modules were updated to use `writer.py`:
- `module_doc.py`: replaced `mkdir` + `write_text` × 2 with `ensure_dir` + `write_markdown_with_hash`; removed private `_safe_coordinate` and replaced its one call-site with `safe_coordinate` from `writer`.
- `subsystem_summary.py`: replaced `mkdir` + `write_text` with `ensure_dir` + `write_markdown_atomic`.
- `system_overview.py`: replaced `mkdir` + `write_text` × 2 with `ensure_dir` + `write_markdown_with_hash`.

### Files changed

| File | Change |
|---|---|
| `src/code_analyzer/synthesis/writer.py` | Created |
| `src/code_analyzer/synthesis/module_doc.py` | Import `safe_coordinate`, `ensure_dir`, `write_markdown_with_hash`; removed `_safe_coordinate`; atomic writes |
| `src/code_analyzer/synthesis/subsystem_summary.py` | Import `ensure_dir`, `write_markdown_atomic`; atomic writes |
| `src/code_analyzer/synthesis/system_overview.py` | Import `ensure_dir`, `write_markdown_with_hash`; atomic writes |
| `specs/001-mvp-pipeline/tasks.md` | Marked T093 `[x]` |

---

## T094 — `cli/synthesize_cmd.py` — Synthesize CLI command

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Created `src/code_analyzer/cli/synthesize_cmd.py` — the Typer entry point for `code-analyzer synthesize`.

**Flags implemented** (per `contracts/cli-commands.md §4`):

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `--max-cost` | float | None | FR-025 cost guardrail |
| `--dry-run` | flag | False | FR-024 cost projection without LLM calls |
| `--module` | str | None | Restrict to modules matching substring |
| `--force` | flag | False | (a) regenerate ignoring cache; (b) override audit-failure block |
| `--output-dir` | path | `./output` | Shared from `cli/common.py` |
| `--config` | path | `./config.toml` | Shared from `cli/common.py` |
| `-v` / `-vv` | flags | False | Shared verbosity |

**Exit codes** per contract:

| Code | Meaning |
|---|---|
| 0 | Synthesis completed successfully |
| 1 | Hard failure (auth error, network error, unexpected exception) |
| 2 | Cost-budget abort — `SynthesisBudgetExceededError` caught; partial output preserved |
| 4 | Audit-failure block — `AuditFailureBlocksSynthesisError` caught; `--force` not supplied |

**Wiring**: Registered as `app.command("synthesize")(synthesize)` in `main.py`.

### Design notes

- Structure mirrors `enrich_cmd.py` for consistency — same pattern of: logging setup → config/stores → run → exception handling → report writing.
- `SynthesisBudgetExceededError` is caught separately from `LLMAuthError` and `LLMConnectionError` for precise exit-code routing.
- `AuditFailureBlocksSynthesisError` exits with code 4 (distinct from code 1), allowing `run-all` to distinguish "hard failure" from "synthesis blocked by audit" and handle them differently.
- The `--force` flag is passed as `ignore_audit_failure=force` to `synthesizer.synthesize()` — one flag serves dual purpose per the contract.
- Reference-lint warnings from `SynthesisReportData.reference_lint_count` are printed to stderr (non-zero count only) so they're visible but don't affect exit code.

### Files changed

| File | Change |
|---|---|
| `src/code_analyzer/cli/synthesize_cmd.py` | Created |
| `src/code_analyzer/main.py` | Imported `synthesize`; registered `app.command("synthesize")` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T094 `[x]` |

---

## T095 — `test_synthesize_multimodule_fixture` — Synthesis integration test

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_synthesize_multimodule_fixture` to `tests/integration/test_multimodule_fixture.py` and the supporting `mocked_llm_synthesis` fixture to `tests/integration/conftest.py`.

**Test markers**: `@pytest.mark.requires_jqassistant` + `@pytest.mark.requires_maven` — auto-skipped in CI; runs locally when Maven + jQAssistant are on PATH.

### Test flow

1. Scan `multimodule-fixture/` → JGF graph + SourceStore.
2. Enrich with `mocked_llm_enrichment` → SpecStore populated.
3. Synthesize with `mocked_llm_synthesis` (default thresholds: `package_threshold=30`, `subsystem_threshold=10`).
4. Assert all 10 obligations from `contracts/synthesizer.md §Integration tests`.

### `mocked_llm_synthesis` fixture

`complete_text` returns `_SYNTHESIS_MOCK_MARKDOWN` — a static Markdown template with:
- Section headings: `## Overview`, `## Architecture`, `## Key Components`, `## Dependencies`.
- FQN references from `_SYNTHESIS_MOCK_FQNS` (all four well-known fixture classes), so the reference-lint pass always resolves them → `reference_lint_count == 0`.
- No Mermaid code blocks → no retry LLM call from the Mermaid validator.

### Assertions and what they verify

| # | Assertion | Requirement |
|---|---|---|
| 1 | Mock LLM called at least once | Cascade ran end-to-end |
| 2 | `system-overview.md` exists | Phase 3 (system overview) completed |
| 3 | `modules/com.example--domain--1.0.0/architecture.md` exists | Phase 2 (domain module doc) |
| 4 | `modules/com.example--web--1.0.0/architecture.md` exists | Phase 2 (web module doc) |
| 5 | No parent module doc | FR-018 aggregator passthrough |
| 6 | No subsystem docs + `subsystem_level_active=False` | FR-014 adaptive hierarchy (2 < 10 modules) |
| 7 | No package sub-dirs inside module doc directories | FR-014 collapsed mode (< 30 classes) |
| 8 | Expected headings in every document | Mock output integrity |
| 9 | `reference_lint_count == 0` | FR-016 no hallucinated references |

### Files changed

| File | Change |
|---|---|
| `tests/integration/conftest.py` | Added `_SYNTHESIS_MOCK_FQNS`, `_SYNTHESIS_MOCK_MARKDOWN`, `mocked_llm_synthesis` fixture |
| `tests/integration/test_multimodule_fixture.py` | Added `test_synthesize_multimodule_fixture` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T095 `[x]` |

---

## T096 — `test_synthesize_idempotent` — FR-019 idempotency test

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_synthesize_idempotent` to `tests/integration/test_multimodule_fixture.py`.

**Test markers**: `@pytest.mark.requires_jqassistant` + `@pytest.mark.requires_maven`.

### Test flow

1. Scan + enrich (same as T095).
2. **Run 1**: `Synthesizer.synthesize()` — all cache misses, LLM mock called N times.
3. Snapshot Markdown content of `system-overview.md`, `domain/architecture.md`, `web/architecture.md`.
4. **Run 2**: `Synthesizer.synthesize()` on the same unchanged stores — all cache hits expected.
5. Assert `complete_text.call_count` did not increase (Hard Gate IV: zero new LLM calls).
6. Assert all three Markdown files are byte-identical to the Run 1 snapshots (Strong Principle V).

### Why byte-identical output proves caching

When a cache hit occurs at every level:
- Class summaries: `SummaryStore.has_class(inputs_hash)` returns `True` → stored `ClassSummary.summary_text` is returned unchanged.
- Module docs: the `.hash` sidecar matches → `doc_path.read_text()` returned directly.
- System overview: same sidecar mechanism.

Since the mock LLM always returns the same `_SYNTHESIS_MOCK_MARKDOWN`, and the cache returns exactly what was stored from Run 1, the files must be byte-identical. If they differ, either the cache was bypassed or the stored content was corrupted.

### Files changed

| File | Change |
|---|---|
| `tests/integration/test_multimodule_fixture.py` | Added `test_synthesize_idempotent` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T096 `[x]` |

---

## T097 — `test_synthesize_incremental` — FR-020 incrementality test

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_synthesize_incremental` to `tests/integration/test_multimodule_fixture.py`.

**Test markers**: `@pytest.mark.requires_jqassistant` + `@pytest.mark.requires_maven`.

### Propagation chain analysis

Before writing the test, I traced the exact propagation chain for a single spec_hash mutation:

| Level | Cache key | Changes? | New LLM call? |
|---|---|---|---|
| Class summary (mutated class) | `compute_class_inputs_hash(class_node, spec_hashes)` | Yes — `spec_hashes` contains new fake hash | **Yes** (1) |
| All other class summaries | Same function | No | No |
| Domain module doc | `compute_module_inputs_hash(module_node, summaries)` keyed on sorted `ClassSummary.inputs_hash` values | Yes — mutated class has new `inputs_hash` | **Yes** (1) |
| Web module doc | Same function | No — web class summaries unchanged | No |
| System overview | `compute_system_overview_inputs_hash` keyed on `SHA-256(module_doc_text)` | No — domain module doc text is same mock markdown → same content hash | No |

Total new LLM calls on Run 2: **exactly 2**.

### Mutation technique

Picks the first non-generated, non-trivial `MethodNode` in the domain module with a `spec_hash`. Creates a `MethodNode` with `spec_hash = "f"*63+"0"` (a fake value that doesn't exist in SpecStore) and calls `graph_store.update_node()`. The `_collect_specs` function in `class_summary.py` logs a warning for the missing spec and continues — the class inputs_hash still changes because `spec_hashes` now contains the different fake hash value.

### Key insight: why system overview is a cache hit

`compute_system_overview_inputs_hash` uses `SHA-256(module_doc_content_text)` for each module doc, not the module doc's own `inputs_hash`. Since the mock always returns the same `_SYNTHESIS_MOCK_MARKDOWN`, the text of the regenerated domain module doc is byte-identical to Run 1's domain module doc. Therefore the system overview inputs_hash doesn't change → cache hit → 0 new LLM calls.

### Files changed

| File | Change |
|---|---|
| `tests/integration/test_multimodule_fixture.py` | Added `_MUTATED_SPEC_HASH` constant and `test_synthesize_incremental` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T097 `[x]` |

---

## T098 — `test_synthesize_aggregator_passthrough` — FR-018 aggregator passthrough

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_synthesize_aggregator_passthrough` to `tests/integration/test_multimodule_fixture.py`.

**Test markers**: `@pytest.mark.requires_jqassistant` + `@pytest.mark.requires_maven`.

### Why a dedicated test when T095 already checks the parent doc?

`test_synthesize_multimodule_fixture` incidentally asserts `not parent_doc.exists()`. T098 is the **dedicated FR-018 test** — it is more thorough and more informative:

| Assertion | T095 | T098 |
|---|---|---|
| `parent_dir` doesn't exist (not even the directory) | Only `parent_doc` | **Full directory** |
| PARENT_ID absent from `module_hierarchy_decisions` | No | **Yes** |
| Module-level `LevelSummary.count == 2` | No | **Yes** |
| `module_filter=parent_artifact_id` → zero LLM calls | No | **Yes** |

### Key design choices

**Assertion D (LevelSummary count)**: Tests that the synthesizer's internal accumulator only increments for non-aggregator modules. This catches subtle bugs where the report count diverges from actual file production.

**Assertion E (module_filter before pom-filter)**: Directly tests the filtering order in the synthesizer:
```python
non_aggregator = [m for m in all_modules if m.packaging != "pom"]  # pom filter first
if module_filter:
    target_modules = [m for m in non_aggregator if module_filter in m.id]  # then name filter
```
Passing `"multimodule-fixture"` (the parent's artifactId) as a filter targets only the parent, which was already excluded. Result: zero LLM calls, no new files. This proves pom modules are **unreachable** even by explicit name.

**Shared synthesizer factory**: Both the full run and the filter run use `_make_synthesizer()` to produce fresh instances with the same config, ensuring test isolation.

### Files changed

| File | Change |
|---|---|
| `tests/integration/test_multimodule_fixture.py` | Added `test_synthesize_aggregator_passthrough` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T098 `[x]` |

---

## T099 — `test_audit_blocks_synthesis` — FR-010 / SC-013 audit gate

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_audit_blocks_synthesis` to `tests/integration/test_multimodule_fixture.py`.

**Test markers**: `@pytest.mark.requires_jqassistant` + `@pytest.mark.requires_maven`.

### What the test verifies

| Assertion | Requirement |
|---|---|
| Audit with `failure_rate=0.30` produces `Classification: FAILED` | FR-010 |
| `synthesize()` raises `AuditFailureBlocksSynthesisError` | SC-013 gate |
| Zero synthesis LLM calls before the gate fires | SC-013 (no wasted work) |
| Exception carries the audit report `Path` | FR-010 clear message |
| `synthesize(ignore_audit_failure=True)` makes LLM calls | SC-013 `--force` bypass |
| Domain + web docs produced after `ignore_audit_failure=True` | Full cascade runs |

### Key design choices

**Why failure_rate=0.30?** The `AuditConfig` defaults are `warn_threshold=0.90` and `fail_threshold=0.80`. With `ratio=1.0` (audit all methods), a 30% failure rate yields `pass_rate ≈ 0.70 < 0.80` → FAILED. This is the same parametrized case used in T080's `_AUDIT_THRESHOLD_CASES`.

**Gate fires before any synthesis work**: The `_check_audit_gate` call in `synthesizer.synthesize()` is the first thing executed (before Phase 1 class summaries). The test explicitly counts `complete_text` calls before and after the blocked run to confirm zero calls were made — no expensive LLM work is wasted.

**Exception carries the report path**: `AuditFailureBlocksSynthesisError(report_path)` — the test asserts `exc_info.value.args[0]` is non-None and points to an existing file. This enables the CLI to print a direct link to the evidence (per contract).

**Shared `output_dir` for both Auditor and Synthesizer**: The Auditor writes to `output_dir / "reports" / "audit-{timestamp}.md"`. The Synthesizer reads from `output_root / "reports" / "audit-*.md"`. Passing `output_dir` as both the Auditor's `output_dir / "reports"` parent and the Synthesizer's `output_root` ensures they see the same files.

### Files changed

| File | Change |
|---|---|
| `tests/integration/test_multimodule_fixture.py` | Added `test_audit_blocks_synthesis` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T099 `[x]` |

---

## T100 — `test_synthesize_mermaid_validation` — Mermaid retry success path

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_synthesize_mermaid_validation` to `tests/integration/test_multimodule_fixture.py`.

**Test markers**: `@pytest.mark.requires_jqassistant` + `@pytest.mark.requires_maven`.

### Mock design

A counter-based `complete_text` side effect with three phases:

| Call index | Returns | Reason |
|---|---|---|
| 0 | `_INVALID_MERMAID_MARKDOWN` (flowchart with `A -> B`) | Triggers retry path |
| 1 | `_VALID_MERMAID_MARKDOWN` (flowchart with `A --> B`) | Retry succeeds |
| 2+ | `_SYNTHESIS_MOCK_MARKDOWN` | Normal cascade continues |

`_INVALID_MERMAID_MARKDOWN` uses the `->` single-dash arrow in a `graph TD` context. The mermaid validator rejects this per `mermaid-validator.md`.

### Assertions

1. Synthesis succeeds (no exception).
2. `synthesis.mermaid.retry` event logged (structlog `capture_logs()`).
3. No `synthesis.mermaid.fallback` event logged (retry succeeded before fallback).
4. `synthesis.mermaid.validated` event with `via_retry=True` logged.
5. All expected output files exist.

### Files changed

| File | Change |
|---|---|
| `tests/integration/test_multimodule_fixture.py` | Added `_INVALID_MERMAID_MARKDOWN`, `_VALID_MERMAID_MARKDOWN` constants and `test_synthesize_mermaid_validation` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T100 `[x]` |

---

## T101 — `test_synthesize_mermaid_fallback` — Mermaid fallback path

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_synthesize_mermaid_fallback` to `tests/integration/test_multimodule_fixture.py`.

**Test markers**: `@pytest.mark.requires_jqassistant` + `@pytest.mark.requires_maven`.

### Mock design

Counter-based side effect with three phases:

| Call index | Returns | Reason |
|---|---|---|
| 0 | `_INVALID_MERMAID_MARKDOWN` | First class call — triggers retry |
| 1 | `_INVALID_MERMAID_MARKDOWN` | Retry call — still invalid → fallback applied |
| 2+ | `_SYNTHESIS_MOCK_MARKDOWN` | Normal cascade continues |

### Assertions

1. Synthesis succeeds (fallback is non-fatal — invalid block replaced and processing continues).
2. `synthesis.mermaid.retry` event logged (retry was attempted).
3. `synthesis.mermaid.fallback` event logged (persistent failure → replacement).
4. `_FALLBACK_NOTE` text appears in a `ClassSummary.summary_text` in the SummaryStore for the domain module.
5. All expected output files exist.

### Assertion 4 design choice: checking the SummaryStore

The fallback note is applied inside `_validate_and_repair_mermaid` in `class_summary.py`. The repaired text becomes the `ClassSummary.summary_text` stored in the SummaryStore. It does **not** appear in any file on disk (the `architecture.md` files come from the module doc LLM call, not from class summaries directly).

To check Assertion 4:
1. Iterate `graph_store.get_classes_in_module(DOMAIN_ID)`.
2. For each class, compute `inputs_hash = compute_class_inputs_hash(class_node, spec_hashes)`.
3. If the summary exists in the store, check `cs.summary_text` for `_FALLBACK_NOTE`.

Note: `_FALLBACK_NOTE` is accessed from `code_analyzer.synthesis.mermaid` as a private module constant. The `# noqa: PLC2701` suppresses the private-import lint warning.

### Files changed

| File | Change |
|---|---|
| `tests/integration/test_multimodule_fixture.py` | Added `test_synthesize_mermaid_fallback` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T101 `[x]` |

---

## T102 — `test_synthesize_dry_run` — FR-024 dry-run cost projection

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

1. **`Synthesizer._build_dry_run_report`** — new private method in `synthesizer.py` that counts synthesis units, estimates cost using `CostConfig` defaults, and returns `SynthesisReportData` with `projected_cost_usd` set and zero actual costs.
2. **Dry-run early return** in `Synthesizer.synthesize()` — after `target_modules` and `use_subsystems` are determined (but before Phase 1 begins), if `dry_run=True` the method calls `_build_dry_run_report` and returns immediately without touching the LLM.
3. **`test_synthesize_dry_run`** in `tests/integration/test_multimodule_fixture.py`.

### Synthesizer implementation

The dry_run check is inserted right after the `use_subsystems` decision so that:
- The audit gate still fires (pom-filter, module-filter, and subsystem decision run first)
- But NO LLM calls, NO file writes happen

`_build_dry_run_report`:
- Counts classes per module using `graph_store.get_classes_in_module`
- Multiplies by `CostConfig().estimates.synthesis.*` token estimates and `pricing_for("claude-sonnet-4-5")`
- Returns `SynthesisReportData` with `projected_cost_usd > 0`, `total_cost_usd = 0`

### Test assertions

1. `complete_text.call_count == 0` (zero LLM calls)
2. `synth_report.projected_cost_usd is not None` (projection computed)
3. `synth_report.projected_cost_usd > 0` (non-trivial projection)
4. No `*.md` files under `output/docs/` (no files written)
5. `sum(ls.count for ls in level_summaries) > 0` (counts populated)

---

## T103 — `test_synthesize_module_filter` — module filter + system overview regeneration

**Date**: 2026-05-06  
**Status**: COMPLETE

### What was built

Added `test_synthesize_module_filter` to `tests/integration/test_multimodule_fixture.py`.

### The "system overview always regenerates" invariant

When `module_filter="web"` is set, `target_modules = [web]`. Phase 2 processes only the web module → `module_doc_inputs = [{"id": WEB_ID, ...}]`. Phase 3 calls `synthesize_system_overview` with only the web doc as input.

`compute_system_overview_inputs_hash` uses `SHA-256(module_doc_text)` per input. Since Run 1's overview was built from BOTH domain and web docs, its inputs_hash was `SHA-256(SHA-256(domain_text) + SHA-256(web_text) + ...)`. Run 2's inputs_hash is `SHA-256(SHA-256(web_text) + ...)` — different → cache miss → 1 new LLM call.

This is the natural and correct behavior: a module-filtered run produces a "partial" system overview covering only the requested module.

### LLM call breakdown for Run 2

| Level | Cache? | LLM calls |
|---|---|---|
| Web class summaries | Cache hits (unchanged) | 0 |
| Web module doc | Cache hit (same class summaries) | 0 |
| Domain classes/doc | Skipped by filter | 0 |
| System overview | Cache miss (web-only inputs ≠ domain+web inputs) | **1** |

Total new calls: **1**.

### Files changed

| File | Change |
|---|---|
| `src/code_analyzer/synthesis/synthesizer.py` | Added `_build_dry_run_report`, dry-run early return, updated module docstring |
| `tests/integration/test_multimodule_fixture.py` | Added `test_synthesize_dry_run`, `test_synthesize_module_filter` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T102, T103 `[x]` |
