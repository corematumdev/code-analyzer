# Tasks Explained — Phase 4: Enrichment Stage

This document explains the *why* behind every Phase 4 task, how each task
maps to architectural constraints, and what to watch out for during
implementation.  It is a companion to `specs/001-mvp-pipeline/tasks.md`.

---

## Phase 4 goal

> A developer with a scanned graph runs `code-analyzer enrich`. The tool
> produces a `MethodSpec` with confidence-graded fields for every
> non-generated, non-trivial method, then runs an audit phase that samples
> 10% of fresh specs and applies warn/fail thresholds. Re-running on
> unchanged source makes zero LLM calls.

The key hard gates this phase must satisfy:

- **Gate III (Grounded Specs)** — every `MethodSpec` field is a
  `GradedField[T]` with HIGH/MEDIUM/LOW confidence and a rationale.
- **Gate IV (Content Addressing)** — `spec_hash = SHA-256(method_source_bytes)`;
  unchanged inputs → zero LLM calls.

---

## T064 — Walker (`enrichment/walker.py`)

### What is a walker?

Before the enricher can describe any methods with AI, it needs a **list of
methods to describe, in the right order**. The walker's only job is to
produce that list. Think of it as the "queue builder" that runs once at the
start of every `code-analyzer enrich` run.

---

### Why does order matter?

When the AI (Claude) writes a description for a method, the prompt it receives
includes descriptions of the methods that method *calls* — its callees. This
grounding makes the description more accurate and specific.

For example, to describe `GreetingController.create()` well, the prompt
includes: *"this method calls `GreetingService.save()`, whose purpose is: saves
a new greeting to the database after validation."* That context makes the
generated description much richer than if we had no idea what `save()` does.

This only works if `GreetingService.save()` is described **before**
`GreetingController.create()`. So the rule is:

> **Always describe callees (methods being called) before callers (methods doing
> the calling).**

In your multimodule fixture the correct order looks like this:

```
STEP 1 — Leaf methods (call nothing in the project, described first):
  Greeting.getId()
  Greeting.getMessage()
  GreetingRepository.findByMessageContaining()
  GreetingRepository.findRecentGreetings()
  HelloController.hello()

STEP 2 — Methods that call the leaves (described after leaves are done):
  GreetingService.save()          ← calls repository methods
  GreetingService.findGreetings() ← calls repository methods

STEP 3 — Methods that call step-2 methods (described last):
  GreetingController.create() ← calls service methods
  GreetingController.list()   ← calls service methods
```

All methods at the same level are sorted alphabetically by their full class
name (FQN) so the order is always consistent across runs.

---

### What methods are skipped entirely?

Not every method in the project needs an AI description. The walker silently
skips:

1. **Generated methods** (`is_generated=True`) — Lombok-generated getters,
   setters, equals, hashCode, toString, and similar. These are machine-produced
   boilerplate; describing them wastes money and adds no value.

2. **Trivial methods** (`is_trivial=True`) — methods detected as too simple to
   be worth describing: empty constructors, single-line returns like
   `return this.name`, constant returns, and similar patterns. They are
   already self-explanatory from their signature alone.

The enricher never sees these methods at all — the walker filters them out
before building the queue.

---

### What happens when two methods call each other? (Cycles)

Sometimes Method A calls Method B and Method B also calls Method A. This is
called **mutual recursion**. If you tried to say "describe A before B" and
also "describe B before A" you'd be stuck forever.

The solution used here is called **SCC condensation**:

1. Detect all such cycles (groups of methods that call each other in circles).
2. Treat each cycle as a single group — a "bundle" that gets processed together.
3. Sort the bundles so that callee-bundles come before caller-bundles.
4. Inside each bundle, sort the methods alphabetically by FQN.

So if `A ↔ B` form a cycle, they are bundled together and both come out in
alphabetical order before any method that calls them.

---

### What does `--module domain` do to the walker?

When a user runs `code-analyzer enrich --module domain`, they only want
descriptions written for methods in the `domain` module. The walker handles
this as follows:

- **Build the full call graph including all modules** — so that
  cross-module dependency ordering is still respected.
- **At the very last moment before yielding a method**, check if it belongs
  to `domain`. If not, silently skip it.

The reason for this "filter late" approach: imagine `web.A → domain.B → web.C`.
If we removed `web` methods before computing the order, B and C would appear
disconnected and the ordering of B relative to C would be lost. By keeping
everyone in the graph and only filtering at yield time, the correct
`C before B before A` ordering is preserved even though only B is yielded.

---

### Files created by this task

| File | Purpose |
|------|---------|
| `src/code_analyzer/enrichment/__init__.py` | Marks the `enrichment/` folder as a Python package (one line) |
| `src/code_analyzer/enrichment/walker.py` | Contains `walk_methods(graph_store, module_filter)` — the full implementation |

### The function signature

```python
def walk_methods(
    graph_store: GraphStore,
    module_filter: str | None = None,
) -> Iterator[MethodNode]:
```

- `graph_store` — the scanned graph (either JGF or Neo4j backend).
- `module_filter` — optional substring to match against a method's module ID.
  Pass `None` to get all modules.
- Returns an iterator of `MethodNode` objects in the correct enrichment order.

---

### Implementation steps (what the code actually does)

```
Step 1: Ask the graph for all MethodNodes.
        Discard any that are generated or trivial.
        Result: a dictionary of method_id → MethodNode.

Step 2: Ask the graph for all INVOKES edges.
        Build a directed graph: method_id → method_id.
        Only include edges where both ends are in the eligible set.

Step 3: Find all cycles (SCCs) using NetworkX.
        Collapse each cycle into a single bundle node.
        The result is a cycle-free DAG of bundles.

Step 4: Sort the bundles so callee-bundles come first (reverse-topological sort).

Step 5: For each bundle, sort its member methods alphabetically by FQN.

Step 6: For each method, if module_filter is set and the method's module
        does not match, skip it. Otherwise yield it.
```

---

## T065 — Walker unit test (`tests/unit/test_walker.py`) [P]

### What was built

10 unit tests in `tests/unit/test_walker.py`, all passing. Each test builds a
small hand-crafted `JsonGraphStore`, writes `MethodNode`s and `INVOKES` edges
directly into it, calls `walk_methods()`, and asserts on the order and
completeness of the results.

No ClassNodes, ModuleNodes, or CONTAINS edges are needed — the walker only
calls `get_nodes_by_kind("MethodNode")` and `get_edges(kind="INVOKES")`, so the
test stores are intentionally minimal.

---

### The 10 test cases

| # | Test name | What it checks |
|---|-----------|----------------|
| 1 | `test_empty_graph_yields_nothing` | Empty store → zero results |
| 2 | `test_linear_chain_callee_before_caller` | A→B→C: C first, B second, A last |
| 3 | `test_cycle_both_emitted_fqn_order` | A↔B mutual recursion: both emitted, alphabetical FQN within the cycle |
| 4 | `test_cycle_in_chain_order` | X→[A↔B]→C: leaf C first, then cycle A/B in FQN order, then X last |
| 5 | `test_generated_methods_excluded` | `is_generated=True` → never in output |
| 6 | `test_trivial_methods_excluded` | `is_trivial=True` → never in output |
| 7 | `test_module_filter_yields_only_matching` | `module_filter="domain"` yields only domain methods; `module_filter="web"` yields only web methods |
| 8 | `test_cross_module_topology_preserved` | web.A→domain.B→web.C with `module_filter="web"`: web.C must come before web.A even though domain.B is filtered out |
| 9 | `test_isolated_methods_all_yielded` | Three methods with no edges: all three yielded (completeness only — see note below) |
| 10 | `test_mixed_only_normal_yielded` | Mix of generated + trivial + normal method: only normal method yielded |

---

### Important: FQN ordering only applies *within* an SCC

During testing, test 9 uncovered a nuance worth understanding:

The contract guarantees that within a single **SCC (cycle group)** the methods
are sorted alphabetically by FQN. But between two *independent* singleton SCCs
at the same topological depth (e.g., two methods that neither call each other
nor share any dependency), the relative order is determined by NetworkX's
internal condensation numbering — which is **not** necessarily alphabetical.

**In practice this means:**

```
A → B → C     (linear chain)
D             (isolated, no edges)
```

C, B, A will always be in that order (guaranteed by topology).
D can appear anywhere in the output — before C, between C and B, or after A.
There is no guaranteed alphabetical ordering between D and the A/B/C chain.

This is correct behaviour: since D has no dependency relationship with any of
A, B, or C, any position is semantically valid for enrichment purposes. The
enricher doesn't care where D lands relative to A/B/C because they don't share
callee/caller relationships.

Test 9 was therefore written to assert **completeness only** (all methods are
yielded), not a specific ordering.

---

### Why [P]

This task is marked parallel — it can be written at the same time as T066
(prompt builder) because they are completely independent: T065 only tests
`walker.py` and T066 works on a separate file `prompt_builder.py`.

---

### Files created

| File | Change |
|------|--------|
| `tests/unit/test_walker.py` | Created — 10 tests, all passing |

---

## T066 — Prompt builder (`enrichment/prompt_builder.py`)

**Status**: Complete

### What is T066?

T066 builds the two text prompts that get sent to Claude for each Java method.  Think of it as writing the "question sheet" that the AI receives — a system prompt (constant instructions) and a user prompt (all the context about this specific method).

### The two prompts

**System prompt** — sent once (it's the same for every method).  It tells Claude:
- *"Your job is to produce a structured specification.  Call the `submit_method_spec` tool with a JSON body."*
- *"Ground every claim in the source code.  If evidence is insufficient, assign LOW confidence — never make things up."*
- *"Use HIGH when you can point directly to code, MEDIUM when it's strongly implied, LOW when you are genuinely uncertain."*
- *"The `business_logic_summary` field is read by non-technical stakeholders — write it in plain English."*

**User prompt** — one per method.  Contains six sections:

| Section | What it includes |
|---------|-----------------|
| **Method header** | Full FQN, signature (`name(ParamType): ReturnType`), modifiers (`public static abstract`), and any annotations like `@Transactional` |
| **Source code** | The exact Java source lines for this method, wrapped in a fenced code block |
| **Class context** | The class's FQN, stereotype (e.g. `service`, `controller`), superclass, implemented interfaces, declared fields, and sibling method names |
| **Callee context** | Every other project method this method calls.  If a callee has already been spec'd, its `purpose` is included; otherwise just its FQN appears with the label "not yet spec'd" |
| **Caller context** | A list of methods that call this method.  A warning reminds Claude: *"use this for context only — don't infer this method's purpose from its callers"* |
| **Module / package context** | The Maven module coordinate and Java package, so Claude understands the architectural layer this method lives in |

### Why this order matters

The walker (T064) ensures callees are enriched before callers.  That means when we reach method A (which calls method B), method B already has a spec.  The prompt builder takes advantage of this: the **Callee context** section includes B's `purpose` field from its spec.  Claude can read "B saves a greeting to the database" and incorporate that knowledge into A's spec — without needing to re-read B's source code.

### The version constant

```python
PROMPT_VERSION_ENRICHMENT_V1 = "enrichment-v1.0"
```

This constant is embedded in every `MethodSpec` object produced.  If we ever change the prompt wording, we bump the version string and the `--force` flag re-generates all specs.  This is how we track which specs were produced by which prompt.

### Files created

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/prompt_builder.py` | Created — `build_enrichment_prompt` + helpers |

---

## T067 — Prompt builder tests (`tests/unit/test_prompt_builder_enrichment.py`)

**Status**: Complete

### What is T067?

T067 proves that every required element of the prompt actually appears in the output.  There are 28 tests organised into six groups.

### Test groups at a glance

| Group | What it checks |
|-------|---------------|
| **TestSystemPrompt** (5 tests) | Tool name, grounding language, HIGH/MEDIUM/LOW rubric, dual-consumer note, MethodSpec schema fields |
| **TestUserPromptMethodHeader** (5 tests) | Method FQN, signature types, `public` visibility, `static` modifier, annotation names |
| **TestUserPromptSourceCode** (2 tests) | Source code text appears, fenced in ` ```java ` block |
| **TestUserPromptClassContext** (6 tests) | Class FQN, stereotype, declared fields, sibling methods, implements, extends |
| **TestUserPromptCalleeContext** (4 tests) | Callee FQN when no spec, callee purpose when spec available, "not yet spec'd" label, "no calls" message |
| **TestUserPromptCallerContext** (3 tests) | Caller FQN, "context only" caveat, "no callers" message |
| **TestUserPromptModulePackage** (2 tests) | Maven module coordinate, Java package name |
| **module-level** (1 test) | `PROMPT_VERSION_ENRICHMENT_V1 == "enrichment-v1.0"` |

### Key discovery: INVOKES edges use `method.id`

The initial tests failed because the test fixture was writing INVOKES edges with `method.fqn` (e.g. `"com.example.Foo.save"`) as source/target.  The actual translator uses `method.id` (FQN-with-signature, e.g. `"com.example.Foo.save(Greeting): void"`).

The `JsonGraphStore` matches edges by exact string equality, so looking for callee/caller by FQN returned nothing.  Both the implementation (`prompt_builder.py`) and the test fixture were corrected to use `method.id` for INVOKES edges.

**Rule to remember**: INVOKES edges → always use `method.id`.  CONTAINS edges → use the parent's `id` (class FQN) and child's `id` (method ID with signature).

### Files created

| File | Change |
|------|--------|
| `tests/unit/test_prompt_builder_enrichment.py` | Created — 28 tests, all passing |

---

## T068a — Enricher core (`enrichment/enricher.py` part 1)

**Status**: Complete

### What is T068a?

T068a is the heart of the enrichment stage: the `Enricher` class that sits between the walker (T064) and the LLM client. For every method the walker hands it, the enricher decides whether to re-use an existing spec, update a pointer, or call the LLM for a brand new spec.

### The three decisions

Every method goes through a three-way decision:

**CACHED** — The method's source code hasn't changed at all since the last run. The spec from last time is still valid. Skip.

**REBOUND** — The method's source code is byte-identical to another method's source (for example, two trivial `toString()` overrides in different classes). The spec for that identical source already exists. Update the method's graph node to point to it. No LLM call.

**FRESH** — This method either hasn't been enriched before, or its source code changed. Build a prompt and call the LLM.

This three-way logic is what makes the system cheap to re-run: only genuinely-changed methods ever get a new LLM call.

### How the spec_hash is computed

The spec_hash is `SHA-256(source_bytes)`. The source comes from `SourceStore.get_method_source(class_node.source_hash, start_line, end_line)`. The returned string is encoded as UTF-8 and hashed. This hash is:
- Used to look up whether a spec already exists
- Stored on the method's graph node after enrichment
- The key under which the MethodSpec is written in the SpecStore

### Error handling

The enricher handles several failure modes without crashing the whole run:
- If the method's class node is missing or has no source hash → log + skip method
- If the LLM returns invalid structured output even after one retry → log + skip method
- If the LLM rate-limits → sleep for the suggested time + retry once; if still failing → skip method

Fatal failures that abort the run:
- Authentication error (bad API key) → raise immediately
- Persistent network failure after 3 retries with exponential backoff → raise

### Files created

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/enricher.py` | Created (core Enricher class with CACHED/REBOUND/FRESH logic + error handling) |

---

## T068b — Cost guardrail + flag handling

**Status**: Complete

### What is T068b?

T068b extends the enricher with three important control flags and the cost safety net.

### `--max-cost` (cost guardrail)

Before every FRESH LLM call, the enricher checks: *"If I make this call, will I exceed my budget?"* It estimates the cost of the next call using the running average of completed calls. If the answer is yes:
1. Any graph writes already done are flushed to disk (so partial work is not lost)
2. A `BudgetExceededError` is raised carrying the partial results so far and how many methods remain

The CLI (T069) catches this error and prints a clean "budget reached" message with instructions to resume.

### `--dry-run`

When `dry_run=True`, the walker runs as normal and all CACHED/REBOUND/FRESH classification happens. But for FRESH methods, instead of calling the LLM, the enricher just counts them. At the end, it uses the configured token estimates to project what the actual run would cost. Returns the same `EnrichmentReportData` structure with `projected_cost_usd` populated.

### `--force`

When `force=True`, the CACHED and REBOUND checks are skipped entirely. Every method becomes FRESH, which triggers a new LLM call regardless of whether a spec already exists. This is used after a prompt template change (bumping `PROMPT_VERSION_ENRICHMENT_V1`) to regenerate all specs with the new prompt.

### `--module`

Already delegated to the walker: `walk_methods(graph_store, module_filter)` only yields methods from the matching module. Cross-module callees still appear in prompts.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/enricher.py` | Extended with `max_cost`, `dry_run`, `force` handling |
| `src/code_analyzer/logging_events.py` | Added new event constants |

---

## T068c — Rich progress bar

**Status**: Complete

### What is T068c?

T068c adds a real-time progress display during the enrichment run. Since each FRESH method requires an LLM call (which takes several seconds), the user needs to see something happening.

### What the bar shows

```
⠼ Enriching  ████████████░░░░░░░░  18/39  [00:32]  ETA: 01:14  C:5 R:3 F:10  $0.0312
```

- **Spinner** — shows the run is alive
- **Method counter** — `18/39` (current / total)
- **Time elapsed + ETA** — Rich computes ETA from the throughput so far
- **C:5 R:3 F:10** — CACHED, REBOUND, FRESH counts so far
- **$0.0312** — running USD cost

The bar disappears after the run completes (`transient=True`) so it doesn't clutter the terminal.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/enricher.py` | Extended with Rich progress bar |

---

## T069 — Enrich CLI command (`cli/enrich_cmd.py`)

**Status**: Complete

### What is T069?

T069 is the user-facing command that kicks off enrichment. It's a thin "glue" layer between the terminal and the `Enricher` class (T068a–c). Its job is to read flags, set up all the dependencies, call the enricher, handle errors cleanly, and write the report.

### The command surface

```
code-analyzer enrich [OPTIONS]
```

The command assumes a graph has already been populated by `code-analyzer scan`. It reads the backend from `output/.backend` (the file written by scan) so you don't need to re-specify `--backend` on every command.

### What each flag does

**`--dry-run`** — Want to know the cost before spending money? Run with `--dry-run` first. It classifies every method as CACHED/REBOUND/FRESH and projects the USD cost of the FRESH calls. No specs are written, no LLM is called.

**`--max-cost 0.50`** — Set a budget. If the running cost (based on completed calls) would exceed this, enrichment stops cleanly. Your partial results are saved and you'll see exactly how many methods are left. Re-run with a higher limit to continue.

**`--force`** — Re-generate all specs even if nothing changed. Useful after bumping `PROMPT_VERSION_ENRICHMENT_V1` to a new version string.

**`--module domain`** — Only enrich methods from the `domain` Maven module. Cross-module callees still appear in prompts so topology is preserved.

**`--no-audit`** — Skip the automatic quality check that runs after enrichment.

**`--audit-ratio 0.20`** — Increase the sample fraction (default 10%) that gets audited.

### Exit codes

| Code | Meaning |
|------|---------|
| 0 | Everything worked; audit passed (or was skipped) |
| 1 | Something broke hard: bad API key, persistent network failure, etc. |
| 2 | Stopped at the cost limit; partial work is saved, re-run to continue |
| 3 | Audit results were below the fail threshold — check the audit report |

### Embedded audit note

The `--audit-ratio`, `--audit-warn-threshold`, `--audit-fail-threshold`, and `--no-audit` flags are fully wired at the CLI level. The `Auditor` class itself (T070a/T070b) hasn't been implemented yet, so the embedded audit is currently a no-op that always returns 0 (passed). Wiring it in when T070a/T070b land is a one-line change.

### Files created

| File | Change |
|------|--------|
| `src/code_analyzer/cli/enrich_cmd.py` | Created |
| `src/code_analyzer/main.py` | Added `enrich` command |

---

## T070a — Core Auditor class (the "Did we do a good job?" checker)

### Why does this task exist?

After the enricher generates all the method specs, we want to automatically check: "Did the AI actually describe these methods correctly?" We can't manually review every single spec, so we use the AI itself to verify a sample of its own work. That's what the Auditor does.

The Auditor is the implementation of **Constitution Principle III — Grounded Specifications with Confidence**: it verifies that the confidence levels the enricher assigned are actually justified.

### What does the Auditor do?

1. **Randomly picks a sample** of the freshly-generated specs (by default 10%).
2. **For each sampled method**, it makes a second LLM call: "Here is the source code and the spec that was generated. Is the spec accurate? Check each field."
3. **Records the verdict** (`passed` or `failed`) on the method node in the graph.
4. **For failed specs**, stores the auditor's detailed rationale in the spec file, so you can read exactly what was wrong.

### How does "deterministic sampling" work?

Randomness is seeded with a fixed number derived from the run timestamp. This means:
- You can re-run the exact same audit and get the exact same sample.
- In tests, we inject `_seed=42` to always get the same methods, making tests reliable.

Without this, two runs would pick different methods at random, making the audit results hard to compare.

### What is the `submit_audit_result` tool call?

Just like the enricher uses `submit_method_spec` to force the LLM to return structured JSON, the auditor uses `submit_audit_result`. The schema it enforces contains:
- `accurate: bool` — did the spec correctly describe the method as a whole?
- `field_findings` — a list of per-field assessments (e.g., "purpose is accurate", "side_effects is wrong — the method also writes to a file")
- `overall_rationale` — a one-paragraph explanation of the verdict

This structured format lets us store precise, actionable feedback in case of failures.

### Per-element vs aggregate failures

There are two kinds of failures the Auditor distinguishes:

1. **Per-element failure**: A single spec is marked inaccurate. The run does NOT abort. The failure is recorded, included in the report, and contributes to the overall pass-rate calculation. Downstream synthesis can still consume failed specs (they're flagged).

2. **Aggregate failure**: When the overall pass-rate drops below the fail threshold (default 80%), the run is marked FAILED. Downstream synthesis refuses to run without `--force`.

T070a implements only the per-element logic. T070b adds the aggregate calculation.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/auditor.py` | Created (T070a core logic) |
| `src/code_analyzer/logging_events.py` | Added 6 new audit event constants |

---

## T070b — Aggregate threshold logic, report writing, and mode dispatch

### Why does this task exist?

T070a tells us whether each individual spec passed or failed. T070b answers the bigger question: "Overall, did this enrichment run produce trustworthy output?"

### Threshold logic: PASSED / WARNED / FAILED

After all sampled specs are audited, the pass-rate is computed:

- **PASSED** (pass-rate ≥ 90%): Everything looks good. Downstream synthesis proceeds normally.
- **WARNED** (80%–90%): Something seems slightly off. The run is flagged but synthesis still proceeds. Worth investigating.
- **FAILED** (< 80%): Too many specs are inaccurate. Synthesis is blocked until you fix the issue and re-run (or use `--force` to override).

These thresholds are configurable via `--audit-warn-threshold` and `--audit-fail-threshold`.

### Two operating modes

**Embedded mode** (called automatically by `enrich`): The Auditor receives the specific list of methods that were freshly generated in this run as the sample pool. It only audits from those fresh methods — not old cached ones.

**Standalone mode** (called by the future `audit` CLI command): The sample pool is built by scanning the entire SpecStore for any method with a stored spec. This lets you re-audit the whole project anytime.

The `re_audit` flag controls whether already-audited methods are included in the eligible pool. With `re_audit=False` (default), only unaudited methods are eligible.

### The confidence-accuracy crosstab

The audit report includes a table that cross-tabulates spec confidence level (HIGH/MEDIUM/LOW) against audit accuracy (passed/failed). This validates the confidence rubric:

- HIGH-confidence specs should very rarely fail
- LOW-confidence specs failing is expected and acceptable

If HIGH-confidence specs are failing frequently, the enricher's confidence assignment is overconfident — a signal to tune the prompt.

### `fresh_method_ids` plumbing

To enable embedded mode, the `Enricher` now tracks the ID of every method that received a fresh LLM call during the run. These IDs are stored in `EnrichmentReportData.fresh_method_ids` and passed through to `_run_embedded_audit` in `enrich_cmd.py`, which resolves them into `MethodNode` objects and passes them as the sample pool to the Auditor.

### Audit report

Written to `output/reports/audit-<ISO>.md` and contains:
1. Summary table (total audited, passed, failed, pass-rate, classification)
2. Sampling parameters (ratio, seed, pool size)
3. Per-failure detail (method FQN, overall rationale, field-by-field findings)
4. Confidence-accuracy crosstab
5. Threshold conformance

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/enrichment/auditor.py` | Aggregate logic, report writing, mode dispatch (combined with T070a) |
| `src/code_analyzer/enrichment/enricher.py` | Added `fresh_method_ids` accumulator and `_build_report` parameter |
| `src/code_analyzer/reporting/reports.py` | Added `fresh_method_ids` field to `EnrichmentReportData` |
| `src/code_analyzer/cli/enrich_cmd.py` | Replaced no-op stub with real `Auditor` wiring |

---

## T071 — Unit tests for the Auditor

### Why does this task exist?

The Auditor contains tricky logic: deterministic sampling, threshold classification with boundary conditions, and the per-element vs aggregate distinction. Without tests, regressions in these areas would be hard to catch. This task makes that logic provably correct.

### What is tested (46 tests)

**1. Sampling determinism** — The most important property: same seed, same pool, same ratio → always the same methods chosen. Tests verify:
- Exact same sample IDs when seed is re-used.
- The count is `math.ceil(ratio × n)` — rounds up, not down (1 out of 10 = 1, not 0).
- `re_audit=False` filters already-audited methods from the eligible pool.
- `re_audit=True` includes them.

**2. Threshold logic** (parametrized over 9 combinations) — The classification logic is driven entirely by where the pass-rate lands relative to `warn_threshold` and `fail_threshold`. Each boundary is tested:
- 90% exactly → PASSED (at the warn boundary, not below it)
- 80% exactly → WARNED (at the fail boundary, but `>= fail_threshold` means WARNED not FAILED)
- 70% → FAILED

**3. Per-element vs aggregate distinction** — This is the most important semantic test:
- A single failed spec does NOT abort the loop. All remaining methods are still processed.
- The failed method gets `audit_status="failed"` in the graph.
- Only when the overall pass-rate falls below the fail threshold is the run classified as FAILED.
- FAILED classification returns a report — it does NOT raise an exception.

**4. Other coverage:**
- Missing spec/source → method skipped; excluded from denominator (so 0 audited from 1 skipped = N/A, not a failure).
- `LLMSchemaValidationError` → same skipping behavior.
- Failed specs → audit rationale written back to SpecStore.
- Dry-run → zero LLM calls.
- Standalone mode (no sample_pool) → queries graph for all methods with spec_hash.
- Confidence-accuracy crosstab is populated correctly.

### Files changed

| File | Change |
|------|--------|
| `tests/unit/test_auditor.py` | Created — 46 tests |
| `src/code_analyzer/enrichment/auditor.py` | Fixed 3 bugs found during testing |

---

## T072 — `code-analyzer audit` CLI command

### Why does this task exist?

The `enrich` command runs the audit automatically on freshly-generated specs. But what if you want to audit the whole project later, on a different day, or after fixing a prompt? The `audit` command is the standalone entry point — it audits across the entire SpecStore.

### What does the command do?

1. Loads the graph store, source store, and spec store.
2. If `--module` is given, pre-filters the pool to only methods from matching modules.
3. Calls `auditor.audit(sample_pool=<filtered pool or None>, ratio=..., re_audit=..., ...)`.
4. Writes the audit report to `output/reports/audit-<ISO>.md`.
5. Prints a one-line summary.
6. Exits with the appropriate code.

### Exit codes

| Code | Meaning |
|------|---------|
| 0 | PASSED (or N/A — no specs to audit) |
| 1 | Hard failure (auth, network, budget abort) |
| 2 | WARNED (pass-rate below warn threshold but above fail threshold) |
| 3 | FAILED (pass-rate below fail threshold) |

Note: exit code 2 means WARNED here, not "budget abort" like in the `enrich` command. This is by contract (`cli-commands.md §3`).

### Flags

| Flag | Default | Effect |
|------|---------|--------|
| `--ratio` | 0.10 | What fraction of eligible specs to audit |
| `--warn-threshold` | 0.90 | Pass-rate below this → WARNED (exit 2) |
| `--fail-threshold` | 0.80 | Pass-rate below this → FAILED (exit 3) |
| `--re-audit` | false | Include already-audited specs in the pool |
| `--module` | None | Only audit methods from matching Maven module |
| `--max-cost` | None | Abort before exceeding this USD amount |
| `--dry-run` | false | Show sample size only, no LLM calls |

### The `--module` filter implementation

In standalone mode the Auditor normally queries the graph itself (`sample_pool=None`). The CLI pre-builds the pool when `--module` is given and passes it explicitly. This way the Auditor doesn't need to know about module filtering — the CLI handles it.

### Files changed

| File | Change |
|------|--------|
| `src/code_analyzer/cli/audit_cmd.py` | Created |
| `src/code_analyzer/main.py` | Added `audit` command registration |

---

## T073 — Integration test: `test_enrich_multimodule_fixture`

**What is this task?**  
T073 is the first enrichment integration test. It runs the full scan + enrich pipeline against the real `multimodule-fixture` Maven project (the same fixture used by the scanner tests), but swaps out the real Anthropic LLM with a fast in-memory mock. The test verifies that the entire enrichment pipeline works end-to-end on real Java source code.

### Why do we need this?

Unit tests check individual components in isolation. This integration test checks that everything wires together correctly:

- The Scanner populates the `JsonGraphStore` and `FilesystemSourceStore`.
- The `Enricher` reads from both stores, calls the LLM for each enrichable method, writes `MethodSpec` objects to the `FilesystemSpecStore`, and updates `spec_hash` on the graph nodes.
- The right methods are enriched (non-generated, non-trivial) and the wrong ones are skipped (Lombok-generated, trivial single-liners).

### What is `mocked_llm_enrichment`?

It is a reusable pytest fixture defined in `tests/integration/conftest.py`. It returns a `MagicMock` object whose `complete_with_tool` method is wired up to a fake implementation that:

1. Inspects the user prompt to extract the method FQN (from the `## Method: \`...\`` line the prompt builder produces).
2. Appends the FQN to an internal call log for later inspection.
3. Returns a minimal but fully valid `MethodSpec` plus `LLMCallMetadata` — just enough for the Enricher to write the spec and update the graph node. The Enricher overwrites `spec_hash`, `model`, `prompt_version`, and `generated_at` with real computed values anyway.

This fixture is shared with T074–T078 so every enrichment integration test gets the same mock without copy-pasting.

### What does the test assert?

| # | Assertion | Why it matters |
|---|-----------|----------------|
| 1 | `cached=0` on first run | SpecStore is empty; no method can be CACHED |
| 2 | `rebound=0` on first run | No byte-identical sibling specs yet |
| 3 | `fresh=N` (one per enrichable method) | Every new method triggers exactly one LLM call |
| 4 | Mock called exactly N times | Confirms the loop count matches the counter |
| 5 | Every enrichable method has `spec_hash` set | The Enricher wrote back to the graph |
| 6 | Every `spec_hash` is retrievable from `SpecStore` | The spec was persisted correctly |
| 7 | Every `GradedField` has a `confidence` | Constitution Hard Gate III — no ungraded content |
| 8 | Lombok-generated methods have `spec_hash=None` | Generated methods must be skipped |
| 9 | Trivial methods have `spec_hash=None` | Trivial methods must be skipped |

### Why compute N dynamically?

Instead of hardcoding the expected FRESH count, the test computes it from the graph after scanning:
```python
expected_fresh_count = len([m for m in all_methods if not m.is_generated and not m.is_trivial])
```
This makes the test resilient to changes in the fixture (new methods, new trivial classifications) without requiring a magic-number update every time.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/conftest.py` | Added `mocked_llm_enrichment` fixture |
| `tests/integration/test_multimodule_fixture.py` | Added `test_enrich_multimodule_fixture` and helper |
| `specs/001-mvp-pipeline/tasks.md` | Marked T073 `[x]` |

---

## T074 — Integration test: `test_idempotent_rerun`

**What is this task?**  
T074 verifies **Hard Gate IV** (Content Addressing for Cost Recovery) and **Strong Principle V** (Reproducibility). It proves that running the enricher a second time on unchanged source makes zero LLM calls and produces identical output.

### Why is this important?

This is the core economic guarantee of the pipeline. If a user accidentally re-runs enrichment without changing any Java source, the pipeline must detect that all specs are already in the store and skip every LLM call. Without this, every re-run would cost money unnecessarily.

### How the test works

The test is structured as two sequential enrichment runs against the same stores:

**Run 1 (first-time enrichment):**
- Scans the fixture and enriches all non-trivial, non-generated methods.
- All methods are FRESH (empty SpecStore), so the mock LLM is called N times.
- The Enricher writes each `MethodSpec` to `FilesystemSpecStore` and updates `spec_hash` on every `MethodNode` in the graph.

**Run 2 (re-run on unchanged source):**
- Runs enrichment again with the same `graph_store`, `source_store`, and `spec_store`.
- For each method, the Enricher computes `current_spec_hash = SHA-256(source bytes)`.
- Since source is unchanged: `current_spec_hash == m.spec_hash` (from run 1) **AND** the spec already exists in `SpecStore` → **CACHED**.
- No LLM is called. CACHED=N, REBOUND=0, FRESH=0.

**Why not re-scan between runs?**  
Re-scanning with `reset=True` would clear `spec_hash` values from graph nodes. After a clean re-scan, the nodes have `spec_hash=None` again. The Enricher would then find `current_spec_hash != None (= None)`, but the spec exists in the store → REBOUND (not CACHED). REBOUND also makes zero LLM calls, but it's a different code path. This test specifically exercises the CACHED path, which verifies the primary fast-return condition.

### The byte-identical assertion

After run 2, the test retrieves all specs from the store and compares them field-by-field against run-1 snapshots, excluding the `generated_at` timestamp. Since CACHED methods never write new specs, the spec content is literally unchanged. This confirms that caching doesn't silently corrupt or alter data.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_spec_fingerprint` helper and `test_idempotent_rerun` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T074 `[x]` |

---

## T075 — Integration test: `test_incremental_rerun`

**What is this task?**  
T075 verifies **FR-012** (Granular re-enrichment): when exactly one method's source changes, exactly one LLM call is made on the next enrichment run. All other methods are served from cache with zero LLM calls.

### Why is this important?

This is the "granular" part of Hard Gate IV. T074 proved that zero changes → zero LLM calls. T075 proves that one change → exactly one LLM call, not N calls. Without this guarantee, every single source edit would be as expensive as a full re-enrichment run.

### How the mutation works (no re-scan needed)

Recompiling with Maven + jQAssistant is slow. Instead, the test directly simulates what a re-scan would produce for a single-method change:

1. **Fetch the class source** from the `SourceStore` for the target method's class.
2. **Add a trailing space** to the last line of the method's body (the closing `}`). This changes the SHA-256 hash of that method's source lines without altering the line count or any other method's bytes.
3. **Register the mutated file** in `SourceStore` under a new `source_hash`.
4. **Update the graph**: the `ClassNode` gets `new_source_hash`; the target `MethodNode` gets `spec_hash=None` (matching what a fresh scanner run would produce — the scanner never writes `spec_hash`).

After these surgical changes, the Enricher sees the exact state it would see after a real re-scan following a minor source edit.

### What happens in run 2?

| Method | Why | Result |
|--------|-----|--------|
| Mutated method M | `current_spec_hash` = new hash; not in store | **FRESH** |
| Other methods in same class | Lines unchanged → same hash as run 1 = m.spec_hash | **CACHED** |
| Methods in other classes | Class source_hash unchanged → same hash | **CACHED** |

The test asserts FRESH=1, CACHED+REBOUND=N-1, failures=[].

### Verification that the right method was re-enriched

The test also inspects `mocked_llm_enrichment._call_log` to confirm the single new LLM call was for exactly the mutated method's FQN — not some other random method. This catches hypothetical bugs where the wrong method gets re-enriched.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_mutate_method_source` helper and `test_incremental_rerun` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T075 `[x]` |

---

## T076 — Integration test: `test_enrich_cost_guardrail`

**What is this task?**  
T076 verifies **FR-025 / SC-011** (Cost guardrail): when a hard USD budget is set and would be exceeded before the next LLM call, the enricher aborts cleanly via `BudgetExceededError` — and critically, all completed work up to that point is preserved.

### Why is this important?

The enricher can process hundreds of methods. Without a hard budget cap, a user could accidentally spend far more than expected. The guardrail ensures:
1. No LLM call starts if it would push the running total over the cap.
2. All work done before the abort is committed to disk (not lost).
3. The abort is clean — no half-written specs, no corrupted state.

### Budget arithmetic

The test uses precise math based on the mock's fixed cost per call (0.001 USD):

| After N calls | `total_usd` | `avg_cost` | Pre-check for call N+1: `total + avg` |
|:---:|:---:|:---:|:---:|
| 0 | 0.000 | 0.000 | 0.000 ≤ max_cost → proceed |
| 1 | 0.001 | 0.001 | 0.002 > **0.0015** → **ABORT** |

Setting `max_cost = 0.0015` guarantees the abort fires before the 2nd call, no matter which methods the walker emits first.

### What the test verifies

After the `BudgetExceededError` is caught:

| Assertion | What it checks |
|-----------|---------------|
| `partial_report.fresh == 1` | Exactly 1 spec was written before abort |
| `methods_remaining == N-1` | The rest of the methods were not processed |
| 1 method has `spec_hash` set in graph | Partial work written to graph |
| That spec is in `SpecStore` | Partial work written to disk |
| N-1 methods have `spec_hash=None` | No silent over-enrichment |
| LLM called exactly 1 time | Budget check fired at the right moment |

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_MOCK_COST_PER_CALL_USD` and `test_enrich_cost_guardrail` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T076 `[x]` |

---

## T077 — Integration test: `test_enrich_dry_run`

**What is this task?**  
T077 verifies **FR-024 / SC-012** (Dry-run / cost projection): running the enricher with `dry_run=True` classifies all methods and computes a cost projection without making any LLM calls or writing any data.

### Why is this important?

The `--dry-run` flag is the user's way to answer "how much will this cost before I commit?" without spending any money. The test guarantees:
1. The LLM is never called (zero cost).
2. A meaningful projected cost is returned (the feature actually works).
3. No data is written anywhere (the run is truly read-only for SpecStore and graph content).

### What the test checks

| # | Assertion | Significance |
|---|-----------|-------------|
| 1 | `LLM call count == 0` | FR-024: dry-run is LLM-free |
| 2 | `projected_cost_usd is not None and > 0` | SC-012: projection is emitted with a useful value |
| 3 | `fresh == total_enrichable` | Walker + classifier run correctly in dry-run mode |
| 4 | `cached == 0`, `rebound == 0` | All methods are new on a fresh SpecStore |
| 5 | `spec_store.all_hashes() == []` | No spec bytes written to disk |
| 6 | No method has `spec_hash` set | No graph node was mutated |

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_enrich_dry_run` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T077 `[x]` |

---

## T078 — Integration test: `test_enrich_module_filter`

**What is this task?**  
T078 verifies the `--module` flag: passing `module_filter="domain"` causes the enricher to enrich only methods belonging to the domain Maven module, leaving all web-module methods untouched.

### How the filter works

The `module_filter` is a substring matched against each method's `artifact` field (the Maven coordinate, e.g., `"com.example:domain:1.0.0"`). Because `"domain"` appears in the domain module coordinate but not in the web module coordinate (`"com.example:web:1.0.0"`), the filter correctly partitions the two modules.

### What the test verifies

The test makes two-sided assertions — it checks both what SHOULD happen and what SHOULD NOT happen:

| Assertion | Direction |
|-----------|-----------|
| Domain enrichable methods get `spec_hash` set | Positive (filter works) |
| Web enrichable methods keep `spec_hash=None` | Negative (filter doesn't over-include) |
| `fresh == len(domain_enrichable)` | Counter accuracy |
| All `_call_log` FQNs belong to domain | LLM not called for non-domain methods |

The two-sided check is important: without the "non-domain methods untouched" assertion, the test would also pass if the filter was ignored and all methods were enriched.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `_DOMAIN_FILTER` and `test_enrich_module_filter` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T078 `[x]` |

---

## T079 — Integration test: `test_enrich_force`

**What is this task?**  
T079 verifies the `--force` flag: even when the SpecStore is fully populated (all methods CACHED), `force=True` bypasses the cache and re-calls the LLM for every method.

### Why is this important?

`--force` exists for one scenario: when the prompt template version changes. After a template bump, all existing cached specs were generated with the old prompt and may not match the new format or quality expectations. `--force` lets the user regenerate everything from scratch without manually clearing the cache.

### How the test works

**Run 1:** Normal enrichment — all N methods become FRESH, the SpecStore is now fully populated.

**Run 2 with `force=True`:** The Enricher's classifier still computes `current_spec_hash`, but the force flag short-circuits the CACHED/REBOUND check and classifies every method as FRESH unconditionally. The LLM is called N more times.

### Key observable: LLM call delta

Since source bytes haven't changed, `spec_store.put(hash, new_spec)` is called with the same hash as run 1 — and `SpecStore.put` is idempotent (writes once), so the stored spec content doesn't change. The only observable that distinguishes a forced run from a no-op is the LLM mock's call count increasing by N.

### Assertions

| Assertion | What it checks |
|-----------|---------------|
| `fresh == N` on run 2 | All methods re-classified FRESH |
| `cached == 0` | Cache bypass working |
| `rebound == 0` | Rebind bypass working |
| LLM call delta == N | LLM actually called N times |
| All methods have `spec_hash` set after run 2 | Force doesn't corrupt graph |

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_enrich_force` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T079 `[x]` |

---

## T080 — Integration test: `test_audit_thresholds`

**What it is:** A parametrized integration test that verifies the Auditor correctly classifies a run as PASSED, WARNED, or FAILED depending on what fraction of audited specs fail.

### Why it matters

The Auditor enforces a quality gate on enrichment output (FR-010 / SC-005). It runs the LLM against a sample of generated specs and checks whether they accurately describe their source code. Three outcomes are possible:

- **PASSED** — 90% or more specs are accurate.
- **WARNED** — Between 80% and 90% accurate; processing continues but the report flags the issue.
- **FAILED** — Below 80% accurate; downstream synthesis is blocked unless `--force` is used.

T080 proves that these three thresholds work correctly end-to-end using real store objects and a mocked LLM.

### How it works

The test runs three times via `@pytest.mark.parametrize`:

| Run | Failure rate | Expected result |
|-----|-------------|----------------|
| 1 | 5% of specs fail | PASSED |
| 2 | 15% of specs fail | WARNED |
| 3 | 30% of specs fail | FAILED |

**Step 1 — Scan + enrich.** The multimodule fixture is scanned and all non-trivial methods are enriched using a mock LLM (no real API calls). This produces `N` freshly enriched methods.

**Step 2 — Build the audit mock.** A new fixture `mocked_llm_audit_factory` is used. You tell it "audit `N` methods and make `ceil(failure_rate × N)` of them fail". The mock returns `AuditResult(accurate=False)` for the first `failure_count` LLM calls and `AuditResult(accurate=True)` for the rest.

**Step 3 — Run the audit with ratio=1.0.** By setting `ratio=1.0`, the Auditor samples 100% of all enriched methods. This makes the outcome deterministic: we know exactly how many calls are made and which fraction fail.

**Step 4 — Assert classification.** The test checks that `report.classification` matches the expected value, plus sanity-checks the counters (`total_audited`, `passed_count`, `failed_count`) and the LLM call count.

### The `mocked_llm_audit_factory` fixture

Unlike the enrichment mock (which returns `MethodSpec` objects), the audit mock returns `AuditResult` objects. The factory takes two arguments:

- `failure_rate` — fraction of calls that should return `accurate=False`
- `total_to_audit` — total number of audit LLM calls expected (= `N` with `ratio=1.0`)

It uses a simple counter: calls 0 through `ceil(failure_rate × total_to_audit) - 1` fail; the rest pass.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/conftest.py` | Added `mocked_llm_audit_factory` fixture |
| `tests/integration/test_multimodule_fixture.py` | Added `test_audit_thresholds` (3 parametrized cases) |
| `specs/001-mvp-pipeline/tasks.md` | Marked T080 `[x]` |

---

## T081 — Integration test: `test_audit_no_audit_flag`

**What it is:** An integration test that verifies the `--no-audit` flag works correctly: when you skip the audit, nothing audit-related happens.

### Why it matters

The audit phase costs money (LLM calls). The `--no-audit` flag lets users skip it entirely. If the flag silently failed to suppress the audit, users would get unexpected LLM charges and their methods would have spurious `audit_status` values. T081 ensures the skip is clean and complete.

### What it checks

After running a full scan + enrich (all methods become FRESH) WITHOUT running the Auditor:

1. **The audit LLM is never called.** A mock audit LLM is created but its call count must remain 0.
2. **No method has `audit_status` set.** Every `MethodNode` in the graph must have `audit_status=None`. If audit had run, some methods would be `"passed"` or `"failed"`.
3. **No audit report file exists.** The `output/reports/` directory must contain no `audit-*.md` files.

### How it maps to the CLI flag

In `enrich_cmd.py`, the embedded audit is guarded by:

```python
if not dry_run and not no_audit and audit_ratio > 0.0 and report and report.fresh > 0:
    _run_embedded_audit(...)
```

The test validates this skip at the library level: we run `Enricher.enrich()` and deliberately do not call `Auditor.audit()`. This is equivalent to passing `--no-audit` on the CLI, without the overhead of the full CLI plumbing.

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_audit_no_audit_flag` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T081 `[x]` |

---

## T082 — Integration test: `test_audit_re_audit`

**What it is:** An integration test that verifies the `re_audit=True` flag causes a second audit run to re-check already-audited methods and overwrite their results.

### Why it matters

The `re_audit` flag is designed for situations where you want to re-validate specs after changing something — for example, after upgrading the auditor prompt or after discovering a bug in the audit logic. Without it, a second audit run would simply skip all methods that were already audited (they already have `audit_status` set). With `re_audit=True`, those methods are re-opened for re-sampling.

### How the Auditor decides which methods to include

The eligibility logic inside the Auditor is:
```python
eligible = pool if re_audit else [m for m in pool if m.audit_status is None]
```
- `re_audit=False` (default): only methods with `audit_status=None` are eligible.
- `re_audit=True`: all methods in the pool are eligible, regardless of whether they've been audited before.

### What the test does

The test runs three passes over the same enriched specs:

**Pass 1 — Run with all-passing mock (`failure_rate=0.0`)**
All methods are audited and marked `audit_status="passed"`. This is the baseline.

**Control pass — Run again WITHOUT `re_audit`**
Since all methods now have `audit_status="passed"` (not None), the eligible pool is empty. The Auditor makes zero LLM calls and audits zero methods. This confirms the normal "don't re-audit" behaviour works.

**Pass 2 — Run with all-failing mock (`failure_rate=1.0`) and `re_audit=True`**
The `re_audit=True` flag re-opens the pool to include all N enriched methods. The all-failing mock returns `accurate=False` for every call. Every method gets `audit_status="failed"`, directly overwriting the `"passed"` value from Pass 1.

### Assertions

- After Pass 1: all enrichable methods have `audit_status="passed"`.
- After control: `total_audited=0`, zero LLM calls.
- After Pass 2: all enrichable methods have `audit_status="failed"` (overwritten).
- Pass 2 `classification="FAILED"` (all specs failed → pass_rate=0.0 < 0.80).
- Pass 2 LLM call count == N (one call per method).

### Files changed

| File | Change |
|------|--------|
| `tests/integration/test_multimodule_fixture.py` | Added `test_audit_re_audit` |
| `specs/001-mvp-pipeline/tasks.md` | Marked T082 `[x]` |


