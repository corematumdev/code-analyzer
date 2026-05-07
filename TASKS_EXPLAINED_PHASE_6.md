# Tasks Explained — Phase 6: Polish & Cross-Cutting Concerns

This document explains each Phase 6 task in plain language, covering what it
does, why it matters, and how it fits the larger system.

---

## T104 — `run-all`: One Command to Run Everything

### The problem it solves

Before T104, running the full pipeline required three separate commands in the
right order:

```bash
uv run code-analyzer scan   /path/to/project
uv run code-analyzer enrich
uv run code-analyzer synthesize
```

If you forgot the order, or a stage failed and you re-ran the wrong command, you
could end up with stale or inconsistent output.  T104 adds a single
`run-all` command that does all three in one shot.

### What the command does

`code-analyzer run-all <project-path>` runs three stages back-to-back:

1. **Scan** — jQAssistant reads the Java project and writes a structural graph
   (modules, classes, methods, call edges) into the configured backend.

2. **Enrich** — The LLM reads each non-trivial method's source code and writes a
   grounded `MethodSpec` (what it does, its inputs/outputs, exceptions).  An
   optional embedded audit samples a fraction of the fresh specs and checks that
   the LLM's confidence ratings are accurate.

3. **Synthesize** — The LLM reads the method specs and builds progressively
   larger summaries: class → package → module architecture doc → (optionally)
   subsystem → system overview Markdown.

### How it handles problems

| What goes wrong | What `run-all` does |
|---|---|
| Maven or jQAssistant not on PATH | Prints a hint, exits with code 1 |
| LLM auth / network error | Prints a hint, exits with code 1 |
| Cost budget exceeded | Writes partial output, exits with code 2 |
| Audit classifies quality as FAILED | Skips synthesize, exits with code 3 |
| All stages succeeded | Exits with code 0 |

Exit code 2 means "ran out of budget but saved what was done — raise `--max-cost`
and re-run to continue."  Exit code 3 means "quality check failed — read the
audit report before proceeding."  Re-run with `--force` to bypass the audit gate.

### Key flags

| Flag | What it does |
|---|---|
| `--max-cost 5.00` | Total cost ceiling across all LLM calls in all stages |
| `--dry-run` | Count what *would* be processed and estimate cost — no LLM calls |
| `--no-audit` | Skip the embedded post-enrichment quality check |
| `--module web` | Only process modules whose coordinate contains "web" |
| `--force` | Bypass the audit-failure gate in synthesize |
| `--reset` | Drop the existing graph before scanning (clean re-scan) |

### Why one shared cost tracker?

`--max-cost` on `run-all` caps the *combined* spend of enrich + synthesize
together.  If you set `--max-cost 2.00`, it counts every dollar spent in enrich
*and* synthesize against that $2.00 ceiling.  This works because `run-all`
creates one `CostTracker` object and passes it to both stage classes.

### Relationship to individual stage commands

`run-all` is a convenience wrapper.  Under the hood it calls exactly the same
`Scanner`, `Enricher`, and `Synthesizer` Python classes that the individual
`scan`, `enrich`, and `synthesize` commands use.  You can always run the stages
separately for finer control; `run-all` just removes the boilerplate for the
common case.

---

## T105 — `cost`: Token and Cost Analytics

### The problem it solves

After running `enrich` or `synthesize`, you might want to know: "How much did
that actually cost?"  The individual stage commands print a one-line cost
summary, but there is no easy way to look back at a previous run, or add up
costs across multiple runs.  T105 adds a dedicated `cost` command that reads
the saved log files and produces a full cost report.

### What the command does

`code-analyzer cost` reads the JSONL log files written to `output/logs/` and
finds all LLM-call-completed events.  It adds up tokens and USD costs and
prints a Markdown table.

Example output (default — most recent run):

```markdown
# Code-Analyzer Cost Report

Generated: 2026-05-06T20:00:00Z
Log files analysed: 1
Scope: most recent run

## Summary

| Metric | Value |
|---|---|
| LLM calls | 47 |
| Prompt tokens | 184,321 |
| Response tokens | 12,440 |
| **Total cost (USD)** | **$0.006231** |
```

### Key flags

| Flag | What it does |
|---|---|
| `--from-log output/logs/run-XYZ.log.jsonl` | Read a specific log file |
| `--all-runs` | Add up costs from every log file in `output/logs/` |
| `--breakdown` | Add a per-stage table (enrich / audit / synthesize) |
| `--output report.md` | Write to a file instead of printing to screen |

### How it works (no LLM calls)

The command is pure analytics — it just reads files.  It knows exactly which
log events carry cost data (a fixed list of seven event keys from
`logging_events.py`), so it can reliably extract `tokens_prompt`,
`tokens_response`, and `cost_usd` from each matching line.  Each log line also
carries a `run_id` field, which lets `--all-runs` group costs by run and show
a per-run table.

---

## T106 — Unit Tests for the `cost` Command

### What the tests verify

The tests are split into three layers:

**1. Parser tests** — call `_parse_log_file()` directly with hand-crafted JSONL
files.  They check that:
- Each of the seven cost event types is recognised and counted
- Events that aren't in the cost namespace (e.g. `scan.reactor.discovered`) are silently ignored
- Malformed JSON lines are skipped without crashing
- Multiple events with the same `run_id` are grouped into one record
- Events from different `run_id`s produce separate records

**2. Report builder tests** — call `_build_report()` directly to check the
Markdown output structure:
- Summary table always appears
- Per-stage table only appears with `breakdown=True`
- Per-run table only appears when `all_runs=True` and there are multiple runs
- Empty runs produce an informative note, not an error

**3. CLI tests** — invoke the full `code-analyzer cost` command via
`typer.testing.CliRunner` to verify the end-to-end wiring:
- Default run reads the most recent log and prints a cost summary
- `--breakdown` adds the stage table
- `--from-log` reads a specific file regardless of `output/logs/` contents
- `--all-runs` aggregates costs across three log files
- `--output` writes to a file and prints a confirmation (not the report)
- No `output/logs/` directory → exit code 1
- Empty log file → exit code 0 with an explanatory note
- One precision test asserts exact token counts and USD amounts to 6 decimal places

---

## T107 — Integration Test: Full Pipeline on the Multimodule Fixture (SC-014 Mocked)

### What the test does

`test_run_all_multimodule_fixture` runs all three pipeline stages — scan →
enrich → synthesize — against the committed multimodule-fixture project using
mocked LLMs.  No real API key is needed.  This is the **SC-014 mocked
verification**: if this test passes, it proves the full pipeline wiring is
correct.

The test requires Maven and jQAssistant on PATH (skips automatically otherwise).

### What it asserts (9 checks)

1. Scan produced at least 1 module
2. At least 1 source file written to SourceStore
3. Scan report exists on disk
4. Enrich produced at least 1 FRESH spec (the mock LLM was called)
5. Enrich report exists on disk
6. Synthesis mock LLM was called at least once
7. `output/docs/system-overview.md` exists and is non-empty
8. Module docs for `domain` and `web` exist; the `pom` parent has none (FR-018)
9. Synthesis report exists on disk

If all 9 pass with no exception, that is the "exit 0 equivalent".

---

## T108 — Integration Test: Scan the User's Real Project (No LLM)

### What it does

`test_scan_user_project` runs the scan stage against the user's own project.
Set `CODE_ANALYZER_TEST_PROJECT=/path/to/project` to enable it.  No API key
is needed — this test only exercises jQAssistant + the structural translator.

### What it asserts

- At least 1 module node in the graph
- At least 1 Spring-stereotyped class (Controller/Service/Repository/Component)
- At least 1 generated method (`is_generated=True`) — e.g. Lombok or JPA
- SourceStore populated
- Scan report written to disk

### Why it's useful

You can run this without spending any money on the API.  It verifies that the
scanner can handle your real project and that the stereotype/generated detection
is working.

---

## T109 — Integration Test: Full Pipeline with Live LLM (SC-014 Live)

### What it does

`test_full_pipeline_live_llm` runs the complete pipeline against your real
project using the real Anthropic API.  This is the **SC-014 live verification**
— the ultimate acceptance test for the tool.

**Requirements**:
- `CODE_ANALYZER_TEST_PROJECT` set
- `ANTHROPIC_API_KEY` set
- Run with `pytest --live-llm`

### What it asserts

- Scan completes with 0 compile failures
- Enrich produces at least 1 FRESH spec
- Audit classifies as PASSED or WARNED (not FAILED)
- `system-overview.md` exists and is non-empty
- Synthesis report written

---

## T110 — Integration Test: Performance Budgets (G-3)

### What it does

`test_performance_budgets` runs the same live pipeline as T109 but wraps each
stage with a timer and checks that the performance targets from the spec are met:

| Stage | Budget |
|---|---|
| Scan | ≤ 30 minutes (FR-026 / SC-001) |
| Enrich | ≥ 1,000 methods/hour averaged (FR-028 / SC-002) |
| Synthesize | ≤ 30 minutes (FR-027 / SC-003) |

After the pipeline, it writes a `performance-<timestamp>.md` report to
`output/reports/` showing the actual timing for each stage (G-3 requirement).

### Why it matters

These budgets ensure the tool is practical for real projects.  If scan takes
3 hours, nobody will use it.  The test makes these requirements machine-verifiable.

---

## T111 — BLE Rule + Justification Enforcement (Constitution Principle X)

### The problem it solves

Constitution Principle X says: "Be explicit about errors."  Bare `except:`
clauses silently swallow any error, including bugs, and are extremely hard to
debug.  T111 makes this rule machine-enforced — you can't accidentally leave
a bare except in the codebase without the CI linter catching it.

### Two layers of enforcement

**Layer 1 — ruff `BLE` rule** (was already in `pyproject.toml`):
Ruff's `BLE` rule bans `except:` (bare) and `except Exception: pass` (silent
swallow).  Every `*.py` file in `src/` is checked automatically on every
`ruff check .` run.

**Layer 2 — pytest justification check** (new in T111):
The `BLE` rule can be suppressed with `# noqa: BLE001`, but that suppression
itself requires a justification comment in the format `-- reason`.  A new
pytest unit test (`test_ble001_justification.py`) scans all source files and
fails if any suppression lacks the reason text.

### What "justification required" looks like

Before T111:
```python
except Exception as exc:  # noqa: BLE001
    typer.echo(f"Error: {exc}")
```

After T111:
```python
except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; converts any untyped error to exit(1)
    typer.echo(f"Error: {exc}")
```

The reason text forces the developer to think about *why* they are suppressing
the rule and documents it for future readers.

### What was updated

18 existing `# noqa: BLE001` lines across 8 files were updated with
justifications.  The categories were:
- CLI command handlers (7 lines) — "CLI top-level handler; converts to exit(1)"
- jQAssistant teardown cleanup (5 lines) — "best-effort during teardown"
- Connectivity probe retry loop (1 line) — "retries on any driver error"
- LLM retry-after parsing (1 line) — "best-effort; None means no hint"
- Prompt builder callee lookup (1 line) — "purpose is optional context"
- Scanner store reset (1 line) — "non-fatal; scan proceeds"

---

## T112 — Log-namespace gate: complete enforcement across the whole codebase

### The one-line summary

Every `logger.info(...)` call in the project must use an event-key constant
registered in `logging_events.py`. T112 made that rule *actually* enforced —
previously it was aspirational.

### Why the original test wasn't catching anything

When T016 wrote the first version of `test_event_keys_in_namespace`, the codebase
was small and the test was correct for its time. But it only looked for
*string literals* as the first argument to logger calls:

```python
logger.info("some.event.key", ...)   # ← the original test caught this form
```

By the time the full codebase was built, all logger calls had been written in
structlog multiline style:

```python
logger.info(
    EVENT_SCAN_REACTOR_DISCOVERED,   # ← a *name reference*, not a literal
    module_count=len(modules),
)
```

The AST collector skipped those because `EVENT_SCAN_REACTOR_DISCOVERED` is an
`ast.Name` node, not an `ast.Constant`. The test collected zero calls, reported
zero violations, and silently passed every time — even though eight event keys
in four synthesis files were never registered in `logging_events.py`.

### What was fixed

**Three categories of fix:**

1. **AST collector upgrade** — The collector now handles three call forms:
   - Inline string literals (`"synthesis.class.completed"`)
   - Bare name references (`EVENT_SYNTHESIS_CLASS_COMPLETED`)
   - Qualified attribute references (`events.EVENT_SYNTHESIS_CLASS_COMPLETED`)
   For name references it first checks the file's own module-level constants
   (so private aliases like `_EVENT_PACKAGE_CACHED` are traced through to their
   final value), then falls back to looking up the name in `logging_events`.

2. **Eight missing constants** added to `logging_events.py` — the four
   synthesis files had their own private lookup-cache event strings:
   ```python
   _EVENT_PACKAGE_CACHED = "synthesis.package.lookup.cached"
   ```
   These were moved into the central namespace as proper `EVENT_*` constants,
   and the synthesis files were updated to import them instead of hardcoding
   the string locally.

3. **Duplicate constant removed** — `EVENT_SYNTHESIS_REFERENCE_LINT_WARNING` was
   accidentally defined twice. The second definition was deleted.

### New guardrails added to the test

- **Scope guard (file count)**: asserts ≥ 30 `.py` files were scanned.
  If `_SRC_ROOT` is accidentally pointed at the wrong directory, the test
  fails loudly instead of passing vacuously.
- **Scope guard (call count)**: asserts ≥ 50 logger calls were found.
  If the AST collector breaks, same story.
- **Duplicate-value test** (`test_no_duplicate_event_key_values`): a new
  companion test that iterates all `EVENT_*` constants and asserts every
  dotted-string value is unique. This catches copy-paste errors that would
  break the `cost` command's event-counting analytics.

### Result

873 unit tests pass; 70 Neo4j-gated tests skip. The namespace gate now scans
100+ logger call sites across the real codebase and enforces the closed-namespace
contract from research.md §11 end-to-end.

---

## T114 — Update README.md

The README is the first thing anyone sees when they open the repository. T114
audited it against the real implementation and made one correction.

**What was already correct**: version matrix (Java 17/21, Spring Boot 2.7+/3.x),
the eight-command table, quick-start snippet, backend comparison table, and all
links to `spec.md`, `plan.md`, `contracts/`, and `quickstart.md`.

**What was broken**: The "Project design documents" table had a link to
`IMPLEMENTATION_JOURNAL.md` — a file that does not exist. During implementation
the journal was split into phase files (`IMPLEMENTATION_JOURNAL_PHASE_1_2.md`,
`PHASE_3.md`, `PHASE_4.md`, `PHASE_5.md`, `PHASE_6.md`). The broken link was
replaced with two live links covering the current two active journal files.

---

## T115 — Refresh quickstart.md

T115 systematically verified every CLI command and flag mentioned in
`quickstart.md` against the actual Typer command implementations. The guide
documents eight commands across three usage sections ("Run against the synthetic
fixture", "Run against your own project", "Common operations") plus a test
section and a troubleshooting table.

**Verification result: no changes needed.** Every flag was confirmed present:

- `scan --reset`, `scan --backend`
- `enrich --dry-run`, `--max-cost`, `--no-audit`
- `audit --re-audit`, `--ratio`
- `synthesize --dry-run`, `--max-cost`
- `run-all --dry-run`, `--max-cost`
- `cost --all-runs`, `--breakdown`, `--from-log`
- `import-graph --reset`

The troubleshooting table covers the six real errors discovered during Phases 3–5
and matches the actual exception class names. The test-suite section correctly
describes `--live-llm` as a pytest flag, not a CLI flag (the T113 distinction).

---

## T116 — Refresh config.toml.example

`config.toml.example` is the copy-and-configure starting point for every new
installation. T116 found one real bug and fixed it.

**The bug**: the `[scan]` section had `jqassistant_timeout_seconds = 300`.
That key does not exist anywhere in `config.py`. Looking at `ScanConfig`:

```python
class ScanConfig(BaseModel):
    maven_timeout_seconds: int = 60
    jqassistant: JqassistantConfig = Field(default_factory=JqassistantConfig)
```

The jQAssistant settings live inside a nested `JqassistantConfig` sub-model,
which maps to a `[scan.jqassistant]` TOML table. The invalid top-level key was
silently ignored by pydantic-settings — but it meant anyone editing the file
to change the timeout was editing a no-op value.

**The fix**: replaced `jqassistant_timeout_seconds` with a proper nested table
that exposes all four `JqassistantConfig` fields:

```toml
[scan.jqassistant]
binary_name = "jqassistant.sh"          # CLI binary on PATH
server_start_timeout_seconds = 30       # wait for embedded Bolt port
scan_timeout_seconds = 300              # per-module scan timeout
database = "neo4j"                      # embedded store database name
```

The fixed file was loaded through `load_config(config_path=...)` and all fields
verified to parse into the correct nested model attributes.

---

## T113 — Build-prompt editorial follow-up (documentation-only)

### What this task is

`code-analyzer-build-prompt.md` is the master implementation reference document —
the "blueprint" that describes how to build the tool. Over the course of
implementation, three small parts of it became stale or misleading. T113 fixes
those three things. No source code changed; this is purely a documentation
correction.

### The three fixes

**Fix 1: The `is_trivial` comment (§5.1 data model)**

The original comment said something like:
> "set by trivial detector (pass 2 step 10); always False during pass 1 — no
> methods are detected as trivial until pass 2 ships the detector."

This made sense when the build prompt was first written, because the trivial
detector hadn't been built yet. But the detector *was* built (in step 4, as
part of the scanner), so the comment was now stale and actively misleading —
it implied the field was always False, which is wrong. The comment now simply
reads: "set by trivial detector (step 4); enricher skips trivial methods."

**Fix 2: Trivial detection belongs in step 4, not step 10 (§12 build order)**

Step 10 was "Generated-method detection hardening + trivial detection." But
trivial detection was already done in step 4. Having it listed in step 10
(a pass-2 step) implied it was a future concern, contradicting what was actually
implemented. The fix:
- Added a `scanner/trivial_detector.py` bullet to step 4's list.
- Removed the trivial detection bullet from step 10.
- Renamed step 10 to "Generated-method detection hardening" (since trivial
  detection is no longer part of it).

**Fix 3: `--live-llm` doesn't belong in the CLI flag tables (§6.2 / §6.3)**

`--live-llm` is a **pytest** CLI flag — you pass it when running tests:
```
pytest tests/ --live-llm
```
It is *not* a flag on the `code-analyzer enrich` or `code-analyzer synthesize`
commands. It was mistakenly included in both command flag tables. Removed from
both. The correct documentation of `--live-llm` as a pytest flag (in the
testing section) was left untouched.

---
