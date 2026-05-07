# Implementation Journal — Phase 6: Polish & Cross-Cutting Concerns

This journal records implementation decisions, design rationale, and notable
choices made during Phase 6.  Phase 6 covers end-to-end orchestration
(`run-all`), cost analytics (`cost`), structured-log discipline, performance
verification, and build-prompt editorial follow-up.

---

## T104 — `run_all_cmd.py`: End-to-End Pipeline Orchestration

**File**: `src/code_analyzer/cli/run_all_cmd.py`
**Wired in**: `src/code_analyzer/main.py`

### What was built

A new Typer CLI command, `code-analyzer run-all <project-path>`, that chains
the three pipeline stages in order:

```
scan  →  enrich (+ embedded audit)  →  synthesize
```

It is a thin orchestration layer — it calls the same underlying classes
(`Scanner`, `Enricher`, `Synthesizer`) that the individual stage commands use,
avoiding subprocess overhead and giving clean exception access.

### Key design decisions

#### 1. Orchestrate classes, not sub-processes

**Alternative considered**: Call `uv run code-analyzer scan`, `... enrich`, etc.
as sub-processes and check their exit codes.

**Chosen**: Import and call the underlying stage classes directly.

**Why**: Subprocess calls add latency, make cost-tracker state impossible to
share across stages (the total-cost ceiling wouldn't work), and make exception
messages harder to surface.  Direct orchestration lets the single `CostTracker`
instance accumulate costs across all three stages, so `--max-cost` applies to
the pipeline total.

#### 2. Shared `CostTracker` across stages

One `CostTracker` is created before Stage 1 and passed to both `Enricher` and
`Synthesizer`.  This is what makes the `--max-cost` flag meaningful at the
pipeline level — a budget set on `run-all` constrains the *combined* enrich +
synthesize spend, not each stage individually.

#### 3. Exit code mapping

| Situation | Exit code |
|---|---|
| All stages succeeded | 0 |
| Hard failure (binary missing, unexpected exception) | 1 |
| Cost budget exceeded during enrich or synthesize | 2 |
| Embedded audit classified FAILED → synthesize skipped | 3 |
| (synthesize audit-gate shouldn't trigger — handled as 3) | 3 |

Exit 3 means: "synthesis was deliberately skipped due to quality concerns."
The user should inspect `code-analyzer audit` output and decide whether to
re-run with `--force`.

#### 4. Reuse of `_run_embedded_audit` from `enrich_cmd.py`

The embedded audit helper was already well-encapsulated in `enrich_cmd.py`.
`run_all_cmd.py` imports it directly instead of duplicating it.  This keeps
audit logic in one place and avoids drift.

#### 5. Stage progress headers

Each stage prints a clear banner:
```
============================================================
Stage 1/3 — Scan
============================================================
```
This makes it easy to see where a pipeline run is at (or where it failed) in
long console output.

#### 6. `_run_scan` returns a fresh GraphStore

After `Scanner.scan()` completes and the backend marker is written, `_run_scan`
calls `load_graph_store(config, output_dir)` to return a live, open graph
handle.  This handle is then shared with the enrich and synthesize stages —
mirroring what happens when users run the stages individually.

#### 7. Flags forwarded

The command exposes all flags needed for the contract:
- `--reset` (scan)
- `--max-cost`, `--dry-run` (enrich + synthesize)
- `--audit-ratio`, `--audit-warn-threshold`, `--audit-fail-threshold`, `--no-audit` (enrich audit)
- `--module`, `--force` (enrich + synthesize)
- `--backend`, `--output-dir`, `--config`, `-v`, `-vv` (common)

---

## T105 — `cost_cmd.py`: Token / Cost Analytics Command

**File**: `src/code_analyzer/cli/cost_cmd.py`
**Wired in**: `src/code_analyzer/main.py`

### What was built

A new Typer CLI command, `code-analyzer cost`, that parses the JSONL structured
log files produced by enrichment, audit, and synthesis runs and outputs a
Markdown cost report — with no LLM calls.

### Key design decisions

#### 1. Parse the closed event-key namespace (no ad-hoc scanning)

Only events in `_LLM_COST_EVENTS` (a fixed dict mapping event key → stage
label) are counted.  These are the seven events that carry `tokens_prompt`,
`tokens_response`, `cost_usd`:

| Event key | Stage label |
|---|---|
| `enrichment.method.llm_call.completed` | enrich |
| `audit.method.llm_call.completed` | audit |
| `synthesis.class.completed` | synthesize |
| `synthesis.package.completed` | synthesize |
| `synthesis.module.completed` | synthesize |
| `synthesis.subsystem.completed` | synthesize |
| `synthesis.system_overview.completed` | synthesize |

Parsing against the known event keys is reliable and immune to spurious matches
if new non-cost events are added later — the namespace is a closed contract
(research.md §11).

#### 2. Default: most recent log; `--all-runs` aggregates all

Without any flag, reads the alphabetically-last `run-*.log.jsonl` (= most
recent by timestamp prefix).  `--all-runs` reads every file and shows a
per-run table.

#### 3. Run-ID grouping

Each log line carries `run_id` from `bind_contextvars`.  Lines from the same
run are grouped into one `_RunRecord` so the per-run table is meaningful.

#### 4. `--breakdown` adds a per-stage table

Off by default; adds an enrich / audit / synthesize cost table when requested.

#### 5. `--output` vs stdout

Default output is stdout for piping.  `--output` writes to a file, creating
parent directories automatically.

---

## T111 — BLE001 Justification Enforcement (Constitution Principle X)

**Test file**: `tests/unit/test_ble001_justification.py`
**Updated**: 18 source files with `# noqa: BLE001` suppressions

### What was already in place

`pyproject.toml` already had `"BLE"` in `[tool.ruff.lint] select`, so ruff
already banned bare `except:` clauses throughout `src/`.

### What was added

**A pytest enforcement test** (`test_ble001_justification.py`) that:
1. Scans every `*.py` file under `src/` with a regex
2. Finds every `# noqa: BLE001` suppression
3. Requires that the line also includes `-- <reason>` text after `BLE001`
4. Fails with a precise file:line report for any unjustified suppression

**18 existing suppressions updated** with inline justifications in the format
`# noqa: BLE001 -- <reason>`.  Examples:

| Location | Justification |
|---|---|
| CLI handlers (`*_cmd.py`) | `CLI top-level handler; converts any untyped error to exit(1)` |
| `jqassistant.py` teardown | `tempdir/driver/stdin close is best-effort during teardown` |
| `llm/client.py` retry hint | `retry-after header parsing is best-effort; None means no hint` |
| `enrichment/prompt_builder.py` | `spec_store.get may raise any store error; purpose is optional context` |
| `scanner.py` reset | `reset failure is non-fatal; scan proceeds with potentially stale data` |

### Why a pytest test rather than ruff plugin

Ruff does not natively enforce justification text on `# noqa` comments.
A pytest test is simpler, faster, and requires no external tooling — it
runs as part of the normal `pytest tests/unit/` suite and fails immediately
when a new unjustified suppression is added.

---

## T107 — `test_run_all.py`: SC-014 End-to-End Verification (Mocked)

**File**: `tests/integration/test_run_all.py`

### What was built

A single integration test, `test_run_all_multimodule_fixture`, that exercises
all three pipeline stages — scan → enrich → synthesize — against the committed
multimodule-fixture project using mocked LLMs.  Verifies SC-014 (full pipeline
success criterion) without requiring a live API key.

### Key assertions (9)

1. Scan: `total_modules ≥ 1`
2. Scan: `source_files_written ≥ 1` (SourceStore populated)
3. Scan report written to `output/reports/scan-*.md`
4. Enrich: `fresh ≥ 1` (mock LLM called for FRESH methods)
5. Enrich report written to `output/reports/enrich-*.md`
6. Synthesis mock LLM called `≥ 1` time
7. `output/docs/system-overview.md` exists and is non-empty
8. Module docs for domain and web exist; parent (pom) has none (FR-018)
9. Synthesis report written to `output/reports/synthesis-*.md`

No uncaught exception = "exit 0 equivalent" (assertion 9).

---

## T108–T110 — `test_user_project.py`: Live Project Tests

**File**: `tests/integration/test_user_project.py`

### T108 — `test_scan_user_project`

Gated on `CODE_ANALYZER_TEST_PROJECT` env var + Maven/jQAssistant markers.
No API key required.  Asserts: ≥ 1 module, ≥ 1 Spring-stereotyped class,
≥ 1 generated method, SourceStore populated, scan report written.

### T109 — `test_full_pipeline_live_llm`

Additionally gated on `ANTHROPIC_API_KEY` + `--live-llm` pytest flag.
SC-014 live verification: full scan → enrich → audit (10% sample) →
synthesize with the real API.  Asserts no audit FAILED, system-overview
non-empty, synthesis report written.

### T110 — `test_performance_budgets`

Same gating as T109.  Times each stage with `time.monotonic()` and asserts:
- Scan ≤ 30 min (FR-026 / SC-001)
- Enrich ≥ 1,000 methods/hour (FR-028 / SC-002)
- Synthesize ≤ 30 min (FR-027 / SC-003)

Writes a `performance-<ts>.md` report to `output/reports/` (G-3).

### Skip gating

All three skip cleanly with informative messages when env vars are unset,
so they never cause CI failures without explicit opt-in.

---

## T106 — `test_cost_cmd.py`: Unit Tests for the Cost Command

**File**: `tests/unit/test_cost_cmd.py`

### What was built

22 unit tests across three test classes, covering the parser, report builder,
and full CLI invocation via `typer.testing.CliRunner`.

### Test coverage

| Class | Tests | What is covered |
|---|---|---|
| `TestParseLogFile` | 8 | Parser extracts correct totals; ignores unknown/malformed events; groups by `run_id`; all seven cost events recognised |
| `TestBuildReport` | 6 | Summary section; breakdown table present/absent; per-run table for multi-run only; empty-runs note |
| `TestCostCLI` | 8 | Default run; `--breakdown`; `--from-log`; `--all-runs` multi-file; `--output` file; no-log-dir exits 1; empty log exits 0 with note; exact per-stage totals |

### Design note

Tests use `typer.testing.CliRunner` to invoke via the full `app`, ensuring the
command is properly wired and the flag parsing works end-to-end.  The parser
(`_parse_log_file`) and report builder (`_build_report`) are also tested
directly so failures are localised to the specific layer that broke.

---

## T114 / T115 / T116 — README, quickstart, and config example refresh

**Tasks**: Documentation audit of the three user-facing reference files.

### T114 — README.md

The README already contained the correct version matrix, eight-command table,
quick-start snippet, backend table, and links to `spec.md` / `plan.md` /
`contracts/` / `quickstart.md`. One correction was needed:

- **Broken link fixed**: The "Project design documents" table referenced
  `IMPLEMENTATION_JOURNAL.md`, which does not exist. The journals were split into
  phase files during implementation. Replaced with two live links:
  `IMPLEMENTATION_JOURNAL_PHASE_5.md` (Phases 1–5) and
  `IMPLEMENTATION_JOURNAL_PHASE_6.md` (Phase 6 polish).

### T115 — quickstart.md

Every CLI flag and command mentioned in the guide was verified against the actual
source files:

| Command | Flag verified | File checked |
|---|---|---|
| `scan` | `--reset`, `--backend` | `scan_cmd.py` |
| `enrich` | `--dry-run`, `--max-cost`, `--no-audit` | `enrich_cmd.py` |
| `audit` | `--re-audit`, `--ratio` | `audit_cmd.py` |
| `synthesize` | `--dry-run`, `--max-cost` | `synthesize_cmd.py` |
| `run-all` | `--dry-run`, `--max-cost` | `run_all_cmd.py` |
| `cost` | `--all-runs`, `--breakdown`, `--from-log` | `cost_cmd.py` |
| `export-graph` | (no flags) | `export_cmd.py` |
| `import-graph` | `--reset` | `import_cmd.py` |

All flags exist in code. The troubleshooting table already covers the six most
common errors discovered during Phases 3–5 (`JqassistantBinaryNotFoundError`,
`MavenBinaryNotFoundError`, `LLMAuthError`, `BackendUnavailableError`,
`AuditFailureBlocksSynthesisError`, `EncodingError`). No changes needed.

### T116 — config.toml.example

The `[scan]` section contained an invalid key: `jqassistant_timeout_seconds`.
In `config.py`, `ScanConfig` nests jQAssistant settings under a
`JqassistantConfig` sub-model at `scan.jqassistant.*`, not at the top-level
`[scan]` table. The four `JqassistantConfig` fields were also entirely absent
from the example.

**Fixed**: replaced `jqassistant_timeout_seconds = 300` with a proper
`[scan.jqassistant]` section exposing all four fields:

```toml
[scan.jqassistant]
binary_name = "jqassistant.sh"
server_start_timeout_seconds = 30
scan_timeout_seconds = 300
database = "neo4j"
```

Verified by loading `config.toml.example` through `load_config()` — all keys
parse to the correct nested model fields.

---

## T113 — Build-prompt editorial follow-up

**Task**: Three surgical edits to `code-analyzer-build-prompt.md`; documentation
only, no source or test changes.

### Change 1 — §5.1 `is_trivial` comment (remove "always False during pass 1")

The original comment carried a multi-line pass-1 caveat explaining that the
trivial detector hadn't been built yet.  Now that the detector is implemented,
that caveat is stale and misleading.  Replaced with a two-line concise comment:

```python
is_trivial: bool   # set by trivial detector (step 4); enricher
                   # skips trivial methods.
```

### Change 2 — §12 step 4: trivial detection moved here from step 10

Added a bullet to step 4's scanner implementation list:

> Implement `scanner/trivial_detector.py`: detect manually-written getters and
> setters that survived generated detection (e.g., trivial accessors). Mark as
> is_trivial=True; enricher skips them.

Removed the same bullet from step 10, and renamed step 10 to
"Generated-method detection hardening" (dropping "trivial detection" from the
title) so it accurately describes its remaining scope.

**Why step 4, not step 10?** Trivial detection was already in the implementation
from the start (it was wired into the scanner and tested with generated detection).
Keeping it in step 10 implied it was a pass-2 concern, which contradicted both
the code and the constitution's "architectural disciplines hold from day one" rule.

### Change 3 — §6.2 / §6.3 flag tables: remove `[--live-llm]`

`--live-llm` is a pytest CLI flag (registered in `conftest.py`), not a
`code-analyzer` command-line option.  It was mistakenly listed in the `enrich`
and `synthesize` command flag tables.  Removed both occurrences.  The
pytest-flag usage documentation in §6.3 prose and the test section (lines 883,
904, and the step 5/6/8/9 "Run `--live-llm`..." notes) was left untouched,
as those correctly describe the pytest invocation.

---

## T112 — Strengthen `test_event_keys_in_namespace` + fix hidden violations

**Task**: Update `tests/unit/test_logging_config.py::test_event_keys_in_namespace`
(originally created in T016) to cover all source files now that the codebase
is complete; assert no `logger.{...}` call uses an event key not defined in
`logging_events.py`.

### What the original test lacked

The original T016 test already walked every `*.py` file under `src/code_analyzer/`
and checked string-literal first arguments against `ALL_EVENT_KEYS`. However:

1. **All logger calls were invisible.** The codebase uses structlog-style multiline
   calls where the event key is a *constant reference* on its own line, not an
   inline string literal:
   ```python
   logger.info(
       EVENT_SCAN_REACTOR_DISCOVERED,
       module_count=len(modules),
   )
   ```
   The original AST collector only matched `ast.Constant` (string literals),
   so it found 0 calls and the namespace gate passed vacuously.

2. **Eight private aliases bypassed the namespace.** Four synthesis files defined
   their own private event-key strings:
   ```python
   _EVENT_PACKAGE_CACHED = "synthesis.package.lookup.cached"
   _EVENT_PACKAGE_FRESH  = "synthesis.package.lookup.fresh"
   ```
   These were never registered in `logging_events.py`, so they fell outside the
   closed namespace enforced by `ALL_EVENT_KEYS`.

3. **One duplicate constant.** `EVENT_SYNTHESIS_REFERENCE_LINT_WARNING` was
   defined twice in `logging_events.py` (lines 87 and 99).  The `frozenset`
   deduplicated silently, hiding the mistake.

### Fixes

**`src/code_analyzer/logging_events.py`**
- Removed the duplicate `EVENT_SYNTHESIS_REFERENCE_LINT_WARNING` definition.
- Added eight new named constants for the synthesis lookup cache events:
  `EVENT_SYNTHESIS_PACKAGE_LOOKUP_{CACHED,FRESH}`,
  `EVENT_SYNTHESIS_MODULE_LOOKUP_{CACHED,FRESH}`,
  `EVENT_SYNTHESIS_SUBSYSTEM_LOOKUP_{CACHED,FRESH}`,
  `EVENT_SYNTHESIS_SYSTEM_OVERVIEW_LOOKUP_{CACHED,FRESH}`.
  `ALL_EVENT_KEYS` picks them up automatically (built from `globals()`).

**Four synthesis files** (`package_summary.py`, `module_doc.py`,
`subsystem_summary.py`, `system_overview.py`)
- Added the new constants to each file's `from code_analyzer.logging_events import (...)` block.
- Changed the private definitions from inline string literals to aliases of the
  imported constants:
  ```python
  _EVENT_PACKAGE_CACHED = EVENT_SYNTHESIS_PACKAGE_LOOKUP_CACHED
  _EVENT_PACKAGE_FRESH  = EVENT_SYNTHESIS_PACKAGE_LOOKUP_FRESH
  ```

**`tests/unit/test_logging_config.py`**
- Rewrote `_collect_logger_calls` with a two-pass `_build_module_string_constants`
  helper that builds a per-file name→value map, then resolves both `ast.Name`
  (bare constant reference) and `ast.Attribute` (qualified reference) in
  addition to `ast.Constant` (inline string literal).  Aliases like
  `_EVENT_PACKAGE_CACHED = EVENT_SYNTHESIS_PACKAGE_LOOKUP_CACHED` are traced
  through to their final string value.
- Added `_MIN_PY_FILES = 30` and `_MIN_LOGGER_CALLS = 50` scope guardrails inside
  `test_event_keys_in_namespace` so the gate can never pass vacuously if `_SRC_ROOT`
  drifts or the AST collector breaks.
- Added companion test `test_no_duplicate_event_key_values` that iterates all
  `EVENT_*` constants in `_events_module` and fails if any two share the same
  dotted-string value.

### Result
All 7 tests in `test_logging_config.py` pass; the full unit suite (873 passed,
70 Neo4j-gated skips) is green.

---

## T117 — Final green-bar gate: pytest + ruff + mypy

### Decision log

**Ruff auto-fixes (130 applied):** Ran `ruff check . --fix` to resolve 130 safe violations
(unsorted imports, unused imports, quoted annotations, datetime-utc patterns, empty
f-strings, UP032, UP017, etc.).

**Remaining ruff violations fixed manually:**
- **BLE001**: Added inline justification comments to two new bare-except blocks in
  `auditor.py` and `class_summary.py` that were missing them.
- **S311**: Added `# noqa: S311` to seeded `random.Random(seed)` in `auditor.py`
  (reproducible sampling, not cryptographic use).
- **F821**: Imported `_SYNTHESIS_MOCK_MARKDOWN` from `tests/integration/conftest.py`
  into `test_multimodule_fixture.py` where it was used but never imported.
- **F841**: Removed unused variables (`run1_overview_text`, `scan_report`, `good`).
- **E741**: Renamed ambiguous variable `l` → `line` in `test_cost_cmd.py`.
- **SIM105/S110** (10 blocks): Replaced all `try/except: pass` with
  `contextlib.suppress()` across `jqassistant.py`, `scanner.py`, `writer.py`,
  `maven.py`, and `test_multimodule_fixture.py`. Added `import contextlib` to each.
- **SIM108**: Applied ternary operator to two if-else blocks in `maven.py` and
  `synthesizer.py`.
- **SIM102**: Collapsed nested `if` in `generated_detector.py` (multi-line form to
  avoid E501).
- **SIM117**: Merged nested `with` in `test_jqassistant.py`.
- **C416**: Removed unnecessary list comprehension in `test_multimodule_fixture.py`.
- **UP007**: Changed `Union[...]` → `X | Y` in `module_doc.py`.
- **E501** (src/ only): Wrapped 9 long lines across `cost_cmd.py`, `auditor.py`,
  `enricher.py`, `prompt_builder.py`, `translator.py`, and `generated_detector.py`.

**pyproject.toml additions:**
- Added `TC001`/`TC003` to global `ignore` (Typer annotations require runtime
  availability; `Path` is used in function bodies at runtime).
- Added `E501` to `tests/**/*.py` per-file-ignores (long assertion strings/test data
  are structurally unavoidable in integration tests).

**mypy fixes (80 errors → 0):**
- `BudgetExceededError.__init__`: Made `partial_report` and `methods_remaining`
  optional with defaults (`None` / `0`) so the auditor's pre-check raise is valid.
- `enricher.py` type improvements: Changed `_call_llm_with_retry` return to
  `tuple[MethodSpec | None, LLMCallMetadata | None]`, `_get_pricing_and_estimates`
  to `tuple[CostPricing, TokenEstimate]`, `_make_progress_bar` to
  `tuple[Progress, TaskID, TaskID]`, and added those types to the `TYPE_CHECKING`
  block. Fixed the `if spec is None or metadata is None:` guard for narrowing.
- `auditor.py`: Changed `_call_llm_with_retries` return type to
  `tuple[AuditResult, LLMCallMetadata] | None`.
- `run_all_cmd.py`: Added `TYPE_CHECKING` block; changed `_run_scan` to accept
  `config: AppConfig` / return `GraphStore`, and `_run_enrich` to accept typed
  parameters / return `EnrichmentReportData | None`. Removed now-redundant
  `# type: ignore` comments.
- `walker.py`: Added `# type: ignore[call-overload, func-returns-value]` for
  networkx stubs that incorrectly type `topological_sort` as returning `None`.
- `jqassistant.py`: Changed `Popen[str]` → `Popen[bytes]`; removed unused
  `# type: ignore`; cast `s.getsockname()[1]` to `int`.
- `synthesis/*.py` (5 files): Added `# type: ignore[arg-type]` at each
  `_build_mermaid_retry_instructions(invalid_results)` call site (list invariance).
- `synthesizer.py`: Renamed loop variable `pkg_summaries` → `found_pkg_summaries`
  to avoid type-narrowing clash with the earlier `pkg_summaries: list[PackageSummary]`
  declaration in the same scope. Fixed `_build_dry_run_report` to use
  `list[ModuleNode]`.
- `prompt_builder.py`: Added `Any` and `Annotation` imports; typed `_format_annotations`,
  `_spec_to_dict`, `_graded`, `_format_summaries_for_module` with proper types.
- Various `# type: ignore` error-code corrections:
  `[union-attr]` → `[attr-defined]` where the variable was `object`-typed.
  Removed obsolete comments where mypy's improved narrowing made them unnecessary.

### Result
**pytest**: 873 passed, 70 skipped (Neo4j/Docker-gated), 0 failed.
**ruff**: 0 violations.
**mypy**: 0 errors in 54 source files (strict mode).
