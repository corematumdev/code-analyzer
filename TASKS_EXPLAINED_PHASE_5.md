# Tasks Explained — Phase 5: User Story 3 (Synthesize)

Easy-to-understand explanations of every Phase 5 task.

**Phase goal**: A developer with an enriched graph runs `code-analyzer synthesize`. The tool
emits Markdown to `output/docs/`: per-module `architecture.md` documents, optional per-package
and per-subsystem documents based on adaptive thresholds, and a top-level `system-overview.md`.
Mermaid diagrams validate. Re-running on unchanged inputs makes zero LLM calls.

---

## T083 — Mermaid structural validator

### What is this task about?

The synthesis stage (User Story 3) asks the LLM to write Mermaid diagram code inside the Markdown documents it generates. Mermaid is a text-based diagramming language — you write something like `graph TD\nA --> B` and a renderer draws the boxes and arrows.

The problem is that LLMs frequently make small mistakes in Mermaid syntax — e.g. writing a Java class name like `com.example.OrderService` directly as a node ID (Mermaid rejects dots), or leaving a bracket unclosed. If we let these errors through, the final documentation has broken diagrams.

This task builds a **pure-Python structural validator** for Mermaid blocks. It's intentionally a lightweight heuristic — no Node.js subprocess, no full Mermaid parser. It catches the most common LLM mistakes (≥95% coverage) by checking four structural properties.

### What files were created?

- **`src/code_analyzer/synthesis/__init__.py`** — empty file that tells Python "this directory is a package".  
- **`src/code_analyzer/synthesis/mermaid.py`** — the validator.

### The four checks explained simply

**Check 1 — Does the diagram start with a valid type?**  
Every Mermaid diagram must open with a declaration like `graph TD`, `flowchart LR`, `classDiagram`, `sequenceDiagram`, etc. If the LLM forgot this line or misspelled it, the diagram won't render at all. The validator reads the first non-blank, non-comment line and confirms it's a known type.

**Check 2 — Are brackets balanced?**  
Mermaid node shapes use brackets: `A[box]`, `B(oval)`, `C{diamond}`. If the LLM opens a bracket but never closes it, the diagram is broken. The validator counts opens and closes, ignoring content inside quoted strings (so labels like `"[example]"` don't confuse it). This check only runs for diagram types where brackets mean shapes — it's skipped for `erDiagram` and `sequenceDiagram` because those use `{`, `)` as part of arrow/cardinality notation.

**Check 3 — Are the arrow tokens valid?**  
Different Mermaid diagram types use different arrow syntax. In a `flowchart`, `-->` means "arrow", but `->` (single dash) does not exist — it's a common LLM mistake copying from `sequenceDiagram` where `->` IS valid. The validator knows which arrows are legal for each diagram type and flags unrecognised tokens.

**Check 4 — Do node IDs contain dots?**  
Java fully-qualified names like `com.example.OrderService` contain dots. Mermaid node IDs must not contain dots. LLMs often write:
```
graph TD
  com.example.OrderService --> com.example.Repository
```
This would fail to render. The validator flags these and reminds you to use a short ID with a label instead:
```
graph TD
  OrderSvc["com.example.OrderService"] --> Repo["com.example.Repository"]
```
This check is only applied to `graph`/`flowchart` diagrams — `classDiagram` legitimately uses qualified names.

### Key functions

```python
extract_mermaid_blocks(markdown)  # → list of (start, end, content)
validate_mermaid_block(block)     # → MermaidValidationResult
validate_markdown(markdown)       # → list of (index, result)
replace_block_with_fallback(markdown, block_index, errors)  # → markdown
```

The `replace_block_with_fallback` function is used when the LLM fails validation twice — it replaces the broken diagram with the §11.6 fallback note: *"A diagram was attempted here but generated invalid Mermaid syntax; see logs for details."*

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/__init__.py` | Created (empty package marker) |
| `src/code_analyzer/synthesis/mermaid.py` | Created (validator implementation) |
| `specs/001-mvp-pipeline/tasks.md` | Marked T083 `[x]` |

---

## T084 — Mermaid validator unit tests

### What is this task about?

With a structural validator in place, we need confidence that it catches real errors and doesn't fire on valid input. T084 writes 103 unit tests covering all four checks, edge cases, and a curated corpus of realistic LLM-generated Mermaid samples.

### Test structure

| Area | What's tested |
|------|---------------|
| **Diagram type** (14 tests) | All 11 recognised types pass; misspellings, missing declarations fail; blank and comment lines are correctly skipped |
| **Bracket balance** (11 tests) | All three bracket kinds; string literals exempt; mismatched pairs detected |
| **Flowchart arrows** (13 tests) | All 8 valid flowchart arrows pass; `->` and `->>` (LLM mistakes) fail; pipe labels and text-label edges pass; arrows in comments ignored |
| **classDiagram arrows** (6 tests) | All 6 standard relationship arrow types pass |
| **sequenceDiagram arrows** (6 tests) | All 5 sequence arrows pass; `->` is correctly valid in sequence context (unlike flowchart) |
| **Node identifiers** (8 tests) | Valid alphanumeric/underscore IDs pass; FQN with dots fails; same FQN reported once; FQN inside `[label]` is exempt; check skipped for classDiagram |
| **Edge cases** (5 tests) | Empty block, whitespace-only, comment-only, single-line, 1000-node block |
| **extract_mermaid_blocks** (8 tests) | Zero/one/many blocks; other code fences ignored; unclosed fence raises `ValueError`; offsets allow round-trip reconstruction |
| **validate_markdown** (5 tests) | No blocks, single valid/invalid, multiple blocks with correct 0-based indices |
| **replace_block_with_fallback** (7 tests) | Single block replaced; only the indexed block replaced when multiple exist; verbatim §11.6 text |
| **Real-world corpus** (12 tests) | 12 hand-crafted samples representative of real LLM output (class hierarchy, ER diagram, sequence with alt blocks, flowchart with labels, gantt, state diagram, etc.) |

### Bugs found during T084

Writing the tests immediately revealed three bugs in the implementation:

1. `erDiagram` with `||--o{` notation caused a false "unbalanced `{`" error → Fixed by restricting bracket checking to diagram types where `{}` means shapes.
2. `sequenceDiagram` with `--)` async arrow caused a false "unbalanced `)`" error → Same fix.
3. Arrow `->` in flowchart was not detected (the regex required ≥2 shaft chars) → Fixed by updating the regex to accept 1-char shafts when followed by explicit head chars.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_mermaid.py` | Created (103 tests) |
| `src/code_analyzer/synthesis/mermaid.py` | Fixed 3 bugs found during testing |
| `specs/001-mvp-pipeline/tasks.md` | Marked T084 `[x]` |

---

## T085 — Synthesis prompt builder

### What is this task about?

The synthesis stage calls the LLM at five different levels: class, package, module, subsystem, and system overview. Each level needs a carefully written prompt that tells the LLM what to produce, what data to use, and how to handle confidence.

This task implements `src/code_analyzer/synthesis/prompt_builder.py` — a module with one builder function per level. Each function assembles the `(system_prompt, user_prompt)` pair that gets sent to Claude.

### Why are there two prompts (system and user)?

The Anthropic API takes a `system` prompt (background instructions for the model — who it is, what its job is, what rules to follow) and a `user` prompt (the specific data for this particular request). Separating them keeps the instructions stable and the data variable.

### The five levels and what each prompt does

**Level 1 — Class (`build_class_prompt`)**  
The LLM receives the class's fully-qualified name, its Spring stereotype (controller, service, etc.), its annotations, inheritance, and a JSON representation of all its enriched method specs (including confidence per field). It produces a Markdown summary with a narrative section, a list of public methods, and a list of dependencies.

**Level 2 — Package (`build_package_prompt`)**  
Used only for large modules (>30 classes). The LLM receives all class summaries in the package and produces a package-level Markdown summary explaining what the package collectively does.

**Level 3 — Module (`build_module_prompt`)**  
The most detailed prompt. The LLM receives class or package summaries, the list of inter-module dependencies (which other Maven modules this one depends on, and why), a list of cross-module method calls, and a list of REST endpoints. It produces a full `architecture.md` document including a Mermaid class-relationship diagram.

**Level 4 — Subsystem (`build_subsystem_prompt`)**  
Used only for large repos (>10 modules). The LLM receives the full module documents for all modules in a cluster and produces a subsystem-level Markdown summary plus a Mermaid dependency diagram.

**Level 5 — System overview (`build_system_overview_prompt`)**  
The top-level prompt. The LLM receives either all module documents (small repo) or all subsystem summaries (large repo), plus the full inter-module dependency graph. It produces `system-overview.md` with a purpose section, a list of subsystems/modules, a Mermaid architecture diagram, key patterns, and central modules.

### What is the confidence rubric?

Every synthesis prompt that produces narrative text includes a confidence rubric that tells the LLM how to handle the graded confidence values it receives:

- **HIGH confidence** → state as fact  
- **MEDIUM confidence** → hedge ("appears to", "based on the source")  
- **LOW confidence** → omit or note uncertainty ("the source is unclear about…")

This directly implements `data-model.md §7` and ensures the generated documentation is calibrated — it doesn't overstate what the code analysis actually knows.

### Versioning

Each level has a constant like `PROMPT_VERSION_SYNTHESIS_CLASS_V1 = "synthesis-class-v1.0"`. When a future change to the prompt template changes what gets generated, bumping this version means the `--force` flag knows which cached summaries are stale.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/synthesis/prompt_builder.py` | Created |
| `specs/001-mvp-pipeline/tasks.md` | Marked T085 `[x]` |

---

## T086 — Synthesis prompt builder unit tests

### What is this task about?

T086 writes 91 unit tests for the five builder functions from T085. The tests verify that:
1. Each prompt contains the expected structural sections
2. Only entities that appear in the inputs are referenced (no hallucinated FQNs)
3. The confidence rubric instruction appears in system prompts where required
4. Empty inputs produce placeholder text (not blank sections)
5. Multiple-input cases are handled correctly

### Test structure

| Class | What's covered |
|-------|----------------|
| `TestPromptVersionConstants` | All 5 constants have the right prefixes; no two are identical |
| `TestBuildClassPrompt` | FQN, stereotype, annotations, extends, implements, spec fields (purpose, business logic, flags), confidence values, multiple specs, empty specs |
| `TestBuildPackagePrompt` | Package FQN, module coordinate, class summary content and confidence, multiple summaries, empty placeholder |
| `TestBuildModulePrompt` | Module coordinate, packaging, relative path; all four data inputs (summaries, depends-on, cross-calls, endpoints); Mermaid fence in output template; package summaries accepted in place of class summaries |
| `TestBuildSubsystemPrompt` | Subsystem ID, module coordinates, module doc content, inter-subsystem deps, Mermaid mention in output |
| `TestBuildSystemOverviewPrompt` | Module vs subsystem label (`using_subsystems`), confidence values, dep graph, all required output sections |
| `TestConfidenceRubricPresence` | Cross-cutting: HIGH/MEDIUM/LOW appear in every system prompt that the build prompt says should include the rubric |

### Bug found during T086

The `_spec_to_dict` helper in `prompt_builder.py` was trying to JSON-serialize `InputDescription`, `OutputDescription`, and `ExceptionDescription` — these are Pydantic models stored inside `GradedField.value`. Python's `json.dumps` doesn't know how to serialize Pydantic models. The fix: check if the value is a Pydantic `BaseModel` and call `.model_dump()` on it first to convert it to a plain dict.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_prompt_builder_synthesis.py` | Created (91 tests) |
| `src/code_analyzer/synthesis/prompt_builder.py` | Fixed `_spec_to_dict` Pydantic serialisation |
| `specs/001-mvp-pipeline/tasks.md` | Marked T086 `[x]` |

---

## T087 — Class Summary Synthesis

**Status**: ✅ Complete  
**File**: `src/code_analyzer/synthesis/class_summary.py`

### What does T087 do?

T087 is the first real "thinking" step of synthesis — it takes a single Java class and produces a Markdown narrative summary of what that class does and why it exists.

It's the bottom of the synthesis pyramid: each class gets summarized first, and those summaries later feed the package → module → system overview chain.

### The big picture

After the enrichment stage (User Story 2), we have structured specs for every important method: what it takes in, what it returns, what its purpose is, and how confident the LLM was. T087 takes all those method-level specs for one class and asks Claude: *"Given everything we know about each method in this class, summarize what the whole class does."*

### Step by step

**1. Collect the method specs for this class**

The function queries the graph store for all methods belonging to the class, then checks which ones have been enriched (have a `spec_hash`). It loads those `MethodSpec` objects from the spec store. Unenriched methods (generated boilerplate, trivial getters) are ignored.

**2. Compute the inputs_hash (cache key)**

Before calling the LLM, the function computes a SHA-256 fingerprint that uniquely identifies *all the inputs* that will go into this class's summary:
- The sorted list of method `spec_hash` values (captures method source + semantics)
- The class FQN, stereotype, annotations, superclass, and implemented interfaces

If any of these change (e.g. a method is re-enriched after a source change), the fingerprint changes and the summary is regenerated. If nothing changed, the old summary is reused.

**3. Cache check**

If the `inputs_hash` already exists in the `SummaryStore`, return the stored `ClassSummary` immediately — zero LLM calls. This is how the system achieves idempotent, incremental synthesis (FR-019, FR-020).

**4. LLM call**

On a cache miss, call `build_class_prompt(class_node, specs)` to assemble the system and user prompts (built in T085), then call `llm_client.complete_text(...)`. The model returns Markdown prose describing the class.

**5. Mermaid validation and repair**

The LLM's response may include a Mermaid architecture diagram. The validator (T083/T084) checks every diagram block:
- If all blocks are valid: proceed.
- If any block is invalid: append the error details to the user prompt and retry once.
- If still invalid after retry: replace each invalid block with a `<!-- Mermaid diagram omitted: ... -->` fallback note.

**6. Confidence rollup**

For each method spec, the function rolls up all its GradedField confidences (purpose, inputs, outputs, side effects, exceptions, business logic summary) into one per-spec confidence value. Then all per-spec values are rolled up to one class-level `FieldConfidence`. Classes with no enriched methods default to `LOW`.

**7. Build and store the ClassSummary**

The `ClassSummary` Pydantic model is assembled with:
- `summary_text`: the LLM-generated Markdown
- `public_methods`: FQNs of non-trivial public methods (from the graph)
- `dependencies`: superclass + interfaces + classes whose methods are called (from the graph)
- `confidence`: rolled-up value
- `inputs_hash`: the cache key
- `model`, `prompt_version`, `generated_at`: provenance metadata

The summary is stored via `summary_store.put_class(inputs_hash, summary)`.

### Analogy

Imagine you have a folder of detailed police reports (method specs), each describing one incident. T087 is like hiring an analyst who reads all those reports for a single precinct (class) and writes a one-page executive summary: what kind of incidents happen here, who's involved, and how confident we are in the picture. If none of the reports in the folder changed since last time, the analyst says "same as before" without re-reading anything.

---

## T088 — Package Summary Synthesis

**Status**: ✅ Complete  
**File**: `src/code_analyzer/synthesis/package_summary.py`

### What does T088 do?

T088 is the second rung of the synthesis pyramid. It takes all the class summaries for a single Java package and combines them into one cohesive "package summary" — a narrative describing what the package as a whole is responsible for.

This step only runs for modules that are *large* (more than 30 classes by default). For smaller modules the synthesizer skips straight from class summaries to the module document.

### How is it different from T087?

The shape is identical — the same seven-step pipeline — but the inputs and outputs change:

| | T087 — Class summary | T088 — Package summary |
|---|---|---|
| Input nodes | `ClassNode` + method specs | `PackageNode` + class summaries |
| Cache key | hash of spec_hashes + class identity | hash of class summary hashes + package identity |
| LLM prompt builder | `build_class_prompt` | `build_package_prompt` |
| Output model | `ClassSummary` | `PackageSummary` |
| Confidence rollup | per-GradedField → per-spec → class | per-ClassSummary confidence → package |

### The inputs_hash for a package

The cache key for a package summary is a SHA-256 of:
1. Sorted `inputs_hash` values of every class summary in the package
2. The package FQN
3. The owning module's Maven coordinate (artifact)

This means if *any* class summary in the package changes (because a method was re-enriched after a source edit), the package's hash changes and its summary is regenerated. All unchanged packages remain cached.

### Analogy

Using the police precinct analogy from T087: if T087 writes one-page summaries for each precinct (class), then T088 is the borough commander writing a district report (package summary) by reading all the precinct summaries for that district.

---

## T089 — Module Document Synthesis

**Status**: ✅ Complete  
**File**: `src/code_analyzer/synthesis/module_doc.py`

### What does T089 do?

T089 produces the most important output of the entire synthesis cascade: a per-module `architecture.md` file. This is the document a developer (or another LLM) reads to understand what a Maven module does, what its components are, how it connects to other modules, and what REST endpoints it exposes.

Unlike class and package summaries (which are stored as structured JSON), a module document is written directly as a Markdown file to `output/docs/modules/<module-coordinate>/architecture.md`.

### What's different from T087 and T088?

Three important differences:

**1. Richer grounding inputs**

The LLM doesn't just get summaries — it also gets three sets of structural data extracted from the graph:
- **`depends_on`**: which other modules this module depends on (from DEPENDS_ON edges)
- **`cross_module_calls`**: specific method-to-method calls that cross module boundaries (from INVOKES edges)
- **`rest_endpoints`**: HTTP endpoints declared in controller classes (from `request_mapping` fields on methods)

**2. Filesystem cache, not SummaryStore**

Class and package summaries are stored as structured JSON in the `SummaryStore`. Module documents don't have a matching Pydantic model, so the cache uses a simpler trick: a `.hash` sidecar file sits next to the `.md` file:
```
output/docs/modules/com.example--my-service--1.0/
├── architecture.md       ← the generated document
└── architecture.hash     ← the inputs_hash of the last successful run
```
If both files exist and the hash matches, the cached `.md` is returned immediately.

**3. Dual input mode (collapsed vs. package-level)**

Depending on whether the module is large (>30 classes), the LLM receives either class summaries directly ("collapsed mode") or package summaries ("package-level mode"). The `synthesize_module` function accepts both, and the `level_used` field in the completion log records which path was taken.

### Safe-encoded coordinate

Module IDs look like `com.example:my-service:1.0`. Colons are illegal in most filesystem paths, so the output directory name replaces each `:` with `--`:
```
com.example:my-service:1.0  →  output/docs/modules/com.example--my-service--1.0/
```

### Analogy

Continuing our police hierarchy analogy: T087 is a precinct summary (class), T088 is a district report (package), and T089 is the full city precinct map (module document) — showing all the districts, how they connect, what "public-facing police stations" (REST endpoints) exist, and how officers in this city interact with officers in neighboring cities (cross-module calls).

---

## T090 — Subsystem Summary Synthesis

**Status**: ✅ Complete  
**File**: `src/code_analyzer/synthesis/subsystem_summary.py`

### What does T090 do?

T090 is the optional fourth rung of the synthesis pyramid — it only activates for large projects with more than 10 modules. When a project is that big, the system overview would be too overwhelming if it tried to read all module documents at once. Instead, the synthesizer groups related modules into *subsystems* by their Maven coordinate prefix, summarizes each subsystem, and passes those summaries (rather than raw module docs) to the system overview.

### How subsystems are formed

Subsystems are created by the synthesizer orchestrator (not T090) using a naming-prefix heuristic: modules with coordinates sharing a common prefix get grouped. T090 just receives the already-formed group and generates its summary.

### What's the same as T087–T089?

The same seven-step pipeline:
1. Compute `inputs_hash` → cache check → return cached result if hit
2. Build LLM prompt → call LLM → validate/retry/fix Mermaid
3. Build structured output model → store → write to disk

### What's different?

**Inputs are module docs (text), not structured summary models**

Unlike class and package summaries which carry their own `inputs_hash` fields, module documents are plain Markdown strings. So the `inputs_hash` for a subsystem hashes each module doc's *content* individually, sorts those hashes, and feeds them into a final SHA-256. Any edit to any module's architecture.md propagates invalidation upward.

**Dual output: both SummaryStore and filesystem**

T090 writes two things on a cache miss:
1. A `SubsystemSummary` Pydantic model into `SummaryStore` (for the system overview prompt to read back later)
2. A Markdown file to `output/docs/subsystems/<subsystem_id>.md` (for human reading)

T089 (module docs) only wrote to disk, using a sidecar `.hash` file for caching. T090 uses `SummaryStore` as the cache gate (more robust) AND writes to disk.

**Confidence is optional**

Module docs don't carry a structured confidence score. The `module_confidences` parameter is optional — if the orchestrator has confidence values (from ClassSummary/PackageSummary propagation), they're rolled up. Otherwise the subsystem defaults to `MEDIUM`.

### Analogy

In our police hierarchy: T087=precinct, T088=district, T089=city precinct map (module doc). T090 is the regional commissioner's report — one per region (subsystem), summarising several city maps. Regions only exist in large countries (projects with >10 modules). Small countries (projects) skip straight from city maps to the national overview (system overview).

---

## T091 — System Overview Synthesis

**Status**: ✅ Complete  
**File**: `src/code_analyzer/synthesis/system_overview.py`

### What does T091 do?

T091 is the apex of the synthesis pyramid. It produces a single `system-overview.md` that describes the entire codebase — its purpose, its major subsystems or modules, its architectural patterns, and which modules are most central.

There is exactly one system overview per project and exactly one LLM call for it per run (assuming the inputs changed).

### What goes in?

Two paths, depending on project size:

| Scenario | `using_subsystems` | `inputs` passed |
|---|---|---|
| Small project (≤10 modules) | `False` | One dict per module doc: `{"id": coord, "confidence": ..., "content": architecture_md_text}` |
| Large project (>10 modules) | `True` | One dict per subsystem: `{"id": subsystem_id, "confidence": ..., "content": subsystem_md_text}` |

The prompt builder (T085) already handles the labelling difference ("Module documents" vs "Subsystem summaries") based on the `using_subsystems` flag.

### How caching works

Same sidecar pattern as module docs (T089):
```
output/docs/
├── system-overview.md      ← the generated document
└── system-overview.hash    ← the inputs_hash of the last successful run
```
If both exist and match, the cached document is returned — zero LLM calls. There's no `SummaryStore` namespace for the overview because it's a one-of-a-kind document, not a typed collection.

### The `using_subsystems` flag is part of the cache key

Why? Because when `using_subsystems` flips from `False` to `True` (project grows past 10 modules between runs), the *entire structure* of the inputs changes — from per-module docs to per-subsystem summaries. Even if the content hashes happened to match by coincidence, the LLM received a fundamentally different input structure last time, so the old document is invalid. Including the flag in the hash forces regeneration.

### Analogy

Completing the police hierarchy: T087=precinct, T088=district, T089=city map, T090=regional report. T091 is the **national annual report** — one document that describes the entire country: what it does, how its regions are organised, and which cities are most critical to the whole system.

---

## T092a — Core Synthesizer Orchestrator

**Status**: ✅ Complete  
**File**: `src/code_analyzer/synthesis/synthesizer.py`

### What does T092a do?

T092a is the "conductor" of the synthesis stage. All the individual synthesis functions built in T087–T091 are workers that do one job each (summarize one class, document one module, etc.). T092a is the manager that decides what to do, in what order, and coordinates all the workers.

The result is a `Synthesizer` class with one public method: `synthesize()`.

### The three phases

**Phase 1 — Class summaries** (T087)

For every non-aggregator module (skipping root POM parents), and for every class within each module, call `synthesize_class`. Each call is cache-first — if the class hasn't changed since the last run, no LLM call is made.

**Phase 2 — Module documents** (T089, collapsed mode)

For each module, take its collected class summaries and call `synthesize_module`. This writes `output/docs/modules/<coord>/architecture.md`. In T092a, all modules use "collapsed mode" — class summaries go directly to the module doc without an intermediate package-summary layer.

**Phase 3 — System overview** (T091)

Collects all module doc texts into a list of `{"id", "confidence", "content"}` dicts, collects all DEPENDS_ON edges between modules, and calls `synthesize_system_overview`. This writes `output/docs/system-overview.md`.

### What's deferred

T092a is deliberately minimal:
- **No audit gate**: T092b will add the "block synthesis if audit failed" check
- **No adaptive hierarchy**: T092b will add the 30-class threshold for package-level synthesis and the 10-module threshold for subsystem synthesis
- **No cost guardrail**: T092c will add the `--max-cost` budget enforcement
- **No `--dry-run`**: T092c will add cost projection without LLM calls
- **No `--force`**: T092b will add forcing re-generation of cached results

### What `module_filter` does right now

If `--module web` is passed, only modules whose ID contains `"web"` are synthesized. The system overview still runs but gets fewer inputs.

### The `output_root` gap

The contract's constructor signature didn't include `output_root`, but the sub-functions that write files need it. T092a adds it as an optional keyword argument defaulting to `Path("output")`. The CLI (T094) will pass the user's `--output-dir` value here.

### Analogy

If T087–T091 are specialists (precinct analysts, borough commanders, city planners), T092a is the government that decides: "today we process these 3 cities, produce all their reports, then produce the national summary". It doesn't do the work itself — it organises and delegates.

---

## T092b — Synthesizer Extensions: Audit Gate, Adaptive Hierarchy, Subsystem Clustering

**Status**: ✅ Complete  
**File**: `src/code_analyzer/synthesis/synthesizer.py` (extended in-place)

### What does T092b add?

Three separate capabilities, all layered on top of the T092a skeleton.

### 1. Audit-failure gate

Before the synthesizer touches a single class, it checks: *"did the last audit run pass?"*

It finds the most recent `output/reports/audit-*.md` file, parses the `Classification` row from its summary table, and if the answer is `FAILED`, it raises `AuditFailureBlocksSynthesisError` with a message pointing to the report. The user must either fix the enrichment quality issues (re-run enrich + audit until it passes) or explicitly pass `--force` (`ignore_audit_failure=True`) to override.

If no audit report exists (first-time run, or auditing was skipped), the gate silently passes.

### 2. Adaptive hierarchy

**Per-module (30-class threshold)**

For each module the synthesizer checks how many classes it contains. If more than 30 (configurable), the module is "large" and gets an intermediate package-summary layer:

```
Large module (>30 classes):
  class summaries → package summaries → module doc

Small module (≤30 classes, "collapsed"):
  class summaries → module doc  (no package summaries)
```

This prevents enormous module-level prompts when a single module has dozens of classes. Each package in a large module gets its own `synthesize_package` call.

**Repo-wide (10-module threshold)**

If the total number of non-aggregator modules exceeds 10, the subsystem layer activates for the *entire repository*:

```
>10 modules: class summaries → module docs → subsystem summaries → system overview
≤10 modules: class summaries → module docs → system overview
```

### 3. Subsystem clustering

When the subsystem layer is active, the synthesizer groups modules using the naming-prefix heuristic from research.md §7:

1. Manual overrides in config.toml take priority (`[synthesis.subsystem_overrides]`)
2. Split each Maven `artifactId` by `-`, take the first segment as the candidate prefix
3. Modules sharing a prefix → one subsystem named after the prefix
4. Isolated modules (unique prefix):
   - If 3+ isolated modules exist → all go into a `miscellaneous` subsystem
   - If fewer than 3 → each gets its own single-module "subsystem"

Example: `billing-tax`, `billing-invoice`, `payment-gateway`, `auth-service`:
- `billing` prefix: 2 modules → `billing` subsystem
- `payment` prefix: 1 module → own `payment` subsystem
- `auth` prefix: 1 module → own `auth` subsystem
- (only 2 isolated, so no `miscellaneous` grouping here)

### The complete cascade for a large project

```
Phase 1: class summaries (for all classes in all target modules)
Phase 1.5: package summaries (for large modules only)
Phase 2: module documents (collapsed or package-level per module)
Phase 2.5: subsystem summaries (if >10 modules)
Phase 3: system overview (from subsystem summaries or module docs)
```

---

## T092c — Reference-lint pass + cost guardrail

### The problem in plain English

After T092b we have a working synthesis cascade that can generate class, package, module, subsystem and system-overview documents. Two gaps remain:

1. **How do we stop the synthesis from spending too much money?** If Claude costs $0.02 per call and there are 1 000 classes, that could be $20 — or more for large code bases. We need a "budget fuse".

2. **How do we know if the generated docs reference names that don't actually exist in the code?** The LLM might hallucinate a class name like `com.example.MissingService`. If that name looks like a real Java FQN but isn't in our graph, we should flag it.

### Cost guardrail — the budget fuse

**Design choice**: A thin *proxy* object wraps the real LLM client.

```
synthesize() creates:
  effective_llm = _BudgetTrackingLLMProxy(real_client, cost_tracker, max_cost, ...)
```

Every time a sub-function calls `effective_llm.complete_text(...)`, the proxy:
1. Calls the real LLM and gets the response.
2. Reports the cost to `cost_tracker.add_call(metadata)` — so the tracker always reflects real usage.
3. Checks `cost_tracker.total_usd() > max_cost`. If yes → raises `SynthesisBudgetExceededError`.

**Why a proxy and not a pre-phase check?**  
The cost tracker is only updated when `add_call(metadata)` is called. The sub-functions (`synthesize_class`, `synthesize_module`, etc.) call the LLM client internally and don't call `add_call` themselves — so the tracker stays at $0 unless intercepted. The proxy is the natural interception point.

**What happens on budget breach?**  
`SynthesisBudgetExceededError` is raised immediately after the call that pushed the total over budget. All Markdown files written to disk so far are preserved — a partial run is better than no run. The exception carries a `partial_report` snapshot so the CLI can write a report of what was completed.

### FR-016 reference-lint

**What is a FQN-shaped string?**  
A *fully-qualified name* (FQN) like `com.example.service.UserService` or `org.springframework.data.jpa.repository.JpaRepository`. They look like: lowercase segment, then two or more dot-separated segments, each starting with a letter.

Regex: `r"\b[a-z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_$]*){2,}\b"`

**The lint process**  
After each Markdown document is generated (module docs, subsystem docs, system overview):
1. Extract all FQN-shaped strings from the text using the regex.
2. For each unique candidate, call `graph_store.get_node(fqn)`.
3. If `KeyError` → the name is *not* in our code graph → log a `synthesis.reference_lint.warning` with the FQN and context.
4. Accumulate a total count → stored in `SynthesisReportData.reference_lint_count`.

**This doesn't block synthesis** — it's a post-processing quality check. A high `reference_lint_count` signals that the LLM invented names, which helps reviewers focus their attention.

### New types

- `SynthesisBudgetExceededError` — like the enricher's `BudgetExceededError` but carries `SynthesisReportData` instead of `EnrichmentReportData`.
- `_BudgetTrackingLLMProxy` — internal proxy class, not part of the public API.

### What stays the same

- Sub-functions T087–T091 are unchanged (no signature changes).
- All previously passing tests still pass (849 passed, 94 skipped).

---

## T093 — `synthesis/writer.py` — Filesystem output helpers

### The problem in plain English

Before T093, every module that needed to write a file to disk had its own copy of the same three lines:

```python
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(content, encoding="utf-8")
hash_path.write_text(hash_value, encoding="utf-8")
```

This is copy-paste code spread across three files. Worse, there's a subtle bug lurking in it.

### The subtle bug: partial writes

Imagine the synthesis process is writing a 50 KB Markdown file and the computer crashes or the process is killed right in the middle. The file now exists on disk but it's only half-written — it's corrupt.

On the next run, the cache check looks like this:
1. Does the `.hash` sidecar file exist? ✓ (it was written cleanly in the previous run)
2. Does the hash match? ✓ (the hash was computed from the original full content)

So the cache says "hit!" and returns the corrupt, half-written file as if it were valid output. The user gets bad documentation with no error.

### The fix: atomic writes

An **atomic write** means: either the file is fully written, or it doesn't change at all. There is no in-between.

The technique:
1. Write the content to a **temporary** file (`architecture.md.tmp`)
2. Call `os.replace(tmp_file, final_file)` — this is a single OS operation that is guaranteed to be atomic on Unix/Linux/macOS

```
architecture.md        (old version, still intact)
architecture.md.tmp    (new version being written)

  → os.replace() →

architecture.md        (new version, fully written)
```

If the process crashes during step 1, the `.tmp` file is incomplete but the original `architecture.md` is untouched. The sidecar still matches the old content → cache miss → safe regeneration.

### The sidecar write order matters

`write_markdown_with_hash` always writes the **Markdown first**, then the **hash sidecar**. Why? Because if a crash occurs between the two writes:

- Markdown is written ✓
- Hash sidecar is absent ✗

On the next run → cache miss (sidecar is missing) → regeneration. Safe.

If it were the other way around (sidecar first, Markdown second) and a crash happened after the sidecar but before the Markdown → cache says "hit" but returns an empty file. Bad.

### What `safe_coordinate` does

Maven module IDs look like `com.example:my-module`. The `:` character is not allowed in directory names on Windows and causes problems in shell scripts. `safe_coordinate` replaces `:` with `--`:

```
com.example:my-module  →  com.example--my-module
```

This was already implemented as a private function `_safe_coordinate` in `module_doc.py`. T093 promotes it to a public function in `writer.py` so all synthesis modules use the same rule.

### Summary of public functions

| Function | What it does |
|---|---|
| `safe_coordinate(id)` | `com.example:mod` → `com.example--mod` |
| `ensure_dir(path)` | Creates the directory (and parents) if missing |
| `write_markdown_atomic(path, content)` | Atomic write via temp-file + rename |
| `write_markdown_with_hash(doc, hash, content, value)` | Writes both files atomically, doc first |

---

## T094 — `cli/synthesize_cmd.py` — The `synthesize` command

### What this task does in plain English

After T083–T093 built all the synthesis machinery (class summaries, module docs, the orchestrator, the writer), T094 is the step that makes it usable from the terminal. It creates the `code-analyzer synthesize` command — the front door to everything built in T083–T093.

### How it fits into the overall pipeline

```
code-analyzer scan        → builds the graph
code-analyzer enrich      → adds MethodSpecs to each method node
code-analyzer audit       → checks the quality of those specs
code-analyzer synthesize  ← THIS TASK
                          → writes Markdown docs under output/docs/
```

### The four flags

**`--max-cost 1.50`**  
"Don't spend more than $1.50 total. If you hit the limit, stop cleanly and keep what was written so far."

**`--dry-run`**  
"Count how many summaries would be generated and estimate cost — but don't actually call Claude."

**`--module com.example:service`**  
"Only synthesize the modules whose name contains this substring. Useful for testing on one module before running the whole project."

**`--force`**  
Does two things at once:
1. Ignores the cache — regenerates everything even if it was already done (useful after changing prompt templates).
2. Overrides an audit-failure block — if the last audit classified the specs as FAILED, `--force` lets synthesis run anyway.

### The four exit codes

This is why exit codes matter — other tools (scripts, CI pipelines, the future `run-all` command) need to know *why* the process stopped:

| Exit code | What happened | What to do |
|---|---|---|
| 0 | Everything worked | Nothing |
| 1 | Something unexpected broke (network, auth, bug) | Check logs, fix and re-run |
| 2 | Hit the cost limit mid-way | Partial docs on disk; re-run with higher `--max-cost` |
| 4 | Audit said specs are too low-quality | Run `audit` to see what failed; use `--force` to override |

Exit code 2 and 4 are very different from 1 — they're *expected* situations, not crashes. The different codes let automated pipelines respond differently (e.g. "retry with higher budget" vs "alert a human").

### What happens when it runs successfully

1. Loads config from `config.toml`
2. Opens the graph store (JGF or Neo4j, based on `output/.backend`)
3. Instantiates `SpecStore`, `SummaryStore`, `LLMClient`, `CostTracker`
4. Calls `Synthesizer.synthesize(...)` which drives T087–T092c
5. Writes a `synthesis-<timestamp>.md` report to `output/reports/`
6. Prints a one-line summary: `Synthesis complete — 42 synthesis unit(s) across 3 level(s). Cost: $0.1234`
7. If any FQN-shaped references in the docs couldn't be verified, prints a warning to stderr
8. Exits with code 0

---

## T095 — `test_synthesize_multimodule_fixture` — Synthesis integration test

### What this task does in plain English

After implementing all the synthesis machinery (T083–T094), T095 is the **integration test** that proves the entire synthesis pipeline works end-to-end on the real fixture project — without calling the actual Claude API.

### How it works

**The three-step pipeline under test:**

```
1. SCAN   multimodule-fixture/ → JGF graph + SourceStore (real Maven/jQAssistant)
2. ENRICH graph with mocked MethodSpecs            (mocked_llm_enrichment)
3. SYNTHESIZE class → module → overview docs       (mocked_llm_synthesis)
```

The mock LLM for synthesis (`mocked_llm_synthesis`) returns a simple, predictable Markdown template every time it's called. This lets us assert on the exact output without variation.

### The mock output is carefully designed

The `_SYNTHESIS_MOCK_MARKDOWN` template:

1. Has the four expected section headings (`## Overview`, `## Architecture`, `## Key Components`, `## Dependencies`) — so heading assertions pass.
2. References only FQNs that actually exist in the fixture graph (`com.example.domain.Greeting`, `com.example.web.GreetingController`, etc.) — so the reference-lint pass finds zero unresolved FQNs.
3. Contains no Mermaid diagrams — so the Mermaid validator passes without requesting a retry call.

### What the test asserts (9 things)

**Files on disk:**
- `output/docs/system-overview.md` exists (Phase 3 ran)
- `output/docs/modules/com.example--domain--1.0.0/architecture.md` exists (domain synthesized)
- `output/docs/modules/com.example--web--1.0.0/architecture.md` exists (web synthesized)
- No `output/docs/modules/com.example--multimodule-fixture--1.0.0/` directory (parent is `pom` packaging → skipped)
- No files in `output/docs/subsystems/` (only 2 modules < threshold of 10)

**Report data:**
- `synth_report.subsystem_level_active == False` (confirmed 2 modules < threshold)
- `synth_report.reference_lint_count == 0` (all FQN references resolved)

**Content:**
- Every generated document contains `## Overview`, `## Architecture`, `## Key Components`, `## Dependencies`

**Pipeline ran:**
- The mock was called at least once (confirming the LLM proxy is wired correctly)

### Why it auto-skips in CI

The test is marked `@pytest.mark.requires_jqassistant` and `@pytest.mark.requires_maven`. The conftest auto-skips tests with these markers when those tools aren't on PATH. In the sandbox/CI environment they're not installed, so the test is skipped (counted in the "94 skipped" → "95 skipped" change). When you run locally with Maven and jQAssistant installed, it runs for real.

---

## T096 — `test_synthesize_idempotent` — FR-019 idempotency test

### The problem this test verifies

Running synthesis twice on the same unchanged code should **not** call Claude twice. This is fundamental to the tool being usable — if re-running synthesis always costs money, users will be afraid to run it more than once.

This property is called **idempotency**: running the same operation twice produces the same result as running it once, and the second run does no extra work.

### What "no extra work" means here

"No extra work" has two specific meanings for synthesis:

1. **Zero new LLM calls** — the mock's `complete_text.call_count` must not increase on Run 2. Every synthesis unit at every level (class summaries, module docs, system overview) must find its result in cache.

2. **Byte-identical Markdown output** — the files on disk after Run 2 must be exactly the same bytes as after Run 1. Not just "similar" — character for character identical.

### How the test works

```
Run 1:  synthesize()  →  N LLM calls  →  files written to disk
                                                ↓
                                     snapshot file contents

Run 2:  synthesize()  →  0 new LLM calls (all cache hits)
                                                ↓
                                     compare files to snapshot

Assertions:
  call_count after run 2  ==  call_count after run 1  (zero new calls)
  system-overview.md content  ==  run 1 snapshot
  domain architecture.md      ==  run 1 snapshot
  web architecture.md         ==  run 1 snapshot
```

### Why byte-identical matters (not just "similar")

If the files were just similar, it could mean the LLM was called but happened to return the same text, OR that the cache was bypassed but reproduced the same output by coincidence. Byte-identical output combined with zero new LLM calls is the only way to prove the cache was the source.

### Connection to Hard Gate IV and Strong Principle V

| Rule | What it requires | What this test checks |
|---|---|---|
| Hard Gate IV (Content Addressing) | `spec_hash = SHA-256(source_bytes)`; re-runs must never make redundant LLM calls | `complete_text` call count doesn't increase |
| Strong Principle V (Reproducibility) | Same inputs always produce same output | Markdown files byte-identical after two runs |

---

## T097 — `test_synthesize_incremental` — FR-020 incrementality test

### What "incremental" means here

After T096 proved that a second run with **zero changes** makes zero LLM calls (idempotency), T097 proves the opposite boundary: when **one thing changes**, exactly the right set of documents is regenerated — not everything, and not nothing.

This is called **incremental synthesis**. It's what makes the tool fast on large codebases: if you change one Java method, you pay for regenerating only the documents that depend on it, not the whole project.

### How the test simulates a change

We don't want to actually modify source code and re-run Maven + jQAssistant (too slow). Instead, we simulate what a real source change would produce in the graph:

After enrichment, every method node has a `spec_hash` (a pointer to its spec in the SpecStore). When source changes, the new spec has a different hash. So we:

1. Find a method in the domain module
2. Change its `spec_hash` to a fake value (`"fff...f0"`)
3. Run synthesis again

This is exactly the state the graph would be in after re-scan + re-enrich of a changed method.

### The propagation chain — step by step

```
Method spec_hash changed
    ↓
Class inputs_hash changes
(class_inputs_hash = SHA-256(sorted spec hashes + class identity))
    ↓
Class summary: cache MISS → 1 LLM call
    ↓
New ClassSummary stored with new inputs_hash
    ↓
Module inputs_hash changes
(module_inputs_hash = SHA-256(sorted ClassSummary.inputs_hash values))
    ↓
Domain module doc: cache MISS → 1 LLM call
    ↓
Module doc text = same mock text (SHA-256 unchanged)
    ↓
System overview inputs_hash = SHA-256(sorted SHA-256(module_doc_text))
                             = same as before (same text)
    ↓
System overview: cache HIT → 0 new calls

Web module classes: unchanged → cache HIT → 0 new calls
Web module doc: unchanged → cache HIT → 0 new calls
```

**Total new LLM calls: exactly 2.**

### Why the system overview is a cache hit (the key insight)

The system overview's cache key is based on the **text content** of each module document (`SHA-256(doc_text)`), NOT on the module doc's `inputs_hash`. Since the mock always returns the same Markdown text, the domain module doc's text after regeneration is byte-identical to before. Therefore `SHA-256(new_doc_text) == SHA-256(old_doc_text)` → system overview cache hit.

This is an intentional design choice: the system overview should only regenerate when the *meaning* of the docs changes (the text changes), not just when the internal cache bookkeeping changes.

### What the test asserts

- Exactly **2** new LLM calls (1 class + 1 module)
- Web module doc: byte-identical to Run 1 (cache hit)
- System overview: byte-identical to Run 1 (cache hit)

---

## T098 — `test_synthesize_aggregator_passthrough` — FR-018 aggregator passthrough

### What "aggregator passthrough" means

In a Maven multi-module project, the **parent POM** is a special module with `<packaging>pom</packaging>`. It only holds build configuration — it has no source code and no classes. It's called an "aggregator" because its only purpose is to pull together the child modules.

FR-018 says: pom-packaged modules must produce **zero synthesis output** of any kind. The synthesizer must silently skip them.

### Why this needs its own test

An earlier test (`test_synthesize_multimodule_fixture`) already checks that the parent's `architecture.md` doesn't exist. But T098 goes deeper — it verifies FR-018 from five different angles:

**Assertion A — No directory at all**

The parent module's entire directory in `output/docs/modules/` must not exist. Not just the `architecture.md` file — the whole directory. This catches bugs where the directory is created but the file is never written.

**Assertion B — Domain and web docs exist**

Confirms synthesis still works normally for the real (jar-packaged) modules. The parent being excluded must not break anything else.

**Assertion C — Absent from hierarchy decisions**

The `SynthesisReportData.module_hierarchy_decisions` field lists which modules were synthesized and at which level (`collapsed` or `package`). The parent must not appear here at all — it was excluded before any decision was made.

**Assertion D — Module count = 2**

The synthesis report's module-level `LevelSummary.count` must be 2 (domain + web), not 3. This checks that the internal counter is only incremented for non-aggregator modules.

**Assertion E — Filter cannot reach it**

The most interesting assertion: what happens if you run `synthesize(module_filter="multimodule-fixture")`?

The string `"multimodule-fixture"` appears in the parent's ID (`com.example:multimodule-fixture:1.0.0`) but NOT in the domain or web IDs. So the filter would normally select only the parent.

But because the pom filter is applied **first** (`non_aggregator = [m for m in all_modules if m.packaging != "pom"]`), the parent is already gone by the time the name filter runs. Result: `target_modules` is empty → zero LLM calls → zero new files.

This proves that pom modules are **completely unreachable** — even if you explicitly try to target them by name.

---

## T099 — `test_audit_blocks_synthesis` — FR-010 / SC-013 audit gate

### What is the "audit gate"?

Synthesis produces architectural documentation from the method specs that enrichment generated. But if the audit stage found that those specs are **unreliable** (many are inaccurate), it's wasteful — and potentially misleading — to synthesize documentation based on them.

FR-010 / SC-013 defines a "gate": if the most recent audit report has `Classification: FAILED`, the synthesizer refuses to start.

### How the gate works mechanically

1. The Auditor writes an audit report Markdown file to `output/reports/audit-{timestamp}.md`.
2. That file contains a summary table with a `Classification` row (`PASSED`, `WARNED`, or `FAILED`).
3. When `synthesizer.synthesize()` is called, it reads the *latest* `audit-*.md` file (sorted lexicographically by timestamp) and looks for `Classification: FAILED`.
4. If found: raises `AuditFailureBlocksSynthesisError`. No synthesis work is started at all.

### What `--force` does

`synthesize(ignore_audit_failure=True)` skips step 3 entirely — the audit report is not read. This corresponds to the `--force` flag in the CLI command. It's for cases where you know the audit result and want to generate docs anyway (e.g., for documentation purposes or because you're debugging the audit).

### What the test does (step by step)

1. **Scan + Enrich** — same as other integration tests, using a mock LLM.
2. **Audit with failure_rate=0.30** — 30% of all methods' specs are marked "inaccurate" by the mock. Pass rate ≈ 0.70, which is below `fail_threshold=0.80` → `Classification: FAILED`.
3. **Assert gate fires**: `synthesize()` raises `AuditFailureBlocksSynthesisError`. The exception must carry the path to the audit report file (so the CLI can print "Audit FAILED — see output/reports/audit-2026-....md").
4. **Assert zero waste**: The synthesis LLM mock must show zero calls before and after the blocked run. The gate fires *before* any LLM work is started.
5. **Assert `--force` works**: `synthesize(ignore_audit_failure=True)` makes LLM calls and produces domain + web `architecture.md` files.

### The pipeline integration point

The audit report is written by the `Auditor` to `output/reports/`. The `Synthesizer` reads from the same `output_root/reports/` directory. Both the Auditor and Synthesizer receive the same `output_dir` in this test, ensuring they see the same file.

---

## T100 — `test_synthesize_mermaid_validation` — Mermaid retry success path

### What is the "retry path"?

When the LLM generates a Mermaid diagram with a syntax error, the synthesizer doesn't just give up. It tries again ("retries") — sending the LLM a second prompt that includes the specific error messages from the validator. This gives the LLM a chance to fix its mistake.

T100 tests the case where the **retry succeeds**: the LLM fixes the diagram on the second try.

### The mock setup

The LLM mock counts calls and returns different responses:

| Call # | What the mock returns | Why |
|---|---|---|
| 0 | `_INVALID_MERMAID_MARKDOWN` — contains `A -> B` (wrong) | Triggers the retry |
| 1 | `_VALID_MERMAID_MARKDOWN` — contains `A --> B` (correct) | Retry succeeds |
| 2+ | Normal mock markdown | Everything else proceeds normally |

`A -> B` is the "single-dash arrow" — invalid in Mermaid's `graph` and `flowchart` diagram types. The correct syntax is `A --> B` (double dash).

### Why capture structured logs?

The test doesn't inspect the output files to find the repaired diagram (because the module doc file is written from a different LLM call that returns normal markdown). Instead, it uses `structlog.testing.capture_logs()` to intercept the structured log events emitted *during* synthesis and check:

- `synthesis.mermaid.retry` was emitted → the retry path ran
- `synthesis.mermaid.validated` with `via_retry=True` was emitted → the retry succeeded
- `synthesis.mermaid.fallback` was **not** emitted → no fallback was needed

---

## T101 — `test_synthesize_mermaid_fallback` — Mermaid fallback path

### What is the "fallback path"?

When the retry also fails (the LLM returns an invalid diagram twice), the synthesizer gives up trying to fix the diagram. Instead, it replaces the invalid fenced code block with a standard note (the "§11.6 fallback note"):

> *A diagram was attempted here but generated invalid Mermaid syntax; see logs for details.*

This is a graceful degradation — synthesis continues and produces documentation, just without the diagram. The fallback note tells readers why the diagram is missing.

### The mock setup

| Call # | What the mock returns | Why |
|---|---|---|
| 0 | `_INVALID_MERMAID_MARKDOWN` | First attempt — triggers retry |
| 1 | `_INVALID_MERMAID_MARKDOWN` again | Retry also fails — fallback applied |
| 2+ | Normal mock markdown | Everything else proceeds normally |

### Where does the fallback note go?

The fallback note replaces the invalid Mermaid block in the **class summary text** stored in the SummaryStore (`ClassSummary.summary_text`). It does NOT appear directly in the module doc files on disk (those come from a separate LLM call that returns the normal mock markdown).

So the test checks the SummaryStore: it iterates all classes in the domain module, computes each class's cache key (`inputs_hash`), retrieves the stored `ClassSummary`, and checks whether `summary_text` contains the fallback note text.

### Key insight: fallback is non-fatal

The most important assertion: **synthesis completes successfully** even when the fallback is triggered. The fallback is a graceful degradation — a bad Mermaid block becomes a text note, but all other content is preserved and the cascade continues normally.

---

## T102 — `test_synthesize_dry_run` — FR-024 dry-run cost projection

### What is a "dry run"?

A dry run answers the question: "How much would this cost before I actually spend money?" It counts up all the LLM calls that *would* happen, estimates the token counts, multiplies by the pricing, and returns a cost estimate — without calling the LLM at all.

### What had to be built first

The `--dry-run` flag existed in the CLI and was passed to `synthesizer.synthesize(dry_run=True)` but was marked "no effect yet." This task required implementing the actual dry-run behavior:

1. Count all target classes and modules
2. Look up token estimates from `CostConfig` (e.g., class summary ≈ 1,500 input + 600 output tokens)
3. Multiply by pricing (default: $3/million input tokens, $15/million output tokens)
4. Return early — zero LLM calls, zero file writes

The dry_run check is inserted **after** the `target_modules` and `use_subsystems` decisions, so the scope of the projection matches what a real run would process.

### What the test asserts

1. **Zero LLM calls** — the synthesis mock's `complete_text` is never called
2. **`projected_cost_usd` is set** — a positive float
3. **No output files** — `output/docs/` contains no `.md` files
4. **Level summaries populated** — the counts of classes and modules are non-zero

---

## T103 — `test_synthesize_module_filter` — module filter + overview regeneration

### What `--module web` does

When you pass `--module web`, only modules whose Maven coordinate contains "web" enter the synthesis cascade. For the fixture, only `com.example:web:1.0.0` matches. Domain is completely skipped.

### Why the system overview always regenerates

The system overview's cache key is based on the SHA-256 hash of each module doc's *text content*. In Run 1 (full synthesis), the system overview was built with **both** domain and web module docs as inputs. The inputs_hash looked like:

```
SHA-256(SHA-256(domain_text) + SHA-256(web_text) + "multimodule-fixture" + "modules")
```

In Run 2 (web-only), the inputs are **only** the web module doc:

```
SHA-256(SHA-256(web_text) + "multimodule-fixture" + "modules")
```

These hashes are different → cache miss → system overview regenerated with 1 LLM call.

This is intentional: a module-filtered run produces a "partial system overview" covering only the requested module(s). It's for development use — quickly seeing docs for one module without waiting for everything to run.

### The expected call counts

| Level | Why | LLM calls |
|---|---|---|
| Web class summaries | Cache hits from Run 1 | 0 |
| Web module doc | Cache hit (same class summaries) | 0 |
| Domain (everything) | Skipped by filter | 0 |
| System overview | New inputs hash (web-only) | **1** |

Total new calls in Run 2: **exactly 1**.
